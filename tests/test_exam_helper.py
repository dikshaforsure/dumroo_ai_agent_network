"""The exam helper runs as a separate program from its own folder, with nothing from the app next to it."""
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from common import GOAL, wait_until
from network import checker
from network.config import SKILLS, Settings
from network.guide import guide

HELPER = Path(__file__).resolve().parent.parent / "exam_helper"


@pytest.fixture
def helper(net, tmp_path):
    folder = shutil.copytree(HELPER, tmp_path / "outside", ignore=shutil.ignore_patterns("__pycache__"))
    started = []

    def start(request=GOAL, *flags):
        # -I keeps Python from finding the app's own code.
        command = [sys.executable, "-I", str(folder / "exam_helper.py"), request, "--network", net.url, *flags]
        started.append(subprocess.Popen(command, cwd=folder, text=True, encoding="utf-8", errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
        return started[-1]
    yield start
    for process in started:
        process.kill()


def strangers(net):
    return [a for a in httpx.get(f"{net.url}/api/state", trust_env=False).json()["agents"] if a["owner"].startswith("Teacher ")]


def last_task(net):
    return net.network.db.one("SELECT * FROM tasks ORDER BY created DESC")


def test_a_stranger_joins_hires_and_brings_back_the_quiz(net, helper, tmp_path):
    process = helper(GOAL, "--save", str(tmp_path / "quiz.txt"))
    output = process.communicate(timeout=60)[0]
    assert process.returncode == 0, output
    quiz = (tmp_path / "quiz.txt").read_text(encoding="utf-8")
    assert quiz in output and all(f"\n{no}. " in quiz for no in range(1, 6))
    [stranger] = strangers(net)
    assert stranger["points"] == 20 and stranger["verified"] == ["explain_steps"] and stranger["allowed"] == ["hire_agents"]
    jobs = net.network.db.all("SELECT * FROM jobs WHERE hirer_id = ? AND worker_id != ? AND status = 'done'", stranger["id"], stranger["id"])
    assert {j["worker_id"] for j in jobs} == {net.agents["Writer"].id, net.agents["Solver"].id} and all(j["reviewed"] for j in jobs)
    assert last_task(net)["status"] == "done" and last_task(net)["leader_id"] == stranger["id"]


def test_every_run_is_a_new_agent(net, helper):
    for _ in range(2):
        assert helper().wait(60) == 0
    first, second = strangers(net)
    assert first["id"] != second["id"] and first["name"] != second["name"] and first["owner"] != second["owner"]


def test_it_says_no_without_joining_when_the_network_cannot_help(net, helper):
    process = helper("Write a poem about rain for my class")
    assert "Sorry, I have no quiz for you" in process.communicate(timeout=30)[0] and process.returncode == 1
    assert not strangers(net)


def test_it_admits_that_nobody_was_available(net, helper):
    net.network.stop(net.agents["Solver"].id)
    process = helper(GOAL, "--patience", "1")
    output = process.communicate(timeout=60)[0]
    assert process.returncode == 1 and "nobody on the network was free to solve maths" in output and "Traceback" not in output
    assert last_task(net)["status"] == "failed"


def test_a_person_can_stop_the_stranger_too(net, helper):
    net.network.stop(net.agents["Solver"].id)
    process = helper()
    wait_until(lambda: net.network.db.one("SELECT 1 FROM events WHERE kind = 'waiting'"), "it to look for a solver")
    net.network.stop(strangers(net)[0]["id"])
    output = process.communicate(timeout=30)[0]
    assert process.returncode == 1 and "This agent is stopped" in output and last_task(net)["status"] == "stopped"


def test_no_network_gives_a_message(helper, net):
    process = helper(GOAL, "--network", "http://127.0.0.1:9")
    assert "does not answer" in process.communicate(timeout=40)[0] and process.returncode == 1


def test_the_guide_matches_the_network(net):
    shown = httpx.get(f"{net.url}/api/guide", trust_env=False).json()
    assert shown == guide(Settings("", ""))
    assert set(shown["actions"]) == set(net.network.actions) and tuple(shown["skills"]) == SKILLS
    question = {"no": 1, "text": "", "answer": "7", "quiz_no": None}
    assert not checker.check_questions(shown["work"]["write_questions"], 1)[1]
    assert not checker.check_answers(shown["work"]["solve_maths"], [question])[2]
    assert not checker.check_steps(shown["work"]["explain_steps"], [question])[1]
