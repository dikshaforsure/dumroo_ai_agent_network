"""Pages and the web server: hostile text, headers, odd addresses, offline replay and its label."""
import json
import re
import shutil
import socket
import subprocess

import pytest
from fastapi.testclient import TestClient

from c_helpers import ROOT, Program, until
from network.app import create_app
from network.config import Settings

WEB = ROOT / "web"
NODE = shutil.which("node")
HOSTILE = ["<img src=x onerror=alert(1)></script><script>alert(1)</script>\"' onmouseover='alert(1) {{7*7}} ${1}", "javascript:alert(1) 日本語 😀 \u202eabc\u0301\u0301"]
ALLOWED_TAGS = {"option", "a", "p", "div", "span", "button", "li", "strong", "section", "h1", "h2", "dl", "dt", "dd", "ol"}
ALLOWED_ATTRIBUTES = {"class", "href", "value", "data-key", "aria-label", "aria-live"}


def show(page: str, query: str, replies: dict) -> dict:
    done = subprocess.run([NODE, str(ROOT / "tests/independent/c/page_check.js"), str(WEB / "app.js"), page, query], input=json.dumps(replies),
                          capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert not result["error"] and result["htmlWrites"] == 0
    assert set(result["tags"]) <= ALLOWED_TAGS and {name for _, name, _ in result["attributes"]} <= ALLOWED_ATTRIBUTES
    assert all(re.fullmatch(r"/(agent|task)\?id=[\w-]*", value) for _, name, value in result["attributes"] if name == "href")
    return result


@pytest.mark.skipif(not NODE, reason="Node is not installed")
@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_stays_text_on_every_page(shared, tmp_path, text):
    profile = tmp_path / "hostile.json"
    name = f"Guest {HOSTILE.index(text)}x"
    profile.write_text(json.dumps({"name": name, "owner": "Guest Owner", "about": text, "skills": ["solve_maths"], "allowed": ["hire_agents"]}), encoding="utf-8")
    with Program("join.py", profile, "--server", shared.url, "--data", shared.data / "guests"):
        until(lambda: (a := shared.agent(name)) and a["points"] == 20, "the guest")
        agent = shared.agent(name)
        task_id = shared.start_task(name, text)
        task = shared.finish(task_id)
    assert task["goal"] == text and task["status"] == "failed"
    assert text in show("index", "", {"*": [200, shared.state()]})["text"]
    page = show("agent", f"?id={agent['id']}", {"*": [200, shared.page(name)]})
    assert text in page["text"] and page["mode"] == "Replay: saved AI answers"
    task |= {"outcome": text, "questions": [{"text": text, "answer": text, "formula": text, "steps": [{"note": text, "equation": text}]}],
             "messages": [{"sender": name, "receiver": "Solver", "type": "REVIEW", "summary": text, "time": 1}],
             "events": [{"text": text, "reason": text, "time": 1}]}
    assert show("task", f"?id={task_id}", {"*": [200, task]})["text"].count(text) >= 9
    report = {"result": text, "explanation": text, "steps": [{"tried": text, "response": text}], "reputation": [{"agent": text, "before": 1, "after": 0}]}
    assert text in show("attacks", "", {"*": [200, {"mode": "replay", "reports": {"bad_work": report}}]})["text"]


@pytest.mark.skipif(not NODE, reason="Node is not installed")
def test_hostile_id_in_the_address_is_encoded(shared):
    result = show("agent", "?id=../state?<img src=x>", {"*": [404, {"error": "No such agent"}]})
    assert result["requests"] == ["/api/agents/..%2Fstate%3F%3Cimg%20src%3Dx%3E"] and result["notice"] == "No such agent"


def test_pages_have_no_inline_code_and_strict_headers(shared):
    for path in ("/", "/agent", "/task", "/attacks", "/static/app.js", "/static/style.css", "/api/state", "/agent?id=nope", "/api/agents/nope", "/none"):
        reply = shared.http.get(path)
        policy = reply.headers["content-security-policy"]
        assert "default-src 'self'" in policy and "unsafe" not in policy and "frame-ancestors 'none'" in policy
        assert reply.headers["x-content-type-options"] == "nosniff"
    for page in WEB.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        assert not re.search(r"\son\w+=|style=|javascript:|<script(?![^>]*src=)", html), page.name
        assert not re.search(r"(src|href)=\"(https?:)?//", html), "works offline"


def test_unknown_ids(shared):
    for path in ("/api/agents/nope", "/api/tasks/nope", "/api/agents/" + "x" * 5000, "/api/tasks/%F0%9F%98%80%00", "/api/agents/%ff"):
        reply = shared.http.get(path)
        assert reply.status_code == 404 and "No such" in reply.json()["error"], path


@pytest.mark.parametrize("path", ["/static/../run.py", "/static/%2e%2e/run.py", "/static/..%2frun.py", "/static/..%5crun.py", "/static/..%5cdata%5creplay.db",
                                  "/static/C:%5cWindows%5cwin.ini", "/static//C:/Windows/win.ini", "/static/%2f%2f127.0.0.1%2fc$", "/static/app.js%00",
                                  "/static/index.html::$DATA", "/static/con", "/static/nul", "/static/"])
def test_static_serves_only_the_web_folder(shared, path):
    with socket.create_connection(("127.0.0.1", shared.port), 5) as raw:
        raw.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
        data = b""
        while part := raw.recv(65536):
            data += part
    assert b" 404 " in data.split(b"\r\n")[0]


@pytest.mark.parametrize("path", ["/api/tasks", "/api/act", "/api/register"])
@pytest.mark.parametrize("body", [b'{"goal": NaN}', b'{"goal": "\\ud800"}', b"[" * 40000, b"{", b"[]", b"\xff"], ids=["NaN", "half a character", "deep", "broken", "list", "bytes"])
def test_malformed_requests_are_refused_not_crashed(shared, path, body):
    reply = shared.http.post(path, content=body, headers={"Content-Type": "application/json", "X-Admin-Token": shared.token})
    assert 400 <= reply.status_code < 500


@pytest.mark.parametrize("goal, status", [("x" * 300, 200), ("x" * 301, 422), ("   ", 422), ("\ud800", 422)])
def test_goal_length(shared, goal, status):
    leader = shared.agent("Explainer")["id"]
    until(lambda: not any(t["status"] == "running" for t in shared.state()["tasks"]), "earlier tasks to end")
    assert shared.http.post("/api/tasks", content=json.dumps({"goal": goal, "leader_id": leader}), headers={"X-Admin-Token": shared.token, "Content-Type": "application/json"}).status_code == status


def test_attack_reports_in_live_mode_are_still_labelled_as_replay(tmp_path):
    """Attacks always use saved answers, so a live network must not show their reports as live AI."""
    app = create_app(Settings(str(tmp_path / "live.db"), "token", "live"))
    with TestClient(app) as http:
        report = http.post("/api/attacks/impersonation", headers={"X-Admin-Token": "token"}, json={}).json()
        shown = json.dumps(report) + (WEB / "attacks.html").read_text(encoding="utf-8")
        assert http.get("/api/attacks").json()["mode"] == "replay" or re.search("replay|saved (AI )?(answers|responses)", shown, re.I)
    app.state.network.db.close()


def test_replay_label_and_offline(shared):
    assert shared.state()["mode"] == "replay" and "REPLAY" in shared.output
    assert shared.page("Solver")["mode"] == "replay" and shared.http.get("/api/attacks").json()["mode"] == "replay"
