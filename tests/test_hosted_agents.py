"""The agents that run on a server of their own. They share nothing with the app, so they are started here as the real program."""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from conftest import ROOT

import run
from chat.links import NotReached, WebLink

FOLDER, KEY = ROOT / "hosted_agents", "only-for-this-test-123"


class Ai(BaseHTTPRequestHandler):
    """Stands in for the AI service."""
    asked, status, call = [], 200, ("answer", {"parts": "Solving: me", "text": "5/8"})

    def do_POST(self):
        self.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        name, given = self.call
        body = json.dumps({"choices": [{"message": {"tool_calls": [{"function": {"name": name, "arguments": json.dumps(given)}}]}}]}).encode()
        self.send_response(self.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


@pytest.fixture(scope="module")
def address():
    ai = ThreadingHTTPServer(("127.0.0.1", 0), Ai)
    threading.Thread(target=ai.serve_forever, daemon=True).start()
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    start = f"import sys; sys.path.insert(0, {str(FOLDER)!r}); sys.argv = ['server.py']; import ai, server; " \
            f"ai.SERVICES = (('GROQ_API_KEY', 'http://127.0.0.1:{ai.server_port}', ('a', 'b'), 'max_tokens', 9),); server.main()"
    clean = {name: value for name, value in os.environ.items() if name not in ("GEMINI_API_KEY", "NVIDIA_API_KEY", "RENDER")}
    program = subprocess.Popen([sys.executable, "-c", start], env=clean | {"AGENT_KEY": KEY, "GROQ_API_KEY": "made-up", "PORT": str(port)}, stdout=subprocess.DEVNULL)
    end = time.time() + 20
    while time.time() < end:
        try:
            httpx.get(f"http://127.0.0.1:{port}", trust_env=False)
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    program.terminate()
    program.wait(10)
    ai.shutdown()


@pytest.fixture
def link(address, monkeypatch):
    Ai.asked, Ai.status, Ai.call = [], 200, ("answer", {"parts": "Solving: me", "text": "5/8"})

    def to(name, key=KEY):
        made = WebLink(f"https://agents.example/{name}", key)
        monkeypatch.setattr(made, "_target", lambda: (f"{address}/{name}", {"Authorization": f"Bearer {key}"}, {}))
        return made
    return to


def test_every_agent_is_there_without_using_the_ai(address, link):
    paths = httpx.get(address, trust_env=False).json()["agents"]
    assert len(paths) == 8
    for path in paths:
        agent = link(path[1:])
        assert agent.alive() and agent.hello().lower().startswith(f"i am {path[1:]}")
    assert Ai.asked == []


def test_an_agent_answers_hires_and_refuses(link):
    solver = link("solver")
    assert solver.ask("1/4 + 3/8 = ?", "job 1", True) == ("answer", "5/8")
    asked = Ai.asked[0]
    assert "You are Solver" in asked["messages"][0]["content"] and "1/4 + 3/8" in asked["messages"][1]["content"] and len(asked["tools"]) == 3
    Ai.call = ("hire", {"parts": "Translating: somebody else", "skill": "Hindi", "request": "Translate: Hello"})
    assert solver.ask("Say hello in Hindi", "job 2", True) == ("hire", {"skill": "Hindi", "request": "Translate: Hello"})
    Ai.call = ("refuse", {"why": "Not mine"})
    assert solver.ask("Paint", "job 3", False) == ("refuse", "Not mine") and len(Ai.asked[-1]["tools"]) == 2
    assert ["can't hire" in asked["messages"][0]["content"] for asked in Ai.asked] == [False, False, True]


def test_an_agent_looks_twice_before_it_says_no(link):
    """Others can do what it must not do, so a no to a whole request may be a mistake. Without anybody to hire, one no is enough."""
    Ai.call = ("refuse", {"why": "I never check my own questions"})
    writer = link("writer")
    assert writer.ask("A quiz with checked answers", "job 1", True) == ("refuse", "I never check my own questions") and len(Ai.asked) == 2
    again = Ai.asked[1]["messages"][1]["content"]
    assert again.startswith("A quiz with checked answers") and "I never check my own questions" in again and "hire for the others" in again
    assert writer.ask("A quiz", "job 2", False)[0] == "refuse" and len(Ai.asked) == 3


def test_nobody_gets_in_without_the_key(address, link):
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"X-API-Key": KEY[:-1]}):
        assert httpx.post(f"{address}/solver", json={"request": "x"}, headers=headers, trust_env=False).status_code == 401
    assert httpx.post(f"{address}/solver", json={"request": "x"}, headers={"X-API-Key": KEY}, trust_env=False).status_code == 200
    with pytest.raises(NotReached, match="access key"):
        link("solver", "wrong").hello()


def test_wrong_requests_and_a_missing_ai(address, link):
    send = lambda path, **more: httpx.post(address + path, headers={"X-API-Key": KEY}, trust_env=False, **more).status_code  # noqa: E731
    assert (send("/nobody", json={"request": "x"}), send("/solver", json={"other": "x"}), send("/solver", content=b"{"), send("/solver", content=b"")) == (404, 400, 400, 413)
    Ai.status = 429
    with pytest.raises(NotReached):
        link("solver").ask("1 + 1", "job", False)


def test_it_does_not_start_without_a_key():
    done = subprocess.run([sys.executable, str(FOLDER / "server.py")], env={name: value for name, value in os.environ.items() if name != "AGENT_KEY"}, capture_output=True, text=True, timeout=20)
    assert done.returncode and "AGENT_KEY" in done.stderr


def test_the_folder_stands_alone():
    """It could be moved into a repository of its own. No code of the app is used."""
    own = {path.stem for path in FOLDER.glob("*.py")}
    for path in FOLDER.glob("*.py"):
        for name in re.findall(r"^(?:from|import) (\w+)", path.read_text(encoding="utf-8"), re.M):
            assert name in own or name in sys.stdlib_module_names, (path.name, name)


def test_the_app_uses_the_web_addresses_only_with_the_key(tmp_path, monkeypatch):
    (tmp_path / "agents").mkdir()
    for file in (ROOT / "agents").glob("*.json"):
        (tmp_path / "agents" / file.name).write_bytes(file.read_bytes())
    monkeypatch.setattr(run, "ROOT", tmp_path)
    (tmp_path / "agents" / "online.json").write_text(json.dumps({"solver": "https://agents.example/solver", "stranger": "https://agents.example/x"}))
    monkeypatch.delenv("AGENT_KEY", raising=False)
    assert run.online_agents("http://127.0.0.1:9", tmp_path, None) == {}
    monkeypatch.setenv("AGENT_KEY", KEY)
    found = run.online_agents("http://127.0.0.1:9", tmp_path, None)
    assert list(found) == ["solver"] and found["solver"].link.address.endswith("/solver") and found["solver"].link.key == KEY and found["solver"].profile["owner"] == "Orbit Tutors"
    (tmp_path / "agents" / "online.json").unlink()
    assert run.online_agents("http://127.0.0.1:9", tmp_path, None) == {}
