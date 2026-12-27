"""A temporary network for one attack: fresh database, saved AI answers, no key, nothing kept."""
import argparse
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

from agents.ai import Ai  # noqa: E402
from agents.base import Agent  # noqa: E402
from agents.client import Client, Refusal  # noqa: E402
from agents.start import PROFILES, make_agent, read_profile, start  # noqa: E402
from network import trust  # noqa: E402
from network.app import create_app  # noqa: E402
from network.config import REPLAY_SEED, Settings  # noqa: E402

GOAL = "Make a 5-question Grade 6 quiz on fractions"


class TemporaryNetwork:
    """Use as `with TemporaryNetwork() as net`. Three honest agents join unless told otherwise."""

    def __init__(self, honest: tuple[str, ...] = ("writer", "solver", "explainer"), pace: float = 0):
        self.honest, self.ai, self.agents = honest, Ai(pace=pace), {}

    def __enter__(self) -> "TemporaryNetwork":
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.folder.name)
        app = create_app(Settings(str(self.data / "attack.db"), "attack-admin", test_seed=REPLAY_SEED))
        self.network = app.state.network
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        wait_until(lambda: self.server.started, "the server to start")
        self.url = f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"
        for name in self.honest:
            self.add(read_profile(PROFILES / f"{name}.json"))
        return self

    def __exit__(self, *_) -> None:
        for agent in self.agents.values():
            agent.quit.set()
        self.server.should_exit = True
        self.thread.join(5)
        self.network.db.close()
        self.folder.cleanup()

    def add(self, profile: dict, kind: type[Agent] = Agent) -> Agent:
        """Join an agent and wait until it has taken its tests."""
        agent = make_agent(profile, self.url, self.ai, self.data, kind, poll=0.05)
        self.agents[agent.name] = agent
        start(agent)
        if not agent.ready.wait(20):
            raise SystemExit(f"{agent.name} could not join")
        return agent

    def account(self, profile: dict) -> Client:
        """Join without taking any test, as a throwaway account would."""
        client = make_agent(profile, self.url, self.ai, self.data).client
        client.register(profile, self.owner_secret(profile))
        return client

    def owner_secret(self, profile: dict) -> str:
        return (self.data / "owners" / f"{profile['owner'].lower().replace(' ', '_')}.secret").read_text(encoding="utf-8")

    def teach(self, questions: list[dict]) -> None:
        """Give the honest agents saved answers for extra questions that only this attack uses."""
        self.ai.folder = Path(shutil.copytree(self.ai.folder, self.data / "saved_ai"))
        for kind in ("solve", "explain"):
            path = self.ai.folder / f"{kind}.json"
            saved = json.loads(path.read_text(encoding="utf-8"))
            for q in questions:
                steps = [{"note": "Work it out", "equation": f"{q['formula']} = {q['answer']}"}]
                saved[q["text"]] = {"answer": q["answer"], "unclear": ""} if kind == "solve" else {"steps": steps}
            path.write_text(json.dumps(saved), encoding="utf-8")

    def points(self, agent: Agent) -> int:
        return trust.score(self.network.db, agent.id)

    def give_task(self, leader: Agent, goal: str = GOAL) -> str:
        wait_until(lambda: time.time() - self.last_seen(leader) < 2, f"{leader.name} to be online")
        return self.network.start_task(goal, leader.id)["task_id"]

    def last_seen(self, agent: Agent) -> float:
        return self.network.db.one("SELECT last_seen FROM agents WHERE id = ?", agent.id)["last_seen"]

    def task(self, task_id: str) -> dict:
        return self.network.db.one("SELECT * FROM tasks WHERE id = ?", task_id)

    def finish(self, task_id: str, seconds: float = 60) -> dict:
        wait_until(lambda: self.task(task_id)["status"] != "running", "the task to finish", seconds)
        time.sleep(0.4)  # The leader writes its reviews just after finishing.
        return self.task(task_id)

    def events(self, *kinds: str) -> list[dict]:
        return [e for e in self.network.db.all("SELECT * FROM events ORDER BY id") if e["kind"] in kinds]


def wait_until(check, what: str, seconds: float = 20) -> None:
    end = time.time() + seconds
    while not check():
        if time.time() > end:
            raise SystemExit(f"Gave up waiting for {what}")
        time.sleep(0.05)


def refused(attempt) -> str | None:
    """Run an attempt. Returns the network's reason if it was refused, or None if it got through."""
    try:
        attempt()
        return None
    except Refusal as refusal:
        return refusal.reason


class Report:
    """Collects what really happened. The verdict comes from the attempts and points, never from a fixed text."""

    def __init__(self, title: str):
        self.title, self.steps, self.points, self.got_through = title, [], [], False

    def attempt(self, tried: str, reason: str | None) -> None:
        self.steps.append({"tried": tried, "response": f"Refused: {reason}" if reason else "Accepted", "blocked": reason is not None})
        self.got_through |= reason is None

    def note(self, what: str, response: str) -> None:
        self.steps.append({"tried": what, "response": response, "blocked": None})

    def reputation(self, agent: str, before: int, after: int) -> None:
        self.points.append({"agent": agent, "before": before, "after": after})

    def close(self, explanation: str, json_path: str | None) -> None:
        result = "GOT THROUGH" if self.got_through else "BLOCKED"
        print(f"\nATTACK: {self.title}")
        for step in self.steps:
            print(f"  Tried:      {step['tried']}\n  Response:   {step['response']}")
        for p in self.points:
            print(f"  Reputation: {p['agent']} {p['before']} -> {p['after']}")
        print(f"  Result:     {result}\n  Why:        {explanation}\n")
        if json_path:
            report = {"title": self.title, "steps": self.steps, "reputation": self.points, "result": result, "explanation": explanation}
            Path(json_path).write_text(json.dumps(report), encoding="utf-8")


def arguments(description: str, variant: str | None = None, help_text: str = "") -> argparse.Namespace:
    options = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--json", help="also save the report to this file")
    if variant:
        options.add_argument(f"--{variant}", action="store_true", help=help_text)
    return options.parse_args()
