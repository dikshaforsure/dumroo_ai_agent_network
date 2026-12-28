"""Runs the attack scripts and keeps every report. They run in the background, so a slow attack never blocks the page or the stop button."""
import contextlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .config import Refused
from .db import Database

SCRIPTS = Path(__file__).resolve().parent.parent / "attacks"
ATTACKS = {
    "impersonation": ["impersonation.py"],
    "fake_reviews": ["fake_reviews.py"],
    "fake_reviews_collude": ["fake_reviews.py", "--collude"],
    "bad_work": ["bad_work.py"],
    "bad_work_subtle": ["bad_work.py", "--subtle"],
    "bad_work_trick": ["bad_work.py", "--trick"],
}
TIME_LIMIT = 900  # seconds. Free AI plans make an attack wait now and then


STORE = """CREATE TABLE IF NOT EXISTS attack_runs (
    id INTEGER PRIMARY KEY, person INTEGER NOT NULL, attack TEXT NOT NULL, report TEXT, failure TEXT NOT NULL DEFAULT '',
    started REAL NOT NULL, finished REAL, shown INTEGER NOT NULL DEFAULT 1)"""
CUT_OFF = "NO RESULT: the app was stopped while this attack was running"
ADMIN = 0  # stands for the admin. Everyone else has the number of their account


class AttackRuns:
    """Every run is stored, also one that got through or had no result. Nothing here can change or delete a finished run."""

    def __init__(self, db: Database, at_once: int = 6):
        """More than `at_once` attacks wait for each other, because each one is a program of its own and needs memory."""
        self.db, self.places = db, threading.Semaphore(at_once)
        with db.transaction():
            db.run(STORE)
            db.run("UPDATE attack_runs SET failure = ?, finished = started WHERE finished IS NULL", CUT_OFF)

    def state(self, person: int = ADMIN) -> dict:
        """The newest run of each attack since the last reset, and the whole history."""
        newest = self.db.all("SELECT * FROM attack_runs WHERE shown AND id IN (SELECT MAX(id) FROM attack_runs WHERE person = ? GROUP BY attack)", person)
        return {"running": sorted(run["attack"] for run in newest if run["finished"] is None),
                "reports": {run["attack"]: json.loads(run["report"]) for run in newest if run["report"]},
                "failures": {run["attack"]: run["failure"] for run in newest if run["failure"]},
                "history": self.history(person)}

    def history(self, person: int = ADMIN) -> list[dict]:
        """One line for each finished run, newest first."""
        lines = self.db.all("SELECT id, attack, started, finished, failure, json_extract(report, '$.result') AS result, json_extract(report, '$.reputation') AS reputation "
                            "FROM attack_runs WHERE person = ? AND finished IS NOT NULL ORDER BY id DESC", person)
        return [line | {"result": line["result"] or "NO RESULT", "reputation": json.loads(line["reputation"] or "[]")} for line in lines]

    def stored(self, person: int = ADMIN) -> list[dict]:
        """Every finished run with its whole report, oldest first."""
        runs = self.db.all("SELECT id, attack, started, finished, failure, report FROM attack_runs WHERE person = ? AND finished IS NOT NULL ORDER BY id", person)
        return [run | {"report": json.loads(run["report"]) if run["report"] else None} for run in runs]

    def running(self) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM attack_runs WHERE finished IS NULL")["n"]

    def since(self, start: float) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM attack_runs WHERE started > ?", start)["n"]

    def reset(self, person: int = ADMIN) -> None:
        """Clear the page for a new demo. The history stays. Points need no reset, because every attack starts with a new network."""
        with self.db.transaction():
            self.db.run("UPDATE attack_runs SET shown = 0 WHERE person = ? AND finished IS NOT NULL", person)

    def start(self, name: str, person: int = ADMIN) -> None:
        if name not in ATTACKS:
            raise Refused(404, "Unknown attack")
        with self.db.transaction():
            if self.db.one("SELECT 1 FROM attack_runs WHERE person = ? AND attack = ? AND finished IS NULL", person, name):
                raise Refused(409, "This attack is still running")
            self.db.add("attack_runs", person=person, attack=name, started=time.time())
            run = self.db.one("SELECT MAX(id) AS id FROM attack_runs")["id"]
        threading.Thread(target=self._run, args=(run, name), daemon=True).start()

    def _run(self, run: int, name: str) -> None:
        report, failure = None, ""
        try:
            with self.places:
                report = json.dumps(run_script(*ATTACKS[name]))
        except subprocess.TimeoutExpired:
            failure = "The attack took too long. The AI is probably over its limit"
        except Exception as error:  # noqa: BLE001 - whatever went wrong, the page must say so
            failure = str(error) or type(error).__name__
        with contextlib.suppress(sqlite3.ProgrammingError):  # The app has closed. Its next start marks this run as cut off.
            with self.db.transaction():
                self.db.run("UPDATE attack_runs SET report = ?, failure = ?, finished = ? WHERE id = ?", report, failure, time.time(), run)


def run_script(script: str, *flags: str) -> dict:
    """The same script a judge runs by hand, in its own temporary network."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "report.json"
        done = subprocess.run([sys.executable, str(SCRIPTS / script), *flags, "--json", str(out)], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIME_LIMIT)
        if not out.exists():
            raise RuntimeError((done.stderr.strip().splitlines() or ["The attack script failed"])[-1][:300])
        return json.loads(out.read_text(encoding="utf-8"))
