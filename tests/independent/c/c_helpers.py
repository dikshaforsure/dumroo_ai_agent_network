"""Starts the real run.py and join.py as separate programs, on free ports and in temporary folders."""
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
GUEST = ROOT / "agents" / "profiles" / "guests" / "second_solver.json"
GOAL = "Make a 5-question Grade 6 quiz on fractions"


def free_port() -> int:
    for port in range(8110, 8200):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("no free port")


def until(check, what: str, seconds: float = 25):
    end = time.time() + seconds
    while True:
        value = check()
        if value:
            return value
        assert time.time() < end, f"gave up waiting for {what}"
        time.sleep(0.1)


class Program:
    """A script of the project, with its output collected while it runs."""

    def __init__(self, *args):
        env = {k: v for k, v in os.environ.items() if k != "GROQ_API_KEY"} | {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
        self.process = subprocess.Popen([sys.executable, "-u", *map(str, args)], cwd=ROOT, env=env, text=True, encoding="utf-8",
                                        errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        self.lines: list[str] = []
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.process.stdout:
            self.lines.append(line)

    @property
    def output(self) -> str:
        return "".join(self.lines)

    def wait(self, seconds: float) -> int | None:
        """The exit code, or None if it is still running."""
        try:
            self.process.wait(seconds)
        except subprocess.TimeoutExpired:
            return None
        self.reader.join(3)
        return self.process.returncode

    def kill(self):
        self.process.kill()
        self.process.wait(10)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.kill()


class Running(Program):
    """run.py on its own port."""

    def __init__(self, data: Path, *flags, port: int | None = None, pace: float = 0.05):
        self.port = port or free_port()
        self.data = data
        super().__init__("run.py", "--port", self.port, "--data", data, "--pace", pace, *flags)
        self.url = f"http://127.0.0.1:{self.port}"
        self.token = until(lambda: re.search(r"#admin=(\S+)", self.output) or self.process.poll() is not None and self._died(), "run.py to start").group(1)
        self.http = httpx.Client(base_url=self.url, trust_env=False, timeout=30)

    def _died(self):
        raise AssertionError(f"run.py ended: {self.output}")

    def __exit__(self, *_):
        self.http.close()
        self.kill()

    def state(self) -> dict:
        return self.http.get("/api/state").json()

    def agent(self, name: str) -> dict | None:
        return next((a for a in self.state()["agents"] if a["name"] == name), None)

    def page(self, name: str) -> dict:
        return self.http.get(f"/api/agents/{self.agent(name)['id']}").json()

    def task(self, task_id: str) -> dict:
        return self.http.get(f"/api/tasks/{task_id}").json()

    def post(self, path: str, body=None, token: str | None = ""):
        headers = {} if token is None else {"X-Admin-Token": token or self.token}
        return self.http.post(path, json=body if body is not None else {}, headers=headers)

    def control(self, name: str, command: str):
        reply = self.post(f"/api/agents/{self.agent(name)['id']}/{command}")
        assert reply.status_code == 200, reply.text

    def trained(self, *names: str, points: int = 20):
        until(lambda: all((a := self.agent(n)) and a["points"] >= points for n in names), f"{names} to pass their tests")
        return self

    def start_task(self, leader: str, goal: str = GOAL) -> str:
        reply = until(lambda: (r := self.post("/api/tasks", {"goal": goal, "leader_id": self.agent(leader)["id"]})).status_code == 200 and r,
                      f"{leader} to take a task")
        return reply.json()["task_id"]

    def finish(self, task_id: str, seconds: float = 40) -> dict:
        return until(lambda: (t := self.task(task_id))["status"] != "running" and t, "the task to end", seconds)
