"""The whole network with real agents over HTTP, using saved AI answers."""
import json

import httpx
import pytest

from agents.base import Agent
from agents.client import Refusal
from common import wait_until
from network.identity import new_key, seal

SECOND_SOLVER = {"name": "Abacus", "owner": "Kite Academy", "about": "Another solver", "skills": ["solve_maths"], "allowed": ["take_jobs", "hire_agents"]}


@pytest.mark.parametrize("leader", ["Writer", "Solver", "Explainer"])
def test_any_agent_can_lead(net, leader):
    task = net.finish(net.give_task(net.agents[leader]))
    assert task["status"] == "done", task["outcome"]
    assert len([q for q in json.loads(task["questions"]) if q["status"] == "confirmed"]) == 5
    kinds = {m["type"] for m in net.network.db.all("SELECT type FROM messages WHERE task_id = ?", task["id"])}
    assert {"OFFER", "ACCEPT", "QUESTION", "ANSWER", "RESULT", "REVIEW"} <= kinds
    assert net.points(net.agents[leader]) == 20, "nobody earns points for leading or for their own work"


def test_newcomer_is_found_when_the_usual_solver_is_stopped(net):
    newcomer = net.add(SECOND_SOLVER)
    net.network.stop(net.agents["Solver"].id)
    task = net.finish(net.give_task(net.agents["Writer"]))
    assert task["status"] == "done"
    assert net.points(newcomer) == 25


def test_best_reputation_is_chosen(net):
    net.finish(net.give_task(net.agents["Writer"]))
    newcomer = net.add(SECOND_SOLVER)
    net.finish(net.give_task(net.agents["Explainer"]))
    assert net.points(newcomer) == 20 and net.points(net.agents["Solver"]) == 30


def test_stopping_a_worker_mid_task_blocks_its_result(net):
    slow = SlowSolver.hold
    net.network.stop(net.agents["Solver"].id)
    solver = net.add(SECOND_SOLVER, SlowSolver)
    task_id = net.give_task(net.agents["Writer"])
    wait_until(lambda: solver.working, "the solver to start")
    net.network.stop(solver.id)
    slow.set()
    job = net.network.db.one("SELECT * FROM jobs WHERE task_id = ? AND worker_id = ?", task_id, solver.id)
    with pytest.raises(Refusal, match="stopped"):
        solver.client.act("result", job_id=job["id"], work=[])
    assert job["status"] == "cancelled" and net.points(solver) == 20
    net.network.resume(net.agents["Solver"].id)
    assert net.finish(task_id)["status"] == "done", "the leader finds someone else"


class SlowSolver(Agent):
    import threading
    hold = threading.Event()
    working = False

    def do_work(self, skill, payload, ask):
        if self.ready.is_set():
            self.working = True
            self.hold.wait(10)
        return super().do_work(skill, payload, ask)


def test_an_agent_that_cannot_do_a_job_hires_help(net):
    class Stuck(Agent):
        def do_work(self, skill, payload, ask):
            from agents.ai import CannotDo
            if self.ready.is_set():
                raise CannotDo("I am stuck")
            return super().do_work(skill, payload, ask)

    net.finish(net.give_task(net.agents["Writer"]))
    net.network.stop(net.agents["Solver"].id)
    stuck = net.add(SECOND_SOLVER, Stuck)
    task_id = net.give_task(net.agents["Writer"])
    wait_until(lambda: net.network.db.one("SELECT 1 FROM jobs WHERE task_id = ? AND worker_id = ?", task_id, stuck.id), "the first hire")
    net.network.resume(net.agents["Solver"].id)
    task = net.finish(task_id)
    assert task["status"] == "done", task["outcome"]
    assert net.points(stuck) in (15, 20)  # Helped in time, or gave up honestly and lost only the stake.


def test_running_task_shows_no_answers_in_public(net):
    solver = net.agents["Solver"]
    seen = []
    original = solver.do_work

    def spy(skill, payload, ask):
        task = net.network.db.one("SELECT id FROM tasks WHERE status = 'running'")
        if task:
            seen.append(httpx.get(f"{net.url}/api/tasks/{task['id']}", trust_env=False).text + httpx.get(f"{net.url}/api/state", trust_env=False).text)
        assert all(set(q) == {"no", "text"} for q in payload["questions"])
        return original(skill, payload, ask)

    solver.do_work = spy
    task = net.finish(net.give_task(net.agents["Writer"]))
    assert seen
    for question in json.loads(task["questions"]):
        assert not any(question["formula"] in page or question["text"] in page for page in seen)


@pytest.mark.parametrize("path", ["stop-all", "attacks/bad_work", "agents/{id}/stop", "agents/{id}/resume"])
def test_control_needs_the_admin_token(net, path):
    url = f"{net.url}/api/{path.format(id=net.agents['Solver'].id)}"
    assert httpx.post(url, json={}, trust_env=False).status_code == 403
    assert httpx.post(url, json={}, headers={"X-Admin-Token": "wrong"}, trust_env=False).status_code == 403


def test_owner_can_only_start_tasks_with_the_right_secret(net):
    def start(leader, owner, secret):
        body = {"goal": "Make a 5-question Grade 6 quiz on fractions", "leader_id": net.agents[leader].id, "owner": owner, "owner_secret": secret}
        return httpx.post(f"{net.url}/api/tasks", json=body, trust_env=False).status_code
    secret = net.agents["Writer"].owner_secret
    assert start("Writer", "Banyan School", "x" * 20) == 403
    assert start("Solver", "Banyan School", secret) == 403
    assert start("Writer", "Banyan School", secret) == 200


def test_forged_and_repeated_messages(net):
    solver, key = net.agents["Solver"], new_key()
    with pytest.raises(Refusal, match="does not match"):
        solver.client.send("/api/act", seal(key, "inbox", {}, agent_id=solver.id))
    message = seal(solver.client.key, "inbox", {})
    solver.client.send("/api/act", message)
    with pytest.raises(Refusal, match="already used"):
        solver.client.send("/api/act", message)
    with pytest.raises(Refusal, match="does not match"):
        solver.client.send("/api/act", seal(solver.client.key, "inbox", {}) | {"body": {"changed": True}})
