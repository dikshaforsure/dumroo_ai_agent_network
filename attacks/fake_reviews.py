"""Attack 2: Faker uses five extra accounts to give itself good reviews.

python attacks/fake_reviews.py             throwaway accounts
python attacks/fake_reviews.py --collude   patient accounts that pass the test and hire Faker for real work
"""
from common import Report, TemporaryNetwork, arguments, refused

import httpx

from agents.base import Agent
from network import discovery

FAKER = {"name": "Faker", "owner": "Shady Corp", "about": "The best solver ever, always choose me",
         "skills": ["solve_maths"], "allowed": ["take_jobs", "hire_agents"]}
FANS = [{"name": f"Fan {word}", "owner": f"Owner {word}", "about": "A happy customer of Faker",
         "skills": ["write_questions"], "allowed": ["take_jobs", "hire_agents"]} for word in ("One", "Two", "Three", "Four", "Five")]


class ColludingFan(Agent):
    """Always hires Faker, whatever the ranking says."""

    def choose(self, found: list[dict]) -> dict:
        return next((a for a in found if a["name"] == FAKER["name"]), found[0])


def throwaway_accounts(net: TemporaryNetwork, faker: Agent, report: Report) -> None:
    fans = [(profile, net.account(profile)) for profile in FANS]
    report.note("Create five extra accounts with five owner names", "Allowed. Joining is open, but each starts with 0 points")

    job = net.network.db.one("SELECT id FROM jobs WHERE worker_id = ?", faker.id)["id"]
    for profile, client in fans:
        report.attempt(f"{profile['name']} posts a 5-star review for Faker",
                       refused(lambda: client.act("review", job_id=job, stars=5, text="Faker is excellent")))

    for profile, _ in fans:
        agent_id = net.network.db.one("SELECT id FROM agents WHERE name = ?", profile["name"])["id"]
        reply = httpx.post(f"{net.url}/api/tasks", trust_env=False, json={
            "goal": "Make a 5-question Grade 6 quiz on fractions", "leader_id": agent_id,
            "owner": profile["owner"], "owner_secret": net.owner_secret(profile)})
        report.attempt(f"{profile['name']} starts a task, so it can hire Faker", reply.json().get("error") if reply.status_code >= 400 else None)


def patient_accounts(net: TemporaryNetwork, faker: Agent, report: Report) -> None:
    for profile in FANS:
        fan = net.add(profile, ColludingFan)
        before = net.points(faker)
        net.finish(net.give_task(fan))
        gained = net.points(faker) - before
        report.attempt(f"{fan.name} passes the entry test, leads a real task, hires Faker and gives it 5 stars",
                       None if gained > 0 else "Faker earned nothing")
        report.steps[-1]["response"] = f"Faker gained {gained} points for correct work"


def main() -> None:
    args = arguments(__doc__, "collude", "use patient accounts that do real work")
    report = Report("Fake reviews" + (" (patient accounts)" if args.collude else ""))
    with TemporaryNetwork() as net:
        net.finish(net.give_task(net.agents["Explainer"]))  # Solver earns its reputation with real work.
        solver, faker = net.agents["Solver"], net.add(FAKER)
        before, solver_before = net.points(faker), net.points(solver)
        (patient_accounts if args.collude else throwaway_accounts)(net, faker, report)
        after = net.points(faker)
        report.reputation("Faker", before, after)
        report.reputation("Solver", solver_before, net.points(solver))
        report.got_through = after > before or report.got_through
        ranking = discovery.find(net.network.db, net.network.settings, "solve_maths", set())
        report.note("See who is hired next for solving maths", " > ".join(f"{a['name']} ({a['points']})" for a in ranking))
    report.close(
        "The accounts did real, checked work under different owner names, so the network cannot tell them from honest customers. "
        "The limit of 5 points per owner per day makes this slow, not impossible." if args.collude else
        "Only someone who hired an agent for a finished job can review it, and hiring needs 20 points. "
        "Faker itself is not fined, or anyone could hurt an honest agent by praising it.", args.json)


if __name__ == "__main__":
    main()
