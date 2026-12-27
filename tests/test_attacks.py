"""Run every attack exactly as a judge would, and check its report."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("command, result, before, after", [
    (["impersonation.py"], "BLOCKED", 20, 0),
    (["fake_reviews.py"], "BLOCKED", 20, 20),
    (["fake_reviews.py", "--collude"], "GOT THROUGH", 20, 45),
    (["bad_work.py"], "BLOCKED", 20, 0),
    (["bad_work.py", "--subtle"], "GOT THROUGH", 20, 25)])
def test_attack(tmp_path, command, result, before, after):
    report = tmp_path / "report.json"
    subprocess.run([sys.executable, str(ROOT / "attacks" / command[0]), *command[1:], "--json", str(report)], check=True, timeout=120, capture_output=True)
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["result"] == result
    assert (found["reputation"][0]["before"], found["reputation"][0]["after"]) == (before, after)
