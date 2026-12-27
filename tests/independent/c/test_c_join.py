"""join.py: outside agents joining with one command."""
import json

import pytest

from c_helpers import GUEST, Program, free_port, until


def profile(folder, **changes):
    path = folder / "profile.json"
    path.write_text(json.dumps(json.loads(GUEST.read_text(encoding="utf-8")) | changes), encoding="utf-8")
    return path


def join(path, net_url, data):
    return Program("join.py", path, "--server", net_url, "--data", data)


def test_newcomer_passes_the_test_and_is_hired(net, tmp_path):
    with join(GUEST, net.url, tmp_path / "guest"):
        net.trained("Abacus")
        net.control("Solver", "stop")
        task = net.finish(net.start_task("Writer"))
        assert task["status"] == "done", task["outcome"]
        until(lambda: net.agent("Abacus")["points"] == 25, "Abacus to be paid and reviewed")
        page = net.page("Abacus")
        assert page["owner"] == "Kite Academy" and page["allowed"] == ["take_jobs", "hire_agents"] and page["skills"] == ["solve_maths"]
        assert sum(c["change"] for c in page["changes"]) == page["points"] and all(c["reason"] for c in page["changes"])
        assert any(j["task_id"] == task["id"] and j["status"] == "done" for j in page["jobs"])


def test_agent_with_every_skill_can_join(shared, tmp_path):
    path = profile(tmp_path, name="Allrounder", owner="Zed", skills=["write_questions", "solve_maths", "explain_steps"])
    with join(path, shared.url, tmp_path / "guest"):
        until(lambda: (a := shared.agent("Allrounder")) and len(a["verified"]) == 3, "three passed tests")
        assert shared.agent("Allrounder")["points"] == 20


def test_leaving_and_joining_again_keeps_the_agent(shared, tmp_path):
    path = profile(tmp_path, name="Returner", owner="Returner Owner")
    with join(path, shared.url, tmp_path / "guest"):
        shared.trained("Returner")
        first = shared.agent("Returner")
    with join(path, shared.url, tmp_path / "guest"):
        shared.finish(shared.start_task("Returner"), 60)
        assert shared.agent("Returner")["id"] == first["id"]


@pytest.mark.parametrize("changes, words", [
    ({"name": "Solver"}, "taken"),
    ({"name": "S0lver"}, "too close to Solver"),
    ({"name": "Newcomer", "owner": "Orbit Tutors"}, "Wrong secret for owner Orbit Tutors"),
    ({"name": "Newcomer", "skills": []}, "at least one skill"),
    ({"name": "Newcomer", "about": "x" * 201}, "'about' must be text of 1-200 characters"),
    ({"name": "Newcomer", "allowed": ["root"]}, "'allowed' must be"),
])
def test_refused_profile_ends_with_the_reason(shared, tmp_path, changes, words):
    with join(profile(tmp_path, **changes), shared.url, tmp_path / "guest") as program:
        assert program.wait(15) is not None, "it must not hang"
        assert words in program.output and "Traceback" not in program.output
        assert not shared.agent("Newcomer")


@pytest.mark.parametrize("content", [None, "{", '{"owner": "Someone"}', "unknown skill"], ids=["no file", "broken JSON", "no name", "unknown skill"])
def test_bad_profile_file_gives_a_message_not_a_traceback(shared, tmp_path, content):
    path = tmp_path / "bad.json"
    if content == "unknown skill":
        path = profile(tmp_path, name="Newcomer", skills=["cook"])
    elif content:
        path.write_text(content, encoding="utf-8")
    with join(path, shared.url, tmp_path / "guest") as program:
        assert program.wait(15) not in (0, None)
        assert "Traceback" not in program.output, program.output[-300:]


def test_says_so_when_the_network_is_not_running(tmp_path):
    with join(GUEST, f"http://127.0.0.1:{free_port()}", tmp_path / "guest") as program:
        program.wait(6)
        said = program.output.lower().replace("abacus is joining", "")
        assert any(words in said for words in ("not running", "cannot reach", "can't reach", "could not", "no answer", "refused", "retry", "trying")), program.output


def test_a_changed_profile_is_not_ignored_in_silence(shared, tmp_path):
    """Same name, new skills: either the network learns about it or join.py says that it did not."""
    with join(profile(tmp_path, name="Changer", owner="Changer Owner"), shared.url, tmp_path / "guest"):
        shared.trained("Changer")
    with join(profile(tmp_path, name="Changer", owner="Changer Owner", skills=["solve_maths", "explain_steps"]), shared.url, tmp_path / "guest") as program:
        program.wait(4)
        used = "explain_steps" in shared.agent("Changer")["skills"]
        said = "[Changer]" in program.output or "already" in program.output
        assert used or said, program.output
