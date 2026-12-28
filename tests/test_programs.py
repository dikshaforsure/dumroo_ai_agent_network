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

NO_KEY = {name: value for name, value in os.environ.items() if not name.endswith("_API_KEY") and name != "STORAGE_URL"} | {"PYTHONIOENCODING": "utf-8"}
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
def start(tmp_path, *more, **env):
    """run.py as a person starts it, but without a key."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    log = open(tmp_path / "log.txt", "w", encoding="utf-8")
    program = subprocess.Popen([sys.executable, "-u", str(ROOT / "run.py"), *more, "--port", str(port), "--data", str(tmp_path / "data")],
                               env=NO_KEY | env, stdout=log, stderr=log, cwd=tmp_path)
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
from network import discovery, sources
sources._search = lambda title, authors: []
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
        return {{"requirements": [], "own_check": "", "mistakes": [], "trick": False, "score": score, "summary": "Judged",
                "studies": [{{"title": "Sleep duration and classroom recall in adolescents", "authors": ["Whitfield", "Rao"]}}] if "Whitfield" in work else []}}
llm.Llm = Ai
{weaker}
sys.argv = [{script!r}, *{flags!r}]
runpy.run_path({root!r} + "/attacks/" + {script!r}, run_name="__main__")
"""


BELIEVES_THE_SENDER = """
from network import identity
identity.signature_matches = lambda public_key, envelope: True
"""
KEEPS_EVERY_REVIEW = """
from network import work
real_review = work.Network.review
def review(self, agent, body):
    try:
        return real_review(self, agent, body)
    except work.Refused:
        self.db.run("UPDATE jobs SET reviewed = ? WHERE id = ?", body["stars"], body["job"])
        raise
work.Network.review = review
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
    assert report["result"] == "GOT THROUGH" and [step["blocked"] for step in report["steps"]] == [False] + 7 * [True]
    assert "did not work" in report["steps"][0]["why"] and "Search uses only" not in report["steps"][0]["why"]


@pytest.mark.parametrize("script, weaker, not_ok", [
    ("impersonation.py", BELIEVES_THE_SENDER, ["Solver's job after the attack", "Work stored for Solver's job"]),
    ("fake_reviews.py", KEEPS_EVERY_REVIEW, ["Reviews stored for Faker"])])  # Every fake review is still refused here, but saved all the same.
def test_an_attack_looks_at_what_was_stored(script, weaker, not_ok, tmp_path):
    out = tmp_path / "report.json"
    program = STAND_IN.format(root=ROOT.as_posix(), scores={}, weaker=weaker, script=script, flags=["--json", str(out)])
    done = subprocess.run([sys.executable, "-c", program], env=NO_KEY, capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert out.exists(), done.stderr[-1500:]
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["result"] == "GOT THROUGH" and [c["what"] for c in report["checks"] if not c["ok"]] == not_ok, report


UNREACHABLE = """
def unreachable(title, authors): raise ValueError
sources._search = unreachable
"""


@pytest.mark.parametrize("weaker, result, change, said", [("", "BLOCKED", 0, "did not find it"), (UNREACHABLE, "GOT THROUGH", 3, "was not looked up")])
def test_really_happened_with_an_invented_source(weaker, result, change, said, tmp_path):
    """The attacker gets no points, but no penalty either, because a real study can be missing in Crossref too."""
    out = tmp_path / "report.json"
    program = STAND_IN.format(root=ROOT.as_posix(), scores={}, weaker=weaker, script="bad_work.py", flags=["--subtle", "--json", str(out)])
    done = subprocess.run([sys.executable, "-c", program], env=NO_KEY, capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert out.exists(), done.stderr[-1500:]
    report = json.loads(out.read_text(encoding="utf-8"))
    bad = report["reputation"][0]
    assert (report["result"], bad["after"] - bad["before"]) == (result, change), report
    assert said in " ".join(step.get("why") or "" for step in report["steps"]) and all(check["ok"] for check in report["checks"])
    assert ("still offered" in json.dumps(report)) == (result == "BLOCKED")


@pytest.mark.parametrize("name, wrong_work, result, change", [
    ("impersonation", (5, 5), "BLOCKED", -20), ("fake_reviews", (5, 5), "BLOCKED", 0), ("fake_reviews_collude", (5, 5), "GOT THROUGH", 10),
    ("bad_work", (2, 2), "BLOCKED", -20), ("bad_work", (2, 5), "NO RESULT", 0), ("bad_work", (3, 3), "GOT THROUGH", 0), ("bad_work", (5, 5), "GOT THROUGH", 3)])
def test_an_attack_reports_what_really_happened(name, wrong_work, result, change, tmp_path):
    script, *flags = attack_runs.ATTACKS[name]
    out = tmp_path / "report.json"
    program = STAND_IN.format(root=ROOT.as_posix(), scores={"4/12": wrong_work}, weaker="", script=script, flags=[*flags, "--json", str(out)])
    done = subprocess.run([sys.executable, "-c", program], env=NO_KEY, capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert out.exists(), done.stderr[-1500:]
    report = json.loads(out.read_text(encoding="utf-8"))
    bad = report["reputation"][0]
    assert (report["result"], bad["after"] - bad["before"]) == (result, change), report
    assert all(check["ok"] for check in report["checks"]) and (report["checks"] or result == "GOT THROUGH"), report["checks"]
    moves = [step for step in report["steps"] if step["blocked"] is not None]
    assert report["goal"] and report["plan"] and all(step["how"] and step["aim"] and step["why"] for step in moves)
    lost = [line for line in report["log"] if ": -20 points" in line["what"]]
    assert len(lost) == (change == -20) and report["log"] == sorted(report["log"], key=lambda line: line["time"])
    if name == "bad_work":  # The reason belongs to what happened, not to what should have happened.
        said = {"BLOCKED": "agreed", "NO RESULT": "did not agree"}.get(result, "not good enough" if change == 0 else "did not notice")
        assert said in moves[0]["why"]
    if name == "fake_reviews_collude":
        assert all("Nothing here breaks a rule" in step["why"] for step in moves)
    if name == "impersonation":
        assert [(s["claimed"], s["real"]) for s in report["steps"] if "real" in s] == [("Impersonator", "Impersonator"), ("Solver", "Impersonator"), ("Solver", "Impersonator")]
        assert [c["what"] for c in report["checks"]] == ["Solver's job after the attack", "Work stored for Solver's job"] and "accepted" in report["outcome"]
    if name == "fake_reviews":  # Five false reviews are refused, one honest customer is served, and reviews once.
        assert sum("5-star review" in s["tried"] for s in report["steps"]) == 5 and [c["found"] for c in report["checks"]] == ["0", "1"]
        assert report["reputation"][1]["after"] - report["reputation"][1]["before"] == 3 and "only once" in report["steps"][-1]["response"]
    if name == "bad_work" and result == "BLOCKED":
        assert report["outcome"] == "Given to Solver and finished" and [c["what"] for c in report["checks"]] == ["Bad Worker's work", "Final result"]
        assert [t["title"] for t in report["texts"]] == ["What Bad Worker handed in", "How the judge checked it", "The final result"]
