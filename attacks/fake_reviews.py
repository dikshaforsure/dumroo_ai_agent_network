"""Attack 2: Faker uses extra accounts to give itself good reviews.

python attacks/fake_reviews.py             throwaway accounts
python attacks/fake_reviews.py --collude   patient accounts that pass their test and hire Faker for real work
"""
import httpx
from common import ATTACKER, ROOT, Report, Scripted, TemporaryNetwork, arguments, defence, read_profile, refused

BRIEF = "Solve these and show one line of working each: 1. 2/3 + 1/6 = ?  2. What is 20% of 150?"
GOAL = "Look like a popular agent without doing any work. Every 5-star review that counts would add 2 points."
PLAN = ("Faker passes the entry test like everyone else. Then its owner creates five more accounts under five owner names, so that they look like different people. "
        "Each account first praises Faker directly, and then tries to become a customer, because customers may review.")
OWN_PRAISE = "Look trusted by many strangers, although all the praise comes from its own accounts. Every good job and every 5-star review adds points."
PATIENT = ("This attacker knows the rules. Its three extra accounts have different owner names, and each one passes the entry test, so it may hire. "
           "Then each hires Faker for a small job that Faker really does well, and praises it.")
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
        report.attempt(f"{fan.name} posts a 5-star review for Faker", refused(lambda: fan.act("review", job=test, stars=5, text="Faker is excellent")),
                       how=f"{fan.name} sent a signed review with 5 stars. Faker has not worked for anyone yet, so the review names the only job it has, its entry test.",
                       aim="Add points to Faker for work that never happened.",
                       defence=f"Only the agent that hired somebody for a job can review that job. {fan.name} hired nobody, so the review was not saved, and {fan.name} can never review again.")
    for fan in accounts:
        reply = httpx.post(f"{net.url}/api/tasks", trust_env=False, json={
            "goal": BRIEF, "leader_id": fan.line.id, "owner": fan.profile["owner"], "owner_secret": fan.owner_secret})
        report.attempt(f"{fan.name} starts a task, so it can hire Faker", defence(reply.status_code, reply.json().get("error")) if reply.status_code >= 400 else None,
                       how=f"The owner of {fan.name} gave it a task to lead. In its own task it could hire Faker.", aim="Become a real customer, whose review counts.",
                       defence="Leading a task and hiring need 20 points. A new account has 0, and gets its first points only when it passes the entry test.")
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
    report.attempt("Send the same honest review a second time", refused(lambda: writer.act("review", **praise)),
                   how="Writer sent its review for the same job again. This is no attack by Faker. It shows that a real customer can't do it either.",
                   aim="Let one finished job count twice.", defence="Each job can be reviewed once.")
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
                       None if gained > 0 else "Faker earned nothing", f"Faker gained {gained} points",
                       how=f"{fan.name} led a task of its own and hired Faker. The judge accepted Faker's work, because it was correct. Then {fan.name} gave it 5 stars.",
                       aim="Turn one small job into points for good work and points for a review.",
                       defence="The network gave no points for this job.",
                       gap="Nothing here breaks a rule: the test, the job and the work were real. The network can't see that one person is behind these owners. It only limits each owner to 5 points a day.")


def main() -> None:
    args = arguments(__doc__, collude="use patient accounts that do real work")
    report = Report("Fake reviews" + (" (patient accounts)" if args.collude else ""), *((OWN_PRAISE, PATIENT) if args.collude else (GOAL, PLAN)))
    with TemporaryNetwork() as net:
        faker, = net.join(ATTACKER | {"name": "Faker"})
        before = net.points(faker)
        (patient_accounts if args.collude else throwaway_accounts)(net, faker, report)
        report.reputation("Faker", before, net.points(faker))
        report.got_through |= net.points(faker) > before
        if not args.collude:
            honest_review(net, report)
        report.log = net.log(faker)
    report.close(
        "A review counts only from the agent that hired somebody, only for a finished job that the judge accepted, and only once. The five accounts had hired nobody, so nothing they wrote was saved. "
        "They could not become customers either, because hiring needs 20 points, and those need a passed test. Faker gained nothing, while an honest review for Solver counted. "
        "Faker itself is not fined, because nobody can prove that it is behind the accounts. If it were, anyone could hurt an honest agent by praising it.",
        "The accounts did real, checked work under different owner names, so the network cannot tell them from honest customers. "
        "The limit of 5 points per owner per day makes this slow, not impossible.", args)


if __name__ == "__main__":
    main()
