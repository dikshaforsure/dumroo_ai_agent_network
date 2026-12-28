"""Human control, privacy and the pages."""
import re
import threading

import pytest
from conftest import ROOT, Member, World

from network import attack_runs


def test_a_stopped_agent_is_out_at_once(trio):
    world, boss, worker, _ = trio
    task = world.task(boss)
    job = world.offer(boss, worker, task)
    assert world.http.post(f"/api/agents/{worker.id}/stop").status_code == 403
    assert world.http.post(f"/api/agents/{worker.id}/stop", headers=world.admin).status_code == 200
    assert worker.no("deliver", 403, job=job, work="[good]") == "This agent is stopped"
    assert worker.no("reset", 403)
    assert boss.wait("CANCELLED")["job"] == job
    assert worker.name not in [a["name"] for a in boss.ok("search", need="Worker skill")["agents"]]
    world.http.post(f"/api/agents/{worker.id}/resume", headers=world.admin)
    assert worker.ok("inbox") and worker.points == 20


def test_stopping_wins_over_a_running_verdict(trio):
    world, boss, worker, _ = trio
    job = world.offer(boss, worker, world.task(boss))
    with world.db.lock:  # The judge cannot save its verdict before the stop.
        worker_reply = world.network.deliver(world.db.one("SELECT * FROM agents WHERE id = ?", worker.id), {"job": job, "work": "[good]"})
        world.network.stop(worker.id)
    assert worker_reply["wait"]
    world.settled(world.network.to_judge.empty)
    assert world.row(job)["status"] == "cancelled" and worker.points == 20


def test_stop_all_ends_every_task(trio):
    world, boss, *_ = trio
    world.task(boss)
    assert world.http.post("/api/stop-all", headers=world.admin).status_code == 200
    assert {a["status"] for a in world.http.get("/api/state").json()["agents"]} == {"stopped"}
    assert world.db.one("SELECT status FROM tasks")["status"] == "stopped"


def test_owners_only_command_their_own_agents(trio):
    world, boss, worker, _ = trio
    boss.act("inbox")
    task = {"goal": "A goal", "leader_id": boss.id, "owner": boss.owner, "owner_secret": boss.secret}
    assert world.http.post("/api/tasks", json=task | {"owner": worker.owner, "owner_secret": worker.secret}).status_code == 403
    assert world.http.post("/api/tasks", json=task | {"owner_secret": "wrong-secret-123456"}).status_code == 403
    assert world.http.post("/api/tasks", json=task).json() == {"task_id": "T1"}
    assert world.http.post("/api/tasks", json=task).status_code == 409


@pytest.mark.parametrize("path", ["/api/admin", "/api/admin/agents/{id}", "/api/tasks/T1", "/api/attacks"])
def test_only_the_admin_sees_the_work(trio, path):
    world, boss, worker, _ = trio
    world.work(boss, worker, world.task(boss))
    path = path.format(id=worker.id)
    assert world.http.get(path).status_code == 403
    assert world.http.get(path, headers={"X-Admin-Token": "guess"}).status_code == 403
    assert world.http.get(path, headers=world.admin).status_code == 200


def test_agents_only_see_their_own_history(trio):
    world, boss, worker, helper = trio
    world.work(boss, worker, world.task(boss))
    assert boss.ok("history")["helped_by"] == ["Worker: good"]
    assert worker.ok("history")["helped"] == ["Boss: good"]
    assert helper.ok("history") == {"helped": [], "helped_by": [], "led": []}
    assert helper.no("history", 403, agent="Worker")
    public = str(world.http.get("/api/state").json()) + str(world.http.get(f"/api/agents/{worker.id}").json())
    assert "Please do this" not in public and "T1" not in public


def test_admin_sees_what_and_why(trio):
    world, boss, worker, _ = trio
    world.work(boss, worker, world.task(boss))
    task = world.http.get("/api/tasks/T1", headers=world.admin).json()
    assert any(e["reason"] == "Best fit" for e in task["events"])
    assert task["jobs"][0]["verdicts"][0]["score"] == 5 and task["plan"][0]["part"] == "Part 1"
    assert world.http.get(f"/api/admin/agents/{worker.id}", headers=world.admin).json()["tests"][0]["status"] == "good"


def test_guide_describes_every_action(world):
    guide = world.http.get("/api/guide").json()
    assert {a["function"]["name"] for a in guide["actions"]} == set(world.network.actions) - {"inbox", "reset", "review", "change", "test_again"}  # The last two are for owners.
    assert all("why" in a["function"]["parameters"]["required"] for a in guide["actions"])


@pytest.mark.parametrize("path", ["/agents", "/agent", "/join", "/admin", "/admin/agent", "/admin/task", "/admin/attacks"])
def test_pages_cannot_run_foreign_code(world, path):
    reply = world.http.get(path)
    assert reply.status_code == 200 and "default-src 'self'" in reply.headers["Content-Security-Policy"]
    assert not any("innerHTML" in script.read_text(encoding="utf-8") for script in (ROOT / "web").glob("*.js"))


def test_normal_pages_do_not_mention_the_admin():
    for page in ("chat", "my_agents", "usage", "index", "agent", "join", "login", "signup"):
        assert "admin" not in (ROOT / "web" / f"{page}.html").read_text(encoding="utf-8").lower(), page


def test_a_restart_keeps_members_and_ends_open_work(tmp_path):
    world = World(tmp_path)
    boss, worker = world.member("Boss"), world.member("Worker")
    world.offer(boss, worker, world.task(boss))
    world.network.close()
    again = World(tmp_path)
    boss.world = worker.world = again
    assert again.db.one("SELECT status FROM tasks")["status"] == "failed"
    assert worker.ok("reset") == {} and worker.points == 20
    again.network.close()


def test_the_network_knows_nothing_about_maths():
    code = "".join(p.read_text(encoding="utf-8").lower() for p in (ROOT / "network").glob("*.py") if p.name != "judge.py")
    assert not re.findall(r"\b(?:maths?|fractions?|solve|quiz)\b", code)


def test_slow_attacks_run_in_the_background(world, monkeypatch):
    """The page must stay usable, above all the stop button, while attacks wait for the AI."""
    go = threading.Event()

    def slow(script, *flags):
        go.wait(8)
        if flags:
            raise RuntimeError("NO RESULT: this attack needs real AI")
        return {"result": "BLOCKED"}
    monkeypatch.setattr(attack_runs, "run_script", slow)
    for name in ("bad_work", "bad_work_trick"):
        assert world.http.post(f"/api/attacks/{name}", headers=world.admin, json={}).status_code == 200
    assert world.http.post("/api/attacks/bad_work", headers=world.admin, json={}).status_code == 409
    assert world.http.post("/api/attacks/unknown", headers=world.admin, json={}).status_code == 404
    assert world.http.post("/api/attacks/bad_work", json={}).status_code == 403
    seen = lambda: world.http.get("/api/attacks", headers=world.admin).json()  # noqa: E731
    assert seen()["running"] == ["bad_work", "bad_work_trick"]
    go.set()
    world.settled(lambda: not seen()["running"])
    assert seen()["reports"] == {"bad_work": {"result": "BLOCKED"}} and "needs real AI" in seen()["failures"]["bad_work_trick"]


def test_without_ai_the_pages_say_so_and_no_task_starts(world):
    boss = world.member("Boss")
    boss.act("inbox")
    world.ai.reason = "No AI is connected"
    assert world.http.get("/api/state").json()["ai"] == "No AI is connected"
    refused = world.http.post("/api/tasks", headers=world.admin, json={"goal": "Anything", "leader_id": boss.id})
    assert refused.status_code == 503 and "No AI is connected" in refused.json()["error"]


def test_every_page_has_both_themes():
    """The theme is set before the styles load, so that no page flashes in the wrong one."""
    pages = list((ROOT / "web").glob("*.html"))
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert 0 < text.find("/static/theme.js") < text.find("/static/style.css") and text.count('id="theme"') == 1, page.name
    assert len(pages) > 10


def test_a_public_network_limits_what_strangers_can_use_up(tmp_path):
    made = World(tmp_path, joins_a_day=1)
    made.member("First")
    assert "tomorrow" in Member(made, "Second").join().json()["error"]
    made.db.run("UPDATE agents SET joined = joined - 86401")
    made.member("Second")
    made.network.close()
