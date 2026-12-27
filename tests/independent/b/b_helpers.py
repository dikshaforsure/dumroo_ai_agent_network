"""Tools for tester B: raw signed messages (Raw) and real agent programs on a real server (Live)."""
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
for folder in (ROOT, ROOT / "attacks"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agents.ai import Ai, CannotDo  # noqa: E402,F401
from agents.base import Agent  # noqa: E402
from agents.client import Client  # noqa: E402
from network import trust  # noqa: E402
from network.app import create_app  # noqa: E402
from network.config import Refused, Settings  # noqa: E402
from network.identity import id_of, new_key, public_key_of, seal  # noqa: E402

GOAL = "Make a 5-question Grade 6 quiz on fractions"
ALL = ["write_questions", "solve_maths", "explain_steps"]
SAVED = {q["text"]: q for q in json.loads((ROOT / "saved_ai/write.json").read_text(encoding="utf-8"))["fractions | grade 6 | 5"]}
QUIZ = list(SAVED.values())
EASY = [{"text": f"Add {n} and {n + 1}. What do you get?", "formula": f"{n} + {n + 1}", "answer": str(2 * n + 1)} for n in range(10, 15)]


def why(attempt) -> str | None:
    """None if the attempt was accepted, else the reason."""
    try:
        attempt()
        return None
    except Refused as error:
        return error.reason


class Member:
    """An account driven by hand. Sends genuine signed messages straight to the network."""

    def __init__(self, raw: "Raw", name: str, skills, owner=None, allowed=("take_jobs", "hire_agents"), test=True):
        self.raw, self.net, self.name, self.key = raw, raw.net, name, new_key()
        self.id, self.owner = id_of(public_key_of(self.key)), owner or f"Owner {name}"
        self.net.register(seal(self.key, "register", {
            "name": name, "owner": self.owner, "owner_secret": f"secret-of-{self.owner}-long", "about": "x",
            "skills": list(skills), "allowed": list(allowed), "public_key": public_key_of(self.key)}))
        for skill in skills if test else ():
            job = self.act("start_test", skill=skill)
            assert self.act("result", job_id=job["job_id"], work=raw.right_work(job["job_id"]))["ok"]

    def act(self, action, **body):
        return self.net.act(seal(self.key, action, body))

    @property
    def points(self):
        return trust.score(self.net.db, self.id)

    def inbox(self, kind=None):
        return [m for m in self.act("inbox")["messages"] if kind in (None, m["type"])]


class Raw:
    """A network without a server socket. Public pages are read through `web`."""

    def __init__(self, folder: Path, **settings):
        self.app = create_app(Settings(str(folder / "raw.db"), "admin", **({"test_seed": 7} | settings)))
        self.net, self.db, self.web = self.app.state.network, self.app.state.network.db, TestClient(self.app, raise_server_exceptions=False)

    def member(self, name, *skills, **more):
        return Member(self, name, skills, **more)

    def job(self, job_id):
        return self.db.one("SELECT * FROM jobs WHERE id = ?", job_id)

    def task(self, task_id):
        return self.db.one("SELECT * FROM tasks WHERE id = ?", task_id)

    def questions(self, task_id):
        return json.loads(self.task(task_id)["questions"])

    def right_work(self, job_id, questions=EASY):
        """A perfect result, using the database as an all-knowing worker would."""
        job = self.job(job_id)
        payload = json.loads(job["payload"])
        if job["skill"] == "write_questions":
            return questions[:payload["count"]]
        if job["skill"] == "solve_maths":
            return [{"no": s["no"], "answer": s["answer"]} for s in json.loads(job["secret"])]
        return [{"no": q["no"], "steps": [{"note": "n", "equation": f"{q['answer']} * 1 = {q['answer']}"}]} for q in payload["questions"]]

    def start(self, leader, count=5, skills=ALL):
        task = self.net.start_task(GOAL, leader.id)["task_id"]
        leader.act("plan", task_id=task, skills=list(skills), topic="fractions", grade=6, count=count)
        return task

    def hire(self, hirer, task, skill, worker, accept=True):
        job = hirer.act("offer", task_id=task, skill=skill, worker_id=worker.id)["job_id"]
        return job, worker.act("accept", job_id=job)["payload"] if accept else None

    def do(self, hirer, task, skill, worker, questions=EASY):
        job, _ = self.hire(hirer, task, skill, worker)
        assert worker.act("result", job_id=job, work=self.right_work(job, questions))["ok"]
        return job

    def written(self, leader, writer, count=5, skills=ALL):
        """A task whose questions are written and wait for a solver."""
        task = self.start(leader, count, skills)
        return task, self.do(leader, task, "write_questions", writer)


PROFILES = {"Writer": ["write_questions"], "Solver": ["solve_maths"], "Explainer": ["explain_steps"]}


class Live:
    """A real server on a free port with real agent programs, using short waiting times."""

    def __init__(self, folder: Path, **settings):
        fast = {"test_seed": 7, "job_timeout": 2, "online_window": 5, "leader_timeout": 3}
        self.app = create_app(Settings(str(folder / "live.db"), "admin", **(fast | settings)))
        self.net, self.db, self.agents, self.threads = self.app.state.network, self.app.state.network.db, {}, {}
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=0, log_level="critical"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        wait(lambda: self.server.started)
        self.url = f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"
        return self

    def __exit__(self, *_):
        for agent in self.agents.values():
            agent.quit.set()
        for thread in self.threads.values():
            thread.join(3)
        self.server.should_exit = True
        self.thread.join(5)
        self.db.close()

    def add(self, name, skills=None, ai=None, kind=Agent, owner=None, allowed=("take_jobs", "hire_agents"), key=None, wait_ready=True, **timing):
        owner = owner or f"Owner {name}"
        profile = {"name": name, "owner": owner, "about": "x", "skills": skills or PROFILES[name], "allowed": list(allowed)}
        times = {"poll": 0.03, "offer_timeout": 1, "answer_timeout": 1.5, "job_timeout": 2.3, "patience": 1.5} | timing
        agent = kind(profile, f"secret-of-{owner}-long", Client(self.url, key or new_key()), ai or Ai(), **times)
        self.agents[name] = agent
        self.threads[name] = threading.Thread(target=agent.run, daemon=True)
        self.threads[name].start()
        if wait_ready:
            assert agent.ready.wait(15), f"{name} did not join"
        return agent

    def give(self, leader, goal=GOAL):
        return self.net.start_task(goal, leader.id)["task_id"]

    def status(self, task_id):
        return self.db.one("SELECT status FROM tasks WHERE id = ?", task_id)["status"]

    def end(self, task_id, seconds=15):
        """Wait for a task to end, looking at the public page now and then as a browser does. Returns the task."""
        until = time.time() + seconds
        while self.status(task_id) == "running" and time.time() < until:
            self.net.end_abandoned_tasks()
            time.sleep(0.1)
        time.sleep(0.3)  # Reviews follow just after the end.
        return self.db.one("SELECT * FROM tasks WHERE id = ?", task_id)

    def jobs(self, task_id):
        return self.db.all("SELECT j.*, a.name AS worker, h.name AS hirer FROM jobs j JOIN agents a ON a.id = j.worker_id"
                           " JOIN agents h ON h.id = j.hirer_id WHERE task_id = ? ORDER BY j.time", task_id)

    def points(self, agent):
        return trust.score(self.db, agent.id)

    def busy(self, agent):
        from network import discovery
        return discovery.is_busy(self.db, agent.id)


def wait(check, seconds=10):
    until = time.time() + seconds
    while time.time() < until:
        if check():
            return True
        time.sleep(0.03)
    return False
