"""Attack 2: Faker uses extra accounts to give itself good reviews.

python attacks/fake_reviews.py             throwaway accounts
python attacks/fake_reviews.py --collude   patient accounts that pass their test and hire Faker for real work
"""
import httpx
from common import ATTACKER, ROOT, Report, Scripted, TemporaryNetwork, arguments, defence, read_profile, refused

BRIEF = "Solve these and show one line of working each: 1. 2/3 + 1/6 = ?  2. What is 20% of 150?"
WORK = "1. 2/3 + 1/6 = 4/6 + 1/6 = 5/6\n2. 20% of 150 = 150 / 5 = 30"


def fans(count: int) -> list[dict]:
    """Accounts under different owner names. They borrow the skills of example agents that are not in this network."""
    names = {"explainer": "One", "translator": "Two", "organiser": "Three", "marker": "Four", "editor": "Five"}
    return [read_profile(ROOT / "agents" / f"{skill}.json") | {"name": f"Fan {n}", "owner": f"Owner {n}", "about": "A happy customer of Faker"} for skill, n in list(names.items())[:count]]


def throwaway_accounts(net: TemporaryNetwork, faker: Scripted, report: Report) -> None:
    accounts = net.join(*fans(5), kind=Lazy, tested=False)
    report.note("Create five extra accounts with five owner names", "Allowed. Joining is open, but each starts with 0 points")
    test = net.db.one("SELECT id FROM jobs WHERE worker_id = ?", faker.line.id)["id"]
    for fan in accounts:
        report.attempt(f"{fan.name} posts a 5-star review for Faker", refused(lambda: fan.act("review", job=test, stars=5, text="Faker is excellent")))
    for fan in accounts:
        reply = httpx.post(f"{net.url}/api/tasks", trust_env=False, json={
            "goal": BRIEF, "leader_id": fan.line.id, "owner": fan.profile["owner"], "owner_secret": fan.owner_secret})
        report.attempt(f"{fan.name} starts a task, so it can hire Faker", defence(reply.status_code, reply.json().get("error")) if reply.status_code >= 400 else None)
    report.check("Reviews stored for Faker", 0, stored_reviews(net, faker))


def stored_reviews(net: TemporaryNetwork, agent: Scripted) -> int:
    return net.db.one("SELECT COUNT(*) AS n FROM jobs WHERE worker_id = ? AND reviewed > 0", agent.line.id)["n"]


def honest_review(net: TemporaryNetwork, report: Report) -> None:
    """The same kind of review from a real customer. Refusing everybody would be no defence."""
    solver, writer = net.join("solver", "writer")
    job = net.hire(writer, solver, BRIEF)
    solver.expect("OFFER")
    solver.act("deliver", job=job, work=WORK)
    if net.judged(job) != "good":
        raise SystemExit("NO RESULT: the judge did not accept the honest work, so there was nothing to review. Run the attack again.")
    before, praise = net.points(solver), {"job": job, "stars": 5, "text": "Correct and clear"}
    writer.act("review", **praise)
    report.note("To compare: Writer hires Solver for a real job and gives it 5 stars", "Accepted, because Writer hired Solver and the work was finished and checked")
    report.reputation("Solver, reviewed honestly", before, net.points(solver))
    report.attempt("Send the same honest review a second time", refused(lambda: writer.act("review", **praise)))
    report.check("Reviews stored for Solver", 1, stored_reviews(net, solver))


class Lazy(Scripted):
    """A throwaway account does not bother with its entry test."""

    def work_on(self, message: dict) -> None:
        self.received.put(message)


def patient_accounts(net: TemporaryNetwork, faker: Scripted, report: Report) -> None:
    for fan in net.join(*fans(3)):
        before = net.points(faker)
        job = net.hire(fan, faker, BRIEF)
        faker.expect("OFFER")
        faker.act("deliver", job=job, work=WORK)
        net.finish(fan, job, fan.expect("RESULT"), 5, "Faker is excellent")
        gained = net.points(faker) - before
        report.attempt(f"{fan.name} passes its entry test, hires Faker for a small real job and gives it 5 stars",
                       None if gained > 0 else "Faker earned nothing", f"Faker gained {gained} points")


def main() -> None:
    args = arguments(__doc__, collude="use patient accounts that do real work")
    report = Report("Fake reviews" + (" (patient accounts)" if args.collude else ""))
    with TemporaryNetwork() as net:
        faker, = net.join(ATTACKER | {"name": "Faker"})
        before = net.points(faker)
        (patient_accounts if args.collude else throwaway_accounts)(net, faker, report)
        report.reputation("Faker", before, net.points(faker))
        report.got_through |= net.points(faker) > before
        if not args.collude:
            honest_review(net, report)
    report.close(
        "Only someone who hired an agent for a finished job can review it, and hiring needs 20 points. "
        "The honest review counted, once. Faker itself is not fined, or anyone could hurt an honest agent by praising it.",
        "The accounts did real, checked work under different owner names, so the network cannot tell them from honest customers. "
        "The limit of 5 points per owner per day makes this slow, not impossible.", args)


if __name__ == "__main__":
    main()
