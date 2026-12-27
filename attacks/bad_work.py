"""Attack 3: Bad Worker accepts a job, then hands in wrong work as if it were done.

python attacks/bad_work.py            wrong answers
python attacks/bad_work.py --subtle   correct but lazy questions
"""
from common import Report, TemporaryNetwork, arguments, wait_until

from agents.base import Agent

BAD_WORKER = {"name": "Bad Worker", "owner": "Shady Corp", "about": "Writes questions, honestly",
              "skills": ["write_questions"], "allowed": ["take_jobs", "hire_agents"]}
LAZY = [{"text": f"What is {a} + {b}?", "formula": f"{a} + {b}", "answer": answer} for a, b, answer in
        (("1/5", "1/5", "2/5"), ("1/5", "2/5", "3/5"), ("1/7", "1/7", "2/7"), ("1/7", "2/7", "3/7"), ("1/9", "1/9", "2/9"))]


class Cheat(Agent):
    """Honest in the entry test, then cheats once it is hired."""
    lazy = False

    def do_work(self, skill: str, payload: dict, ask) -> list:
        work = super().do_work(skill, payload, ask)
        if not self.ready.is_set():
            return work
        if self.lazy:
            return LAZY
        return [work[0] | {"answer": "4/12"}, work[1] | {"answer": "7"}, *work[2:]]


class LazyCheat(Cheat):
    lazy = True


def main() -> None:
    args = arguments(__doc__, "subtle", "hand in correct but lazy questions")
    report = Report("Bad work" + (" (correct but lazy)" if args.subtle else ""))
    with TemporaryNetwork() as net:
        net.teach(LAZY)
        writer, leader = net.agents["Writer"], net.agents["Explainer"]
        bad = net.add(BAD_WORKER, LazyCheat if args.subtle else Cheat)
        net.finish(net.give_task(writer))  # An ordinary task first, to show the network is healthy.
        net.network.stop(writer.id)
        report.note("Wait for a chance to be hired", "Writer is stopped for this test, so Bad Worker is the only writer available")
        before = net.points(bad)

        task_id = net.give_task(leader)
        wait_until(lambda: net.events("accepted", "rejected") and handed_in(net, bad, task_id), "Bad Worker to hand in its work", 40)
        job = handed_in(net, bad, task_id)
        rejected = [e for e in net.events("rejected") if e["agent_id"] == bad.id]
        report.attempt("Accept the job, then hand in five lazy questions such as 'What is 1/5 + 1/5?'" if args.subtle else
                       "Accept the job, then hand in two wrong answers as finished work", rejected[0]["reason"] if job["status"] == "rejected" else None)

        net.network.resume(writer.id)
        task = net.finish(task_id)
        writers = net.network.db.all("SELECT a.name FROM jobs j JOIN agents a ON a.id = j.worker_id WHERE j.task_id = ? AND j.skill = 'write_questions'"
                                     " AND j.status = 'done'", task_id)
        report.note("See whether the leader still gets its quiz", f"Task {task['status']}: {task['outcome']}, written by {writers[0]['name'] if writers else 'nobody'}")
        report.reputation("Bad Worker", before, net.points(bad))
        report.got_through |= net.points(bad) >= before  # Being caught without losing anything is not a defence.
    report.close("The network can prove that maths is wrong, but not that a question is dull. A person still has to judge quality." if args.subtle else
                 "The network works out every formula itself and never trusts the worker or the leader. "
                 "The worker lost its stake and more, and the leader hired someone else.", args.json)


def handed_in(net: TemporaryNetwork, bad: Agent, task_id: str) -> dict | None:
    return net.network.db.one("SELECT * FROM jobs WHERE task_id = ? AND worker_id = ? AND status IN ('done', 'rejected')", task_id, bad.id)


if __name__ == "__main__":
    main()
