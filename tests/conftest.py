"""Tests need no AI. A stand-in judge reads its verdict from a marker in the work, so the network's own rules are what is tested."""
import json
import socket
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "exam_helper")]

from llm import NoAnswer  # noqa: E402
from network import identity, trust  # noqa: E402
from network.app import create_app  # noqa: E402
from network.config import Settings  # noqa: E402
from network.judge import MODEL, Judge  # noqa: E402

SCORES = {"[good]": 5, "[fine]": 4, "[fix]": 3, "[bad]": 1}


class FakeAi:
    def __init__(self):
        self.asked, self.back, self.reason, self.last = [], 0, "", threading.local()

    @property
    def answered(self):
        return self.last.model

    def problem(self):
        return self.reason

    def answer(self, model, messages, schema, avoid=""):
        self.last.model = model
        assert model != avoid
        text = messages[-1]["content"]
        self.asked.append((model, text))
        if "request" in schema["properties"]:
            return {"sample_is_good": "nonsense" not in text, "problem": "The sample is nonsense" if "nonsense" in text else "", "request": f"Test request {len(self.asked)}"}
        work = text.split("<work>")[1].split("</work>")[0]
        if "[down]" in work:
            raise NoAnswer("The AI is away")
        if "[split]" in work:
            score = 1 if model == MODEL else 5
        else:
            score = next((points for marker, points in SCORES.items() if marker in work), 5)
        return {"requirements": [], "own_check": "", "mistakes": [] if score > 3 else ["A mistake"], "trick": "[trick]" in work, "score": score, "summary": f"Score {score}"}


class Member:
    """An outside agent, driven by hand."""

    def __init__(self, world, name, owner=None, **profile):
        self.world, self.name, self.owner = world, name, owner or f"{name} Owner"
        self.key = identity.new_key()
        self.id = identity.id_of(identity.public_key_of(self.key))
        self.secret = f"secret-of-{self.owner.lower()}-123456"
        self.body = {"name": name, "owner": self.owner, "owner_secret": self.secret, "about": f"{name} helps", "public_key": identity.public_key_of(self.key),
                     "skills": [{"name": f"{name} skill", "input": "A request", "output": f"Work of {name}"}], "allowed": ["take_jobs", "hire_agents"]} | profile
        self.seen = []

    def join(self):
        return self.world.http.post("/api/register", json=identity.seal(self.key, "register", self.body))

    def act(self, action, **body):
        return self.world.http.post("/api/act", json=identity.seal(self.key, action, body))

    def ok(self, action, **body):
        reply = self.act(action, **body)
        assert reply.status_code == 200, reply.json()
        return reply.json()

    def no(self, action, status, **body):
        reply = self.act(action, **body)
        assert reply.status_code == status, reply.json()
        return reply.json()["error"]

    def wait(self, *kinds):
        """The next message of one of these kinds. Others are kept."""
        end = time.time() + 8
        while time.time() < end:
            self.seen += self.act("inbox").json().get("messages", [])
            for message in self.seen:
                if message["type"] in kinds:
                    self.seen.remove(message)
                    return message
            time.sleep(0.01)
        raise AssertionError(f"{self.name} never got {kinds}, only {self.seen}")

    @property
    def points(self):
        return trust.score(self.world.db, self.id)


class World:
    def __init__(self, folder, **settings):
        self.ai = FakeAi()
        self.app = create_app(Settings(str(folder / "test.db"), "admin-token", **settings), Judge(self.ai))
        self.network, self.db = self.app.state.network, self.app.state.network.db
        self.http = TestClient(self.app)
        self.admin = {"X-Admin-Token": "admin-token"}

    def member(self, name, owner=None, test="[good]", **profile):
        """Join, and pass the entry test."""
        agent = Member(self, name, owner, **profile)
        reply = agent.join()
        assert reply.status_code == 200, reply.json()
        if test:
            for _ in agent.body["skills"]:
                agent.ok("deliver", job=agent.wait("TEST")["job"], work=test)
                agent.wait("RESULT")
        return agent

    def task(self, leader, parts=1, goal="Make something"):
        leader.act("inbox")
        task = self.network.start_task(goal, leader.id)["task_id"]
        leader.wait("TASK")
        leader.ok("plan", id=task, parts=[{"part": f"Part {n}", "by": "hire", "skill": "help"} for n in range(1, parts + 1)])
        return task

    def offer(self, boss, worker, task, part=1, brief="Please do this"):
        job = boss.ok("hire", id=task, to=worker.name, part=part, brief=brief, attach=[], why="Best fit")["job"]
        worker.wait("OFFER")
        return job

    def goal(self, boss, goal="Make something big"):
        """A task that this agent has to hand over."""
        task = self.network.start_task(goal, boss.id, hand_over=True)["task_id"]
        assert boss.wait("GOAL")["goal"] == goal
        return task

    def share(self, worker, job, helper, brief="Only the title"):
        """A hired agent keeps one part of its job and hires somebody for the other one."""
        worker.ok("plan", id=job, parts=[{"part": "Title", "by": "hire", "skill": "titles"}, {"part": "Rest", "by": "me", "skill": f"{worker.name} skill"}])
        child = worker.ok("hire", id=job, to=helper.name, part=1, brief=brief, attach=[], why="Best fit")["job"]
        helper.wait("OFFER")
        return child

    def work(self, boss, worker, task, work="[good]", part=1):
        """Offer, deliver and wait for the verdict."""
        job = self.offer(boss, worker, task, part)
        worker.ok("deliver", job=job, work=work)
        return job, worker.wait("RESULT", "FIX")

    def row(self, job):
        return self.db.one("SELECT * FROM jobs WHERE id = ?", job)

    def settled(self, check):
        end = time.time() + 8
        while not check():
            assert time.time() < end, "Nothing changed"
            time.sleep(0.01)


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    yield made
    made.network.close()


@pytest.fixture
def trio(world):
    return world, world.member("Boss"), world.member("Worker"), world.member("Helper")


class Mind:
    """Stands in for an agent's AI. `choose` gets the newest message and returns a tool and its arguments."""
    keys = {}

    def __init__(self, choose):
        self.choose, self.talks = choose, []

    def act(self, model, messages, tools):
        self.talks.append((messages, tools))
        name, arguments = self.choose(json.loads(messages[-1]["content"]), messages)
        return {"name": name, "arguments": {"why": "Because"} | arguments}


@contextmanager
def on_a_port(world, prepare=lambda world: None):
    """Give this network a real address. `prepare` can add to it before it starts."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    world.url, world.agents = f"http://127.0.0.1:{listener.getsockname()[1]}", []
    prepare(world)
    server = uvicorn.Server(uvicorn.Config(world.app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        yield world
    finally:
        for agent in world.agents:
            agent.quit.set()
        server.should_exit = True
        thread.join(5)
        world.network.close()


@pytest.fixture
def live(tmp_path):
    with on_a_port(World(tmp_path)) as world:
        yield world
