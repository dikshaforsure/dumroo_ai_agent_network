"""Runs the attack scripts for the admin page, in the background, so a slow attack never blocks the page or the stop button."""
import json
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .config import Refused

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


class AttackRuns:
    def __init__(self):
        self.lock = threading.Lock()
        self.running: set[str] = set()
        self.reports: dict[str, dict] = {}
        self.failures: dict[str, str] = {}  # why an attack gave no report

    def state(self) -> dict:
        with self.lock:
            return {"running": sorted(self.running), "reports": dict(self.reports), "failures": dict(self.failures)}

    def start(self, name: str) -> None:
        if name not in ATTACKS:
            raise Refused(404, "Unknown attack")
        with self.lock:
            if name in self.running:
                raise Refused(409, "This attack is still running")
            self.running.add(name)
            self.reports.pop(name, None)  # An old result must not look like the new one.
            self.failures.pop(name, None)
        threading.Thread(target=self._run, args=(name,), daemon=True).start()

    def _run(self, name: str) -> None:
        report, failure = None, ""
        try:
            report = run_script(*ATTACKS[name])
        except subprocess.TimeoutExpired:
            failure = "The attack took too long. The AI is probably over its limit"
        except Exception as error:  # noqa: BLE001 - whatever went wrong, the page must say so
            failure = str(error) or type(error).__name__
        with self.lock:
            self.running.discard(name)
            if report:
                self.reports[name] = report
            else:
                self.failures[name] = failure


def run_script(script: str, *flags: str) -> dict:
    """The same script a judge runs by hand, in its own temporary network."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "report.json"
        done = subprocess.run([sys.executable, str(SCRIPTS / script), *flags, "--json", str(out)], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIME_LIMIT)
        if not out.exists():
            raise RuntimeError((done.stderr.strip().splitlines() or ["The attack script failed"])[-1][:300])
        return json.loads(out.read_text(encoding="utf-8"))
