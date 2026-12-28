"""Reaching agents that people run themselves: where we connect, what errors mean, and connect.py as a real program."""
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import uvicorn
from conftest import ROOT
from fastapi import FastAPI, Request

from chat import links
from chat.links import Box, HomeLink, NotReached, WebLink


@pytest.mark.parametrize("address", ["https://127.0.0.1", "https://localhost:8000", "https://10.0.0.5", "https://192.168.1.1/x", "https://169.254.169.254/latest", "https://[::1]", "https://[::ffff:127.0.0.1]",
                                     "https://0.0.0.0", "https://100.64.0.1"])
def test_a_web_address_never_leads_into_a_private_network(address):
    with pytest.raises(NotReached, match="public web address"):
        WebLink(address)._target()


@pytest.mark.parametrize("address", ["http://example.com", "ftp://example.com", "https://me:secret@example.com", "", "https://", "javascript:alert(1)"])
def test_only_https_addresses(address):
    with pytest.raises(NotReached, match="https"):
        WebLink(address)._target()


def test_a_name_must_be_public_everywhere_and_the_checked_number_is_used(monkeypatch):
    found = ["93.184.215.14"]
    monkeypatch.setattr(links.socket, "getaddrinfo", lambda *_, **__: [(0, 0, 0, "", (number, 443)) for number in found])
    address, headers, extensions = WebLink("https://agent.example/ask", "secret")._target()
    assert address == "https://93.184.215.14/ask" and headers["Host"] == "agent.example" and extensions == {"sni_hostname": "agent.example"}
    assert headers["Authorization"] == "Bearer secret" and headers["X-API-Key"] == "secret" and WebLink("https://agent.example", "secret", "X-Key")._target()[1]["X-Key"] == "secret"
    assert "Authorization" not in WebLink("https://agent.example", "secret", "X-Key")._target()[1]
    found.append("127.0.0.1")
    with pytest.raises(NotReached, match="public web address"):
        WebLink("https://agent.example")._target()


class Agent(BaseHTTPRequestHandler):
    """Somebody's agent, a plain web server."""
    got, status, reply = [], 200, b'{"answer": "Hello"}'

    def do_POST(self):
        self.got.append((json.loads(self.rfile.read(int(self.headers["Content-Length"]))), self.headers.get("Authorization")))
        self.send_response(self.status)
        self.send_header("Content-Length", str(len(self.reply)))
        self.end_headers()
        self.wfile.write(self.reply)

    def log_message(self, *_):
        pass


@pytest.fixture
def agent():
    Agent.got, Agent.status, Agent.reply = [], 200, b'{"answer": "Hello"}'
    server = ThreadingHTTPServer(("127.0.0.1", 0), Agent)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_a_web_agent_is_asked_and_its_errors_are_explained(agent, monkeypatch):
    link = WebLink("https://agent.example")
    monkeypatch.setattr(link, "_target", lambda: (agent, {}, {}))
    assert link.hello() == "Hello" and Agent.got[0][0]["chatInput"] == Agent.got[0][0]["request"] == links.HELLO and link.alive()
    for status, words in {401: "access key", 404: "no agent", 302: "moved", 500: "error of its own", 422: "every format"}.items():
        Agent.status = status
        with pytest.raises(NotReached, match=words):
            link.hello()
    Agent.status, Agent.reply = 200, b"x" * (links.MAX_REPLY + 1)
    with pytest.raises(NotReached, match="too long"):
        link.hello()
    monkeypatch.setattr(link, "_target", lambda: ("http://127.0.0.1:9", {}, {}))
    link.next_look = 0
    assert not link.alive()
    with pytest.raises(NotReached, match="could not be reached|too long"):
        link.hello()


def test_a_home_link_gives_out_work_once_and_ignores_strange_answers():
    box = Box()
    link, said = HomeLink(box), []
    with pytest.raises(NotReached, match="not running"):
        link.hello()
    assert box.take() is None
    thread = threading.Thread(target=lambda: said.append(link.hello()))
    thread.start()
    while not (work := box.take()):
        time.sleep(0.01)
    assert box.take() is None and work["body"]["request"] == links.HELLO
    box.bring("another", "Wrong", "")
    box.bring(work["id"], "Right", "")
    thread.join(5)
    assert said == ["Right"] and not box.open


def network_for(box):
    """The two doors that connect.py uses, on a real port."""
    app = FastAPI()

    @app.post("/api/connect/next")
    async def following(request: Request):
        assert (await request.json())["code"] == "the-code"
        return {"work": box.take()}

    @app.post("/api/connect/answer")
    async def answer(request: Request):
        given = await request.json()
        box.bring(given["id"], given.get("text", ""), given.get("problem", ""), given.get("status", 200))
        return {}
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.01)
    return server, f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"


def test_connect_py_as_a_real_program(agent):
    box = Box("the-code")
    server, network = network_for(box)
    program = subprocess.Popen([sys.executable, str(ROOT / "connect.py"), agent, "--code", "the-code", "--network", network, "--key", "mine"], stdout=subprocess.PIPE, text=True)
    try:
        link, end = HomeLink(box), time.time() + 15
        while not link.alive():
            assert time.time() < end
            time.sleep(0.05)
        assert link.hello() == "Hello" and Agent.got[0][1] == "Bearer mine"
        Agent.status = 500
        with pytest.raises(NotReached, match="error of its own"):
            link.hello()
    finally:
        program.terminate()
        said = program.communicate(timeout=10)[0]
        server.should_exit = True
    assert "Connected" in said and "mine" not in said
