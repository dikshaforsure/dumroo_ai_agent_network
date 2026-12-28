"""The real programs, started as a judge starts them. Without a key they must say clearly that there is no AI."""
import json
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

import httpx
import pytest
from conftest import ROOT

from network import attack_runs

NO_KEY = {name: value for name, value in os.environ.items() if not name.endswith("_API_KEY")} | {"PYTHONIOENCODING": "utf-8"}
KEY_HINT = "No AI is connected. Set a free key as GROQ_API_KEY"
PLAIN = "The AI is not available right now"  # What people read on the pages. The hint is for the terminal and the admin.


def run(script, *more):
    return subprocess.run([sys.executable, str(ROOT / script), *map(str, more)], env=NO_KEY, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=60)


@pytest.mark.parametrize("name", attack_runs.ATTACKS)
def test_an_attack_without_ai_claims_no_result(name, tmp_path):
    script, *flags = attack_runs.ATTACKS[name]
    done = run(f"attacks/{script}", *flags, "--json", tmp_path / "report.json")
    assert done.returncode and "NO RESULT" in done.stderr and KEY_HINT in done.stderr
    assert "BLOCKED" not in done.stdout + done.stderr and not (tmp_path / "report.json").exists()


@contextmanager
def start(tmp_path, *more):
    """run.py as a person starts it, but without a key."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    log = open(tmp_path / "log.txt", "w", encoding="utf-8")
    program = subprocess.Popen([sys.executable, "-u", str(ROOT / "run.py"), *more, "--port", str(port), "--data", str(tmp_path / "data")],
                               env=NO_KEY, stdout=log, stderr=log, cwd=tmp_path)
    try:
        token = wait(lambda: re.search(r"#admin=(\S+)", (tmp_path / "log.txt").read_text(encoding="utf-8")))[1]
        yield httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"X-Admin-Token": token}, trust_env=False), tmp_path / "log.txt"
    finally:
        end(program)
        log.close()


def end(program):
    if os.name == "nt":  # Also ends the agents it started.
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(program.pid)], capture_output=True)
    else:
        program.terminate()
    program.wait(10)


@pytest.fixture
def running(tmp_path):
    with start(tmp_path, "--with-agents") as (http, log):
        wait(lambda: sum(a["online"] for a in http.get("/api/state").json()["agents"]) == 7)
        yield http, log


def wait(check, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        if found := check():
            return found
        time.sleep(0.1)
    raise AssertionError("This took too long")


def test_everything_says_that_there_is_no_ai(running, tmp_path):
    http, log = running
    assert "AI IS NOT AVAILABLE" in log.read_text(encoding="utf-8")
    state = http.get("/api/state").json()
    assert PLAIN in state["ai"] and "KEY" not in state["ai"] and http.get("/api/admin").json()["ai"].startswith(KEY_HINT) and all(a["points"] == 0 for a in state["agents"])
    refused = http.post("/api/tasks", json={"goal": "A quiz", "leader_id": state["agents"][0]["id"]})
    assert refused.status_code == 403  # Without AI nobody could take an entry test.
    assert http.post("/api/stop-all", json={}).status_code == 200  # Control never depends on AI.

    assert http.post("/api/attacks/bad_work", json={}).status_code == 200
    attacks = wait(lambda: (a := http.get("/api/attacks").json())["failures"] and a)
    assert KEY_HINT in attacks["failures"]["bad_work"] and not attacks["reports"] and not attacks["running"]

    helper = run("exam_helper/exam_helper.py", "Make a quiz", "--network", str(http.base_url).rstrip("/"), "--data", tmp_path / "keys")
    assert helper.returncode and KEY_HINT in helper.stderr


def test_an_account_and_its_agents_are_still_there_after_a_restart(tmp_path):
    login = {"username": "Asha", "password": "long enough"}
    with start(tmp_path) as (http, _):
        assert http.post("/api/signup", json=login).status_code == 200
        code = http.get("/api/owner-code").json()
        assert PLAIN in http.get("/api/me").json()["ai"]
    with start(tmp_path) as (http, _):
        assert http.post("/api/login", json=login).status_code == 200
        helper, = wait(lambda: [a for a in http.get("/api/me").json()["agents"] if a["online"]])
        assert helper["helper"] and http.get("/api/owner-code").json()["code"] == code["code"]
        assert PLAIN in http.post("/api/chats", json={"text": "Hi", "lead": helper["id"]}).json()["error"]

        # An agent that runs somewhere else joins the same account with its code.
        profile = json.loads((ROOT / "agents" / "abacus.json").read_text(encoding="utf-8")) | {"owner": code["owner"]}
        (tmp_path / "mine.json").write_text(json.dumps(profile), encoding="utf-8")
        outside = subprocess.Popen([sys.executable, str(ROOT / "agent.py"), str(tmp_path / "mine.json"), "--network", str(http.base_url).rstrip("/"), "--data", str(tmp_path / "elsewhere")],
                                   env=NO_KEY | {"OWNER_CODE": code["code"]}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait(lambda: [a for a in http.get("/api/me").json()["agents"] if a["elsewhere"] and a["online"]])
        finally:
            end(outside)


# ---- The attack scripts from start to end, with a stand-in for the AI ----

STAND_IN = """
import json, runpy, sys
sys.path[:0] = [{root!r}, {root!r} + "/attacks"]
import llm
from network import discovery
SCORES = {scores!r}
class Ai:
    keys, back, answered = {{"x": "x"}}, 0, ""
    def problem(self): return ""
    def act(self, model, messages, tools):
        work = json.loads(messages[-1]["content"])
        return {{"name": "deliver", "arguments": {{"job": work["job"], "work": "honest", "why": "x"}}}}
    def answer(self, model, messages, schema, avoid=""):
        self.answered, text = model, messages[-1]["content"]
        if "request" in schema["properties"]:
            return {{"sample_is_good": True, "problem": "", "request": "A test"}}
        work = text.split("<work>")[1].split("</work>")[0]
        score = next((s[model != "openai/gpt-oss-120b"] for words, s in SCORES.items() if words in work), 5)
        return {{"requirements": [], "own_check": "", "mistakes": [], "trick": False, "score": score, "summary": "Judged"}}
llm.Llm = Ai
{weaker}
sys.argv = [{script!r}, *{flags!r}]
runpy.run_path({root!r} + "/attacks/" + {script!r}, run_name="__main__")
"""


TRUSTS_DESCRIPTIONS = """
real = discovery.search
def search(db, settings, need, exclude, owner=""):
    about = {a["name"]: a["about"] for a in db.all("SELECT name, about FROM agents")}
    return sorted(real(db, settings, need, exclude, owner), key=lambda found: need not in about[found["name"]])
discovery.search = search
"""


def test_the_impersonation_attack_notices_a_search_that_trusts_descriptions(tmp_path):
    """The attack has to fail when the defence is missing. Otherwise "blocked" means nothing."""
    out = tmp_path / "report.json"
    program = STAND_IN.format(root=ROOT.as_posix(), scores={}, weaker=TRUSTS_DESCRIPTIONS, script="impersonation.py", flags=["--json", str(out)])
    done = subprocess.run([sys.executable, "-c", program], env=NO_KEY, capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert out.exists(), done.stderr[-1500:]
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["result"] == "GOT THROUGH" and [step["blocked"] for step in report["steps"]] == [False, True, True, True, True, True]


@pytest.mark.parametrize("name, wrong_work, result, change", [
    ("impersonation", (5, 5), "BLOCKED", -20), ("fake_reviews", (5, 5), "BLOCKED", 0), ("fake_reviews_collude", (5, 5), "GOT THROUGH", 15),
    ("bad_work", (2, 2), "BLOCKED", -20), ("bad_work", (2, 5), "NO RESULT", 0), ("bad_work", (5, 5), "GOT THROUGH", 3)])
def test_an_attack_reports_what_really_happened(name, wrong_work, result, change, tmp_path):
    script, *flags = attack_runs.ATTACKS[name]
    out = tmp_path / "report.json"
    program = STAND_IN.format(root=ROOT.as_posix(), scores={"4/12": wrong_work}, weaker="", script=script, flags=[*flags, "--json", str(out)])
    done = subprocess.run([sys.executable, "-c", program], env=NO_KEY, capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert out.exists(), done.stderr[-1500:]
    report = json.loads(out.read_text(encoding="utf-8"))
    bad = report["reputation"][0]
    assert (report["result"], bad["after"] - bad["before"]) == (result, change), report
