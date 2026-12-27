"""run.py: starting, restarting, --fresh, busy ports and live mode without a key."""
import pytest

from c_helpers import Program, Running, free_port, until


def points(net):
    return {a["name"]: a["points"] for a in net.state()["agents"]}


def test_restart_keeps_agents_points_and_the_stopped_state(tmp_path):
    with Running(tmp_path) as net:
        net.trained("Writer", "Solver", "Explainer")
        assert net.finish(net.start_task("Writer"))["status"] == "done"
        until(lambda: net.agent("Solver")["points"] == 25, "the review")
        net.control("Solver", "stop")
        before, ids = points(net), {a["id"] for a in net.state()["agents"]}
    with Running(tmp_path) as net:
        until(lambda: net.post("/api/tasks", {"goal": "x", "leader_id": net.agent("Solver")["id"]}).json()["error"] == "Solver is stopped", "an answer")
        assert points(net) == before and {a["id"] for a in net.state()["agents"]} == ids
        assert net.agent("Solver")["status"] == "stopped"


def test_task_given_right_after_restart_and_resume_is_done(tmp_path):
    """If the network accepts a task, the agent must not throw it away."""
    with Running(tmp_path) as net:
        net.trained("Writer", "Solver", "Explainer").control("Solver", "stop")
    with Running(tmp_path) as net:
        until(lambda: all(net.agent(n) for n in ("Writer", "Explainer")), "the agents")
        net.control("Solver", "resume")
        task = net.finish(net.start_task("Solver"))
        assert task["status"] == "done", task["outcome"]


def test_killed_in_the_middle_of_a_job_returns_the_stake(tmp_path):
    with Running(tmp_path, pace=0.3) as net:
        net.trained("Writer", "Solver", "Explainer")
        task_id = net.start_task("Writer")
        until(lambda: net.agent("Solver")["points"] == 15, "Solver to stake")
    with Running(tmp_path) as net:
        task = net.task(task_id)
        assert (task["status"], task["outcome"]) == ("failed", "The network was restarted")
        assert net.agent("Solver")["points"] == 20


def test_fresh_forgets_everything(tmp_path):
    with Running(tmp_path) as net:
        old = {a["id"] for a in net.trained("Writer", "Solver", "Explainer").state()["agents"]}
        net.control("Solver", "stop")
    with Running(tmp_path, "--fresh") as net:
        net.trained("Writer", "Solver", "Explainer")
        state = net.state()
        assert not old & {a["id"] for a in state["agents"]} and len(state["agents"]) == 3
        assert all(a["status"] == "active" for a in state["agents"]) and state["tasks"] == []


def test_busy_port_gives_a_clear_message(shared, tmp_path):
    with Program("run.py", "--port", shared.port, "--data", tmp_path) as second:
        assert second.wait(20) not in (0, None)
        assert f"Could not start on port {shared.port}. Is it already in use?" in second.output
        assert "Traceback" not in second.output


def test_starting_it_twice_does_not_end_the_running_task(tmp_path):
    """A second `python run.py` cannot start, so it must not touch the first one's tasks."""
    with Running(tmp_path, pace=0.3) as net:
        net.trained("Writer", "Solver", "Explainer")
        task_id = net.start_task("Writer")
        with Program("run.py", "--port", net.port, "--data", tmp_path) as second:
            assert second.wait(20) not in (0, None)
        task = net.task(task_id)
        assert task["status"] in ("running", "done"), task["outcome"]


def test_fresh_while_it_is_running_does_not_lose_the_keys(tmp_path):
    """It cannot start on a busy port, so it must not have deleted the running network's private keys."""
    with Running(tmp_path) as net:
        net.trained("Writer", "Solver", "Explainer")
        before = {p.name: p.read_text() for p in (tmp_path / "keys").iterdir()}
        with Program("run.py", "--fresh", "--port", net.port, "--data", tmp_path) as second:
            assert second.wait(20) not in (0, None)
        folder = tmp_path / "keys"
        assert folder.exists() and {p.name: p.read_text() for p in folder.iterdir()} == before
        assert "Traceback" not in second.output


@pytest.mark.parametrize("script", [["run.py"], ["join.py", "agents/profiles/guests/second_solver.json"]])
def test_live_without_a_key_stops_with_a_clear_message(script, tmp_path):
    ports = ["--port", free_port()] if script[0] == "run.py" else []
    with Program(*script, "--live", "--data", tmp_path / "live", *ports) as program:
        assert program.wait(20) not in (0, None)
        assert "GROQ_API_KEY" in program.output and "Traceback" not in program.output
        assert not (tmp_path / "live").exists()
