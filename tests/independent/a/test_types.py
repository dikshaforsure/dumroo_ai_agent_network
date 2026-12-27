"""Malformed input. Only Refused may escape; over HTTP nothing may become a 500."""
import json

import pytest

from a_helpers import Member, QUESTIONS, deliver, good_work, hire, job, make_net, register_body, signed, start
from network.config import Refused, Settings
from network.identity import new_key, seal

BAD = [None, True, 0, -1, 1.5, float("nan"), float("inf"), 10**30, 10**400, "", " ", "x" * 5000, "\x00", "\u202e", [], [[]], {}, {"a": 1}, [None], ["x"], [{}]]
SURROGATE = "\ud800"
FIELDS = ["skill", "task_id", "job_id", "worker_id", "reason", "text", "stars", "work", "quiz_no", "no", "replacement", "topic", "grade", "count", "skills"]


def only_refused(call, *args):
    try:
        call(*args)
    except Refused:
        pass


@pytest.mark.parametrize("value", BAD, ids=lambda v: repr(v)[:15])
def test_act_field_types(net, leader, worker, value):
    task = start(net, leader, count=1)
    job_id = hire(leader, worker, task, "write_questions")
    base = {"task_id": task, "job_id": job_id, "skill": "write_questions", "worker_id": worker.id, "reason": "r", "text": "t",
            "stars": 5, "quiz_no": 1, "no": 1, "topic": "t", "grade": 1, "count": 1, "skills": ["write_questions"]}
    for who in (leader, worker):
        for action in net.actions:
            if action in ("result", "fail", "give_up"):
                continue
            for field in FIELDS:
                only_refused(net.act, seal(who.key, action, base | {field: value}))


@pytest.mark.parametrize("skill", ["write_questions", "solve_maths", "explain_steps"])
def test_result_types(net, skill):
    for i, value in enumerate(BAD):
        m = Member(net, f"Agent x{i}q", "Bob", tested=[])
        for inner in ([value], [{"no": value, "answer": value, "steps": value, "text": value, "formula": value}] * 4,
                      [{"no": n, "answer": value, "steps": [value], "text": "q 1 2", "formula": value} for n in (1, 2, 3, 4)]):
            j = m.act("start_test", skill=skill)["job_id"]
            assert m.act("result", job_id=j, work=inner)["ok"] is False
        assert m.score == 0


@pytest.mark.parametrize("field", ["public_key", "name", "owner", "owner_secret", "about", "skills", "allowed"])
def test_register_types(net, field):
    for value in BAD:
        key = new_key()
        only_refused(net.register, seal(key, "register", register_body(key, "Solver", "Olive") | {field: value}))


@pytest.mark.parametrize("field", ["name", "owner", "owner_secret", "about"])
def test_register_lone_surrogate(net, field):
    key = new_key()
    only_refused(net.register, seal(key, "register", register_body(key) | {field: "a" * 20 + SURROGATE}))


def test_act_lone_surrogate_ids(net, worker):
    for action, field in (("accept", "job_id"), ("review", "job_id"), ("find", "task_id")):
        only_refused(net.act, seal(worker.key, action, {field: SURROGATE, "skill": "solve_maths", "stars": 5, "text": "t"}))


def test_bad_work_penalty_cannot_be_dodged_with_a_crash(net, leader, worker):
    task = start(net, leader, count=1)
    job_id = hire(leader, worker, task, "write_questions")
    try:
        worker.act("result", job_id=job_id, work=[{"text": "What?", "formula": SURROGATE, "answer": "1"}])
    except Refused:
        pass
    except Exception as error:
        pytest.fail(f"crashed with {error!r}; score {worker.score}, job {job(net, job_id)['status']}")


def test_twice_dropped_question_does_not_crash(net, leader, worker, helper):
    task = start(net, leader, count=1)
    deliver(worker, hire(leader, worker, task, "write_questions"))
    solving = hire(leader, helper, task, "solve_maths")
    no = next(i["no"] for i in json.loads(job(net, solving)["secret"]) if i["quiz_no"] == 1)
    helper.act("question", job_id=solving, no=no, text="Which one?")
    helper.act("question", job_id=solving, no=no, text="Hello?")
    leader.act("drop_question", task_id=task, quiz_no=1)
    leader.act("answer", job_id=solving, quiz_no=1)
    try:
        leader.act("answer", job_id=solving, quiz_no=1)
    except Refused:
        pass


# ---- The same, through the real HTTP model, to prove a client can reach it --------------------------------

@pytest.fixture
def web(tmp_path):
    from fastapi.testclient import TestClient
    from network.app import create_app
    app = create_app(Settings(database=str(tmp_path / "web.db"), admin_token="t", test_seed=7))
    with TestClient(app, raise_server_exceptions=False) as client:
        client.net = app.state.network
        yield client


def post(client, path, envelope):
    return client.post(path, content=json.dumps(envelope), headers={"content-type": "application/json"})


def test_http_huge_time(web):
    assert post(web, "/api/act", seal(new_key(), "inbox", {}) | {"time": 10**400}).status_code < 500


def test_http_surrogate_register(web):
    key = new_key()
    assert post(web, "/api/register", seal(key, "register", register_body(key, about="hi " + SURROGATE))).status_code < 500


@pytest.mark.parametrize("depth", [100, 900, 3000, 20000])
def test_http_deep_nesting(web, depth):
    raw = json.dumps(seal(new_key(), "inbox", {"x": 0})).replace('"x": 0', '"x": ' + "[" * depth + "]" * depth)
    assert web.post("/api/act", content=raw, headers={"content-type": "application/json"}).status_code < 500


def test_http_surrogate_question_does_not_trap_the_solver(web):
    """A writer hides a broken character in a question; whoever is hired next must still get its job."""
    net = web.net
    leader, writer, solver = (Member(net, n, f"Owner {n}") for n in ("Leader", "Scribe", "Counter"))
    task = start(net, leader, count=1)
    j = hire(leader, writer, task, "write_questions")
    r = post(web, "/api/act", seal(writer.key, "result", {"job_id": j, "work": [QUESTIONS[0] | {"text": QUESTIONS[0]["text"] + SURROGATE}]}))
    print("writer result:", r.status_code, r.text, "writer score", writer.score)
    if r.status_code >= 400 or not r.json()["ok"]:
        return
    j = hire(leader, solver, task, "solve_maths", accept=False)
    r = post(web, "/api/act", seal(solver.key, "accept", {"job_id": j}))
    assert r.status_code == 200, f"accept gave {r.status_code}; solver score {solver.score}, writer score {writer.score}, job {job(net, j)['status']}"
