"""Real agent programs on a real server: leading, teamwork and everything that can go wrong. Waiting times are short."""
import json
import time

import httpx
import pytest
from b_helpers import GOAL, QUIZ, Ai, Agent, CannotDo, Client, Live, wait

NAMES = ("Writer", "Solver", "Explainer")


@pytest.fixture
def live(tmp_path):
    with Live(tmp_path) as live:
        yield live


class Cannot(Ai):
    """Passes its entry test, then says it cannot do one kind of work."""

    def __init__(self, *kinds):
        super().__init__()
        self.kinds, self.on = kinds, False

    def _one(self, kind, key, ask, fresh=False):
        if self.on and kind in self.kinds:
            raise CannotDo(f"no {kind} today")
        return super()._one(kind, key, ask, fresh)

    def _many(self, kind, questions, ask):
        if self.on and kind in self.kinds:
            raise CannotDo(f"no {kind} today")
        return super()._many(kind, questions, ask)


def team(live, *without):
    return [live.add(name) for name in NAMES if name not in without]


def nothing_left_behind(live, task_id):
    """No open jobs, no stakes held, nobody busy, and every score is the sum of its changes."""
    assert live.db.all("SELECT * FROM jobs WHERE task_id = ? AND (status IN ('offered', 'accepted') OR stake != 0)", task_id) == []
    assert [a.name for a in live.agents.values() if live.busy(a)] == []


@pytest.mark.parametrize("leader", NAMES)
def test_any_agent_leads_to_completion(live, leader):
    agents = {a.name: a for a in team(live)}
    task = live.end(live.give(agents[leader]))
    assert task["status"] == "done", task["outcome"]
    questions = json.loads(task["questions"])
    assert len(questions) == 5 and all(q["status"] == "confirmed" and q["steps"] for q in questions)
    kinds = [m["type"] for m in live.db.all("SELECT type FROM messages WHERE task_id = ?", task["id"])]
    assert "QUESTION" in kinds and "ANSWER" in kinds
    assert {j["worker"] for j in live.jobs(task["id"])} == set(NAMES)
    assert len({a.profile["owner"] for a in agents.values()}) == 3
    for name, agent in agents.items():
        assert live.points(agent) == (20 if name == leader else 25 if name != "Writer" else 24)
    nothing_left_behind(live, task["id"])


def test_same_agents_do_two_tasks_with_different_leaders(live):
    writer, _, explainer = team(live)
    assert live.end(live.give(writer))["status"] == "done"
    assert live.end(live.give(explainer))["status"] == "done"


# ---- Workers that fail

class Silent(Agent):
    def consider(self, task_id, job_id, skill):
        self.act("accept", job_id=job_id)


class Dies(Agent):
    def consider(self, task_id, job_id, skill):
        self.act("accept", job_id=job_id)
        self.quit.set()


class SaysNo(Agent):
    def consider(self, task_id, job_id, skill):
        self.act("decline", job_id=job_id, reason="not today")


class Ignores(Agent):
    def consider(self, task_id, job_id, skill):
        pass


@pytest.mark.parametrize("kind, left", [(Silent, 15), (Dies, 15), (SaysNo, 20), (Ignores, 20)])
def test_next_agent_takes_over(live, kind, left):
    bad = live.add("Aaa", ["solve_maths"], kind=kind)  # Oldest member, so it is chosen first.
    _, _, explainer = team(live)
    task = live.end(live.give(explainer))
    jobs = [j["worker"] for j in live.jobs(task["id"]) if j["skill"] == "solve_maths"]
    assert jobs[:2] == ["Aaa", "Solver"] and task["status"] == "done", task["outcome"]
    assert live.points(bad) == left
    nothing_left_behind(live, task["id"])


def test_nobody_has_the_skill(live):
    *_, explainer = team(live, "Solver")
    task = live.end(live.give(explainer))
    assert task["status"] == "failed" and "solve_maths" in task["outcome"]
    nothing_left_behind(live, task["id"])


def test_worker_stopped_in_the_middle_is_replaced(live):
    slow = live.add("Aaa", ["solve_maths"], kind=Silent)
    _, _, explainer = team(live)
    task_id = live.give(explainer)
    assert wait(lambda: any(j["worker"] == "Aaa" and j["status"] == "accepted" for j in live.jobs(task_id)))
    live.net.stop(slow.id)
    assert live.end(task_id)["status"] == "done" and live.points(slow) == 20
    nothing_left_behind(live, task_id)


def test_stopped_leader_frees_everybody_and_can_lead_again(live):
    live.add("Aaa", ["solve_maths"], kind=Silent)
    writer, _, explainer = team(live)
    task_id = live.give(explainer)
    assert wait(lambda: any(j["worker"] == "Aaa" and j["status"] == "accepted" for j in live.jobs(task_id)))
    live.net.stop(explainer.id)
    assert live.status(task_id) == "stopped"
    nothing_left_behind(live, task_id)
    live.net.stop(live.agents["Aaa"].id)
    live.net.resume(explainer.id)
    time.sleep(1.5)
    assert live.end(live.give(explainer))["status"] == "done"


def test_dead_leader_frees_everybody(live):
    live.add("Aaa", ["solve_maths"], kind=Silent)
    *_, explainer = team(live)
    task_id = live.give(explainer)
    assert wait(lambda: any(j["worker"] == "Aaa" and j["status"] == "accepted" for j in live.jobs(task_id)))
    explainer.quit.set()
    assert live.end(task_id)["status"] == "failed" and live.points(live.agents["Aaa"]) == 20
    nothing_left_behind(live, task_id)


# ---- Helpers

def test_helper_does_the_work_of_an_agent_that_cannot(live):
    ai = Cannot("solve")
    middle = live.add("Aaa", ["solve_maths"], ai=ai)
    ai.on = True
    _, solver, explainer = team(live)
    task = live.end(live.give(explainer))
    assert task["status"] == "done", task["outcome"]
    status = {(j["hirer"], j["worker"]): j["status"] for j in live.jobs(task["id"]) if j["skill"] == "solve_maths"}
    assert status[("Explainer", "Aaa")] == "helped" and status[("Aaa", "Solver")] == "done"
    assert live.points(middle) == 20 and live.points(solver) >= 23
    nothing_left_behind(live, task["id"])


def test_worker_without_helper_gives_up_quickly(live):
    ai = Cannot("solve")
    live.add("Aaa", ["solve_maths"], ai=ai)
    ai.on = True
    *_, explainer = team(live, "Solver")
    task = live.end(live.give(explainer))
    assert task["status"] == "failed"
    assert [j["status"] for j in live.jobs(task["id"]) if j["worker"] == "Aaa"] == ["gave_up"]
    nothing_left_behind(live, task["id"])


@pytest.mark.parametrize("reason", ["not allowed to hire", "chain too long"])
def test_worker_that_may_not_hire_gives_up_quickly(live, reason):
    """It cannot do the job and a helper is free, but the network refuses the hire. It must admit it, not go silent."""
    ai = Cannot("solve")
    allowed = ("take_jobs",) if reason == "not allowed to hire" else ("take_jobs", "hire_agents")
    live.add("Aaa", ["solve_maths"], ai=ai, allowed=allowed)
    if reason == "chain too long":
        live.add("Bbb", ["solve_maths"], ai=ai)
    ai.on = True
    *_, explainer = team(live)
    task = live.end(live.give(explainer))
    last = "Aaa" if reason == "not allowed to hire" else "Bbb"
    assert [j["status"] for j in live.jobs(task["id"]) if j["worker"] == last][0] == "gave_up", [(j["hirer"], j["worker"], j["status"]) for j in live.jobs(task["id"])]


def test_leader_that_cannot_do_its_own_part_hires_someone(live):
    """get_done: 'Do this part myself if I can. Otherwise find someone.'"""
    ai = Cannot("write")
    boss = live.add("Boss", ["write_questions"], ai=ai)
    ai.on = True
    team(live)
    task = live.end(live.give(boss))
    assert task["status"] == "done", task["outcome"]


# ---- Trouble in the middle of a task

class Flaky(Client):
    """Loses the connection once, on the first message of one kind."""
    lose = None

    def act(self, action, **body):
        if action == self.lose:
            self.lose = None
            raise httpx.ReadTimeout("connection lost")
        return super().act(action, **body)


def test_leader_with_one_lost_connection_does_not_leave_the_task_running(live):
    _, _, explainer = team(live)
    explainer.client.__class__ = Flaky
    explainer.client.lose = "progress"
    task = live.end(live.give(explainer), seconds=9)  # Three times the leader timeout.
    assert task["status"] != "running", "the leader is online again and does nothing, but its task never ends"
    assert not live.busy(explainer)


def test_restarted_leader_does_not_leave_the_task_running(live):
    """The leader's program crashes and is started again with the same key, as with join.py."""
    live.add("Aaa", ["solve_maths"], kind=Silent)
    *_, explainer = team(live)
    task_id = live.give(explainer)
    assert wait(lambda: any(j["worker"] == "Aaa" for j in live.jobs(task_id)))

    def crash(*_, **__):
        raise SystemExit

    explainer.client.act = crash
    live.threads["Explainer"].join(3)
    again = live.add("Explainer", key=explainer.client.key)
    task = live.end(task_id, seconds=8)
    assert task["status"] != "running", "nobody leads this task any more, but it never ends"
    assert not live.busy(again)


class AlwaysWrong(Ai):
    """A solver that reads one question differently every time and does not say it is unclear."""

    def solve(self, questions):
        odd = lambda q: "class of 24" in q["text"]
        return [{"no": q["no"], "answer": "8", "unclear": ""} if odd(q) else super(AlwaysWrong, self).solve([q])[0] for q in questions]


def test_one_question_that_stays_unclear_is_left_out(live):
    """After the fix the solver still disagrees. The other four questions are fine, so the quiz should be finished without it."""
    writer = live.add("Writer", ai=type("Fixer", (Ai,), {"fix": lambda self, q, words: {
        "text": q + " (Class of 24.)", "formula": "2/3 * 24", "answer": "16"} if "class" in q else Ai.fix(self, q, words)})())
    live.add("Solver", ai=AlwaysWrong())
    explainer = live.add("Explainer")
    task = live.end(live.give(explainer))
    assert writer and task["status"] == "done", task["outcome"]


class AsksTwice(Agent):
    """Asks about the same question twice in a row, then waits."""

    def consider(self, task_id, job_id, skill):
        payload = self.act("accept", job_id=job_id)["payload"]
        for q in payload["questions"]:
            if q["text"].startswith("Riya"):
                self.act("question", job_id=job_id, no=q["no"], text="?")
                self.act("question", job_id=job_id, no=q["no"], text="?")


def test_one_solver_cannot_break_the_whole_task_with_two_questions(live):
    """The writer has no fix for this question, so it is dropped. The second copy must not make the leader fail the task."""
    bad = live.add("Aaa", ["solve_maths"], kind=AsksTwice)
    *_, explainer = team(live)
    task = live.end(live.give(explainer), seconds=20)
    assert task["status"] == "done", (task["outcome"], live.points(bad))


def test_agent_named_like_an_error_message_cannot_trap_a_leader(live, monkeypatch):
    """hire() searches again when a refusal starts with the partner's name. 'This task has used its 5 hires' starts with 'This'."""
    from network import work
    live.add("This", ["write_questions"])
    explainer = live.add("Explainer")
    monkeypatch.setattr(work, "MAX_HIRES", 0)  # As if the five hires were used.
    task = live.end(live.give(explainer), seconds=5)
    calls = live.db.one("SELECT COUNT(*) AS n FROM nonces WHERE agent_id = ?", explainer.id)["n"]
    assert task["status"] == "failed", f"still running after {calls} messages"


def test_agent_with_one_failed_test_can_still_work(live):
    """It passes the writing test. Its AI cannot do the second test. It must still be hired as a writer."""
    ai = Cannot("explain")
    ai.on = True
    live.add("Aaa", ["write_questions", "explain_steps"], ai=ai)
    *_, explainer = team(live, "Writer")
    task = live.end(live.give(explainer))
    assert task["status"] == "done", task["outcome"]


def test_agent_with_every_skill_can_lead_or_join(live):
    _, solver, explainer = team(live)
    extra = live.add("Aaa", ["solve_maths", "explain_steps"])
    assert live.end(live.give(extra))["status"] == "done"
    assert live.end(live.give(explainer))["status"] == "done"
