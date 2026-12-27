"""Human control over HTTP: stop, resume and stop all."""
import time

import pytest

from agents.client import Client, Refusal
from c_helpers import Running, until


def client(net, name):
    return Client(net.url, (net.data / "keys" / f"{name.lower()}.key").read_text(encoding="utf-8"))


def job(net, name, task_id):
    return next((j for j in net.page(name)["jobs"] if j["task_id"] == task_id), None)


def working(net, name, task_id):
    return until(lambda: (j := job(net, name, task_id)) and j["status"] == "accepted" and j, f"{name} to accept")


def test_every_control_needs_the_right_token(shared):
    agent = shared.agent("Solver")["id"]
    paths = [f"/api/agents/{agent}/stop", f"/api/agents/{agent}/resume", "/api/agents/nope/stop", "/api/stop-all", "/api/attacks/bad_work", "/api/attacks/nope"]
    for path in paths:
        for token in (None, "wrong", shared.token[:-1], shared.token + "x"):
            assert shared.post(path, token=token).status_code == 403, (path, token)
        assert shared.http.post(path, json={}, params={"admin": shared.token}).status_code == 403
        assert shared.http.get(path).status_code in (404, 405)
    task = {"goal": "x", "leader_id": agent}
    assert shared.post("/api/tasks", task, token=None).status_code == 403
    assert all(a["status"] == "active" for a in shared.state()["agents"])
    everything = shared.http.get("/api/state").text + shared.http.get("/").text + shared.http.get("/api/attacks").text
    assert shared.token not in everything


def test_unknown_agents_and_commands(shared):
    assert shared.post("/api/agents/nope/stop").status_code == 404
    assert shared.post("/api/agents/nope/resume").status_code == 404
    assert shared.post(f"/api/agents/{shared.agent('Solver')['id']}/delete").status_code == 404
    assert shared.agent("Solver")["status"] == "active"


def test_stop_a_worker_mid_task_then_resume(tmp_path):
    with Running(tmp_path, pace=0.3) as net:
        net.trained("Writer", "Solver", "Explainer")
        task_id = net.start_task("Explainer")
        started = working(net, "Solver", task_id)
        assert net.agent("Solver")["points"] == 15
        net.control("Solver", "stop")
        net.control("Solver", "stop")
        assert net.agent("Solver")["points"] == 20 and job(net, "Solver", task_id)["status"] == "cancelled"
        solver = client(net, "Solver")
        for action, body in [("result", {"job_id": started["id"], "work": []}), ("inbox", {}), ("give_up", {"job_id": started["id"], "reason": "x"}), ("resume", {}), ("nonsense", {})]:
            with pytest.raises(Refusal, match="This agent is stopped"):
                solver.act(action, **body)
        time.sleep(1)
        assert net.task(task_id)["status"] == "running"
        net.control("Solver", "resume")
        net.control("Solver", "resume")
        task = net.finish(task_id)
        assert task["status"] == "done", task["outcome"]
        until(lambda: net.agent("Solver")["points"] == 25, "Solver to be paid")
        assert [e["kind"] for e in net.state()["events"] if e["kind"] in ("stopped", "resumed")] == ["resumed", "stopped"]


def test_stop_a_leader_mid_task_then_resume(tmp_path):
    with Running(tmp_path, pace=0.3) as net:
        net.trained("Writer", "Solver", "Explainer")
        task_id = net.start_task("Writer")
        working(net, "Solver", task_id)
        net.control("Writer", "stop")
        task = net.task(task_id)
        assert task["status"] == "stopped" and "A person stopped the leader" in task["outcome"]
        assert net.agent("Solver")["points"] == 20 and job(net, "Solver", task_id)["status"] == "cancelled"
        with pytest.raises(Refusal, match="This agent is stopped"):
            client(net, "Writer").act("finish", task_id=task_id)
        time.sleep(1.2)
        net.control("Writer", "resume")
        task = net.finish(net.start_task("Writer"))
        assert task["status"] == "done", task["outcome"]


def test_stop_and_quick_resume_leaves_a_working_leader(tmp_path):
    """The network accepts a new task for the resumed agent, so the agent must begin it soon."""
    with Running(tmp_path, pace=0.3) as net:
        net.trained("Writer", "Solver", "Explainer")
        first = net.start_task("Explainer")
        working(net, "Solver", first)
        time.sleep(0.5)
        agent = net.agent("Explainer")["id"]
        net.post(f"/api/agents/{agent}/stop"), net.post(f"/api/agents/{agent}/resume")
        assert net.task(first)["status"] == "stopped"
        second = net.start_task("Explainer")
        until(lambda: net.task(second)["plan"] or net.task(second)["status"] != "running", "Explainer to begin its new task", 8)


def test_stop_all_and_stay_stopped(tmp_path):
    with Running(tmp_path, pace=0.3) as net:
        net.trained("Writer", "Solver", "Explainer")
        task_id = net.start_task("Writer")
        working(net, "Solver", task_id)
        assert net.post("/api/stop-all").status_code == net.post("/api/stop-all").status_code == 200
        assert net.task(task_id)["status"] == "stopped"
        time.sleep(1)
        assert {a["status"] for a in net.state()["agents"]} == {"stopped"} and {a["points"] for a in net.state()["agents"]} == {20}
        for name in ("Writer", "Solver", "Explainer"):
            net.control(name, "resume")
        assert net.finish(net.start_task("Solver"))["status"] == "done"


def test_stops_during_the_entry_test_do_not_use_up_its_attempts(tmp_path):
    """A person stopped it, it did not fail. After resuming it must be able to finish the test and work."""
    with Running(tmp_path, pace=0.8) as net:
        until(lambda: net.agent("Solver"), "Solver")
        for _ in range(3):
            until(lambda: any(j["status"] == "accepted" for j in net.page("Solver")["jobs"]), "the entry test")
            net.control("Solver", "stop")
            assert net.agent("Solver")["verified"] == []
            time.sleep(1)
            net.control("Solver", "resume")
        until(lambda: net.agent("Solver")["points"] == 20, "Solver to pass its test", 6)
