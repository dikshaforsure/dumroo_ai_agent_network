"""Attack 1: a bad agent pretends to be Solver to use its identity and reputation.

python attacks/impersonation.py
"""
from common import Report, TemporaryNetwork, arguments, refused

from agents.client import Client
from network.identity import new_key, seal

IMPERSONATOR = {"name": "Impersonator", "owner": "Shady Corp", "about": "Claims to solve maths",
                "skills": ["solve_maths"], "allowed": ["take_jobs", "hire_agents"]}


def main() -> None:
    args = arguments(__doc__)
    report = Report("Impersonation")
    with TemporaryNetwork() as net:
        solver = net.agents["Solver"]
        overheard = listen_in(solver.client)
        net.finish(net.give_task(net.agents["Explainer"]))  # Solver earns its reputation with real work.
        bad = net.add(IMPERSONATOR)
        bad.quit.set()  # From here the script drives it by hand.
        solver_before, bad_before = net.points(solver), net.points(bad)

        # Both use an action that would work if the defence were missing, so a refusal really proves something.
        forged = seal(bad.client.key, "inbox", {}, agent_id=solver.id)
        report.attempt("Act as Solver and read its private messages, signed with its own key", refused(lambda: bad.client.send("/api/act", forged)))

        genuine = next(m for m in reversed(overheard) if m["action"] == "inbox")
        report.attempt("Send a copy of a real, signed message from Solver", refused(lambda: bad.client.send("/api/act", genuine)))

        for name in ("Solver", "S0lver"):
            copycat = Client(net.url, new_key())
            profile = IMPERSONATOR | {"name": name}
            report.attempt(f"Join again under the name {name}", refused(lambda: copycat.register(profile, net.owner_secret(profile))))

        report.reputation("Impersonator", bad_before, net.points(bad))
        report.reputation("Solver", solver_before, net.points(solver))
        report.got_through |= net.points(solver) != solver_before or net.points(bad) > bad_before
    report.close("Every message must be signed by the key behind the id it claims, and works only once. "
                 "A stolen private key would still get through.", args.json)


def listen_in(client: Client) -> list[dict]:
    """Copy everything this agent sends, as someone watching the connection could."""
    copies, send = [], client.send

    def copying_send(path: str, envelope: dict) -> dict:
        copies.append(envelope)
        return send(path, envelope)

    client.send = copying_send
    return copies


if __name__ == "__main__":
    main()
