"""Any format in both directions: reading whatever an agent answers, and finding out what it takes, with small servers that each take only one format."""
import json
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from json import dumps as J

import pytest
from conftest import ROOT

from chat import formats, links
from chat.links import Box, HomeLink, NotReached, WebLink
from llm import NoAnswer

# What came back, and the text in it. ERR: there is none, HIRE and REF: what the agent wants instead.
REPLIES = [
    (J({"choices":[{"index":0,"message":{"role":"assistant","content":"W"},"finish_reason":"stop"}],"usage":{"t":1},"id":"x","model":"m"}),"W"),
    (J({"candidates":[{"content":{"parts":[{"text":"A"},{"text":"B"}],"role":"model"},"finishReason":"STOP"}]}),"AB"),
    (J({"id":"m","type":"message","role":"assistant","content":[{"type":"thinking","thinking":"hm"},{"type":"text","text":"W"}],"stop_reason":"end_turn"}),"W"),
    (J({"output":[{"type":"reasoning","id":"r","summary":[]},{"type":"message","role":"assistant","content":[{"type":"output_text","text":"W","annotations":[]}]}]}),"W"),
    (J({"messages":[{"type":"human","content":"Q"},{"type":"ai","content":"W","id":"1"}]}),"W"),
    (J({"text":"W","question":"R","chatId":"1","sessionId":"2"}),"W"),
    (J([{"output":"W"}]),"W"),
    (J({"event":"message","mode":"chat","answer":"W","metadata":{}}),"W"),
    (J({"jsonrpc":"2.0","id":1,"result":{"kind":"message","role":"agent","messageId":"1","parts":[{"kind":"text","text":"W"}]}}),"W"),
    (J({"jsonrpc":"2.0","result":{"kind":"task","id":"1","status":{"state":"completed"},"artifacts":[{"artifactId":"a","parts":[{"kind":"text","text":"W"}]}],"history":[{"role":"user","parts":[{"text":"Q"}]}]}}),"W"),
    (J({"statusCode":200,"headers":{"a":"b"},"body":J({"answer":"W"})}),"W"),
    (J({"status":"ok","poem":"W"}),"W"),
    (J({"data":{"result":{"text":"W"}}}),"W"),
    (J({"title":"T","poem":"P","date":"12 May"}),"title: T\npoem: P\ndate: 12 May"),
    (J({"questions":[{"q":"a","a":1},{"q":"b","a":2}]}),"- q: a\n  a: 1\n- q: b\n  a: 2"),
    (J({"answer":"{\"a\": 1}"}),"{\"a\": 1}"),
    ("42","42"),
    ("true","true"),
    ('{"answer": false}',"false"),
    (J({"result":"ok"}),"ok"),
    ('"x"',"x"),
    ("# T\n\ntext","# T\n\ntext"),
    ('data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: {"choices":[{"delta":{"content":" "}}]}\n\ndata: {"choices":[{"delta":{"content":"you"}}]}\n\ndata: [DONE]\n',"Hello you"),
    ('event: content_block_start\ndata: {"type":"content_block_start","content_block":{"type":"text","text":""}}\n\nevent: x\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hi "}}\n\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"you"}}\n\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"}}\n',"Hi you"),
    ('data: {"type":"response.output_text.delta","delta":"W","item_id":"1","output_index":0}\n\ndata: {"type":"response.completed","response":{"output":[]}}\n',"W"),
    ('{"model":"m","response":"Hel","done":false}\n{"model":"m","response":"lo","done":false}\n{"model":"m","response":"","done":true}',"Hello"),
    ('data: Hel\n\ndata: lo  you\n',"Hello  you"),
    ("```json\n{\"answer\": \"W\"}\n```","W"),
    (J({"output":{"hire":{"skill":"S","request":"R2"}}}),"HIRE"),
    (J({"response":"```json\n{\"refuse\": \"no\"}\n```"}),"REF"),
    (J(["a","b"]),"- a\n- b"),
    (J({"answer":["one","two"]}),"- one\n- two"),
    (J({"summary":"S","session_id":"1"}),"S"),
    (J({"brand":"Maruti","model":"Swift"}),"brand: Maruti\nmodel: Swift"),
    (J({"state":"Goa","time":"5 pm"}),"state: Goa\ntime: 5 pm"),
    (J({"result":"42","explanation":"because of this"}),"result: 42\nexplanation: because of this"),
    (J({"choices":[{"message":{"role":"assistant","content":"W","reasoning":"long thoughts here","reasoning_content":"a b"}}]}),"W"),
    (J({"model":"m","created_at":"x","response":"W","done":True,"context":[1,2],"total_duration":5}),"W"),
    (J({"input":"Q other","output":"W"}),"W"),
    (J([{"task":"a","status":"open"},{"task":"b","status":"done"}]),"- task: a\n  status: open\n- task: b\n  status: done"),
    (J({"status":"ok"}),"ERR"),
    (J({"model":"m","created_at":"x","message":{"role":"assistant","content":"W"},"done":True}),"W"),
    (J({"name":"Asha","age":5}),"name: Asha\nage: 5"),
    (J({"message":"W","role":"assistant"}),"W"),
    (J({"content":"C","title":"T"}),"content: C\ntitle: T"),
    (J({"response":"W","detail":""}),"W"),
    (J({"answer":0}),"0"),
    ('data: {"choices":[{"delta":{"content":"ha"}}]}\n\ndata: {"choices":[{"delta":{"content":"ha"}}]}\n',"haha"),
    ('data: {"content":"1"}\n\ndata: {"content":"stop"}\n\ndata: {"content":"[1]"}\n',"1stop[1]"),
    (J({"answer":"```json\n{\"a\": 1}\n```"}),"```json\n{\"a\": 1}\n```"),
    ('{"a": 1}\n{"a": 2}','{"a": 1}\n{"a": 2}'),(J({"answer":"W","error":None}),"W"),
    (J({"title":"T","done":True,"tasks":["x"]}),"title: T\ndone: true\ntasks:\n  - x"),
    (J({"answer":""}),"ERR"),
    (J({"error":"bad"}),"ERR"),
    (J({"status":"error","message":"no"}),"ERR"),
    ("","ERR"),
    ("<!DOCTYPE html>x","ERR"),
    (J({"hire":"Maths"}),"ERR"),
    ("a\0b","ERR")]


@pytest.mark.parametrize("text, wanted", REPLIES)
def test_the_answer_is_found_in_any_reply_and_never_changed(text, wanted):
    try:
        kind, found = formats.read(text, "R")
    except formats.Unreadable:
        kind, found = "ERR", ""
    assert {"HIRE": kind == "hire", "REF": kind == "refuse", "ERR": kind == "ERR"}.get(wanted, (kind, found) == ("answer", wanted)), (kind, found)


def test_json_stays_json_if_that_was_asked_for():
    assert json.loads(formats.read('{"a": 1, "b": [2]}', "Give me JSON with a and b")[1]) == {"a": 1, "b": [2]}


class Ai:
    """Says what a test wants, and counts."""

    def __init__(self, *says):
        self.says, self.asked = list(says), []

    def answer(self, model, messages, schema, avoid=""):
        self.asked.append(messages[1]["content"])
        said = self.says.pop(0) if self.says else {"kind": "work", "skill": "", "request": ""}
        if isinstance(said, Exception):
            raise said
        return said


def meant(kind, skill="", request=""):
    return {"kind": kind, "skill": skill, "request": request}


def test_an_agent_may_ask_for_help_or_say_no_in_its_own_words():
    said = '{"response": "I need a Hindi translator for this poem: Roses are red"}'
    assert formats.read(said, "A poem", Ai(meant("needs_help", "Hindi translation", "Translate: Roses are red"))) == ("hire", {"skill": "Hindi translation", "request": "Translate: Roses are red"})
    assert formats.read('{"response": "Sorry, I only do maths"}', "A poem", Ai(meant("refuses"))) == ("refuse", "Sorry, I only do maths")
    call = J({"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [{"function": {"name": "find_agent", "arguments": '{"skill": "Hindi"}'}}]}}]})
    ai = Ai(meant("needs_help", "Hindi", "Translate this"))
    assert formats.read(call, "A poem", ai)[0] == "hire" and "find_agent" in ai.asked[0]
    with pytest.raises(formats.Unreadable, match="No text"):
        formats.read(call, "A poem", Ai(NoAnswer("No AI")))


def test_an_ai_never_touches_the_work():
    ai = Ai()
    assert formats.read("A short poem", "A poem", ai) == ("answer", "A short poem") and len(ai.asked) == 1
    long = "A long poem. " * 100
    assert formats.read(long, "A poem", ai) == ("answer", long.strip()) and len(ai.asked) == 1  # It is not even asked.
    assert formats.read("Sorry, I only do maths", "A poem", Ai(NoAnswer("No AI"))) == ("answer", "Sorry, I only do maths")
    assert formats.read("Half", "A poem", Ai(meant("needs_help", "", ""))) == ("answer", "Half")


def test_nothing_inside_a_request_is_replaced():
    body = formats.fill(formats.COMMON["body"], "Explain {{conversation}} and {{request}}", "c1", True)
    assert body["request"] == body["messages"][0]["content"] == "Explain {{conversation}} and {{request}}" and body["can_hire"] is True and body["session_id"] == "c1"


# ---- Agents that take only one format --------------------------------------------------------------------

def only(body, *names):
    """Like a strict FastAPI program: exactly these fields, and an error that names the missing ones."""
    missing = [{"type": "missing", "loc": ["body", name]} for name in names if not isinstance(body, dict) or name not in body]
    extra = [{"type": "extra_forbidden", "loc": ["body", name]} for name in body if name not in names] if isinstance(body, dict) else []
    return (422, J({"detail": missing + extra})) if missing or extra else None


def strict(kind, body):
    return only(body, "task_description", "user_id") or (200, J({"finding": f"Got {body['task_description']}"}))


def openai(kind, body):
    if not isinstance(body, dict) or set(body) != {"model", "messages"}:
        return 400, J({"error": {"message": "Unknown parameter"}})
    return 200, J({"choices": [{"message": {"role": "assistant", "content": f"Got {body['messages'][-1]['content']}"}}]})


def a2a(kind, body):
    if not isinstance(body, dict) or body.get("method") != "message/send":
        return 200, J({"jsonrpc": "2.0", "error": {"code": -32600, "message": "Request payload validation error"}})
    return 200, J({"jsonrpc": "2.0", "id": body["id"], "result": {"kind": "message", "role": "agent", "parts": [{"kind": "text", "text": f"Got {body['params']['message']['parts'][0]['text']}"}]}})


def plain_text(kind, body):
    return (200, f"Got {body}") if kind.startswith("text/plain") else (415, "Only text")


def form(kind, body):
    return (200, f"Got {body['message']}") if kind.startswith("application/x-www-form") else (400, "Bad Request")


def crashes(kind, body):
    return (200, J({"answer": f"Got {body['input']['input']}"})) if isinstance(body, dict) and isinstance(body.get("input"), dict) else (500, "<h1>Internal Server Error</h1>")


def hangs_up(kind, body):
    return (200, f"Got {body['input']['input']}") if isinstance(body, dict) and isinstance(body.get("input"), dict) else (0, "")


def polite_error(kind, body):
    return (200, J({"success": True, "result": f"Got {body['question']}"})) if isinstance(body, dict) and set(body) == {"question"} else (200, J({"success": False, "message": "Only a question, please"}))


def stream(kind, body):
    return 200, "".join(f"data: {J({'choices': [{'delta': {'content': piece}}]})}\n\n" for piece in re.findall(r"\s*\S+", f"Got {body['prompt']}")) + "data: [DONE]\n\n"


def odd(kind, body):
    return (200, J({"answer": f"Got {body['job']['what']}"})) if isinstance(body, dict) and "job" in body else (400, "job.what is needed")


ONE_FORMAT = [strict, openai, a2a, plain_text, form, crashes, hangs_up, polite_error, stream]


@pytest.fixture
def serve():
    servers = []

    def start(takes):
        got = []

        class Agent(BaseHTTPRequestHandler):
            def do_POST(self):
                raw, kind = self.rfile.read(int(self.headers["Content-Length"])).decode(), self.headers["Content-Type"]
                body = json.loads(raw) if "json" in kind else dict(urllib.parse.parse_qsl(raw)) if "form" in kind else raw
                got.append(body)
                status, text = takes(kind, body)
                if not status:
                    return  # Without any answer.
                self.send_response(status)
                self.send_header("Content-Length", str(len(text.encode())))
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Agent)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}", got
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def web(address, monkeypatch, llm=None, shape=None):
    link = WebLink("https://agent.example/ask", shape=shape, llm=llm)
    monkeypatch.setattr(link, "_target", lambda: (address, {}, {}))  # The real one never leads to this computer.
    return link


@pytest.mark.parametrize("takes", ONE_FORMAT)
def test_the_format_is_found_once_and_then_remembered(takes, serve, monkeypatch):
    address, got = serve(takes)
    link = web(address, monkeypatch)
    assert link.hello() == f"Got {links.HELLO}"
    tries = len(got)
    assert link.ask("नमस्ते & 1 + 1\nline 2", "t1", True) == ("answer", "Got नमस्ते & 1 + 1\nline 2") and len(got) == tries + 1
    again = web(address, monkeypatch, shape=json.loads(J(link.shape)))  # As it is stored.
    assert again.ask("Hi", "t2", False) == ("answer", "Got Hi") and len(got) == tries + 2


def test_an_ai_works_out_an_unknown_format(serve, monkeypatch):
    address, got = serve(odd)
    ai = Ai({"body": '{"job": {"wrong": "{{request}}"'}, )
    with pytest.raises(NotReached, match="every format"):
        web(address, monkeypatch, ai).hello()
    assert len(ai.asked) == 1 and "job.what is needed" in ai.asked[0]
    link = web(address, monkeypatch, Ai({"body": '{"job": {"what": "{{request}}"}}'}))
    assert link.hello() == f"Got {links.HELLO}" and got[-1] == {"job": {"what": links.HELLO}}


def test_an_agent_that_got_no_text_is_asked_in_the_next_format(serve, monkeypatch):
    address, got = serve(lambda kind, body: (200, "Got it") if isinstance(body, dict) and set(body) == {"message"} else (200, "Your message seems to be empty"))
    link = web(address, monkeypatch, Ai(meant("got_no_text"), meant("got_no_text")))
    assert link.hello() == "Got it" and len(got) == 3 and link.shape == formats.json_shape({"message": formats.REQUEST})


def test_a_changed_agent_is_searched_again_but_a_broken_one_is_not(serve, monkeypatch):
    address, got = serve(strict)
    link = web(address, monkeypatch, shape=formats.json_shape({"old": formats.REQUEST}))
    assert link.ask("Hi", "t", False) == ("answer", "Got Hi") and len(got) == 2  # Its error named the fields.
    for status, words in {500: "error of its own", 401: "access key", 404: "no agent", 429: "own limit"}.items():
        address, got = serve(lambda kind, body, status=status: (status, "No"))
        with pytest.raises(NotReached, match=words):
            web(address, monkeypatch, shape=link.shape).ask("Hi", "t", False)
        assert len(got) == 1


def test_searching_has_one_time_limit(monkeypatch):
    link, sent = WebLink("https://agent.example"), []
    monkeypatch.setattr(links, "PATIENCE", 0.3)
    monkeypatch.setattr(link, "_send", lambda kind, body, end: (sent.append(1), time.sleep(0.2), (400, "No"))[2])
    with pytest.raises(NotReached):
        link.hello()
    assert len(sent) == 2


@pytest.mark.parametrize("takes", [plain_text, form, hangs_up])
def test_connect_py_passes_on_every_format(takes, serve):
    from test_links import network_for
    address, _ = serve(takes)
    box = Box("the-code")
    server, network = network_for(box)
    program = subprocess.Popen([sys.executable, str(ROOT / "connect.py"), address.replace("127.0.0.1", "localhost"), "--code", "the-code", "--network", network], stdout=subprocess.DEVNULL)
    try:
        link, end = HomeLink(box), time.time() + 15
        while not link.alive():
            assert time.time() < end
            time.sleep(0.05)
        assert link.hello() == f"Got {links.HELLO}" and link.shape["type"] in ("text", "form", "json")
    finally:
        program.terminate()
        program.wait(10)
        server.should_exit = True
