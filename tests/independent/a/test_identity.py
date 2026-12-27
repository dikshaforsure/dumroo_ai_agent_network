import copy
import threading
import time

import pytest

from a_helpers import Member, age, deliver, hire, make_net, register_body, signed, start
from network.config import Refused
from network.identity import check_name, id_of, new_key, public_key_of, seal


def refused(call, *args, status=None, **kw):
    with pytest.raises(Refused) as caught:
        call(*args, **kw)
    if status:
        assert caught.value.status == status, caught.value.reason
    return caught.value


@pytest.mark.parametrize("field,value", [
    ("body", {"x": 1}), ("action", "find"), ("nonce", "f" * 32), ("time", None), ("signature", "00" * 64), ("signature", "zz"), ("signature", "")])
def test_any_changed_field_is_refused(net, worker, field, value):
    message = seal(worker.key, "inbox", {})
    message[field] = message["time"] - 1 if field == "time" else value
    refused(net.act, message, status=401)
    assert worker.score == 20


def test_changed_agent_id_does_not_hurt_anyone(net, worker, leader):
    """A captured honest message pointed at another agent must not frame its author."""
    message = seal(worker.key, "inbox", {}) | {"agent_id": leader.id}
    refused(net.act, message, status=401)
    assert (worker.score, leader.score) == (20, 20)


def test_added_and_nested_body_changes_refused(net, worker):
    message = signed(worker.key, "result", {"job_id": "a", "work": [{"no": 1, "answer": "1"}]})
    altered = copy.deepcopy(message)
    altered["body"]["work"][0]["answer"] = "2"
    refused(net.act, altered, status=401)
    for swap in (True, 1.0, "1"):
        altered["body"]["work"] = [{"no": swap, "answer": "1"}]
        refused(net.act, altered, status=401)


@pytest.mark.parametrize("offset", [-62, -3600, 62, 3600, -10**9, 10**9])
def test_expired_and_future_messages(net, worker, offset):
    refused(net.act, signed(worker.key, "inbox", {}, time=int(time.time()) + offset), status=401)


def test_repeat_refused_and_still_refused_until_expiry(net, worker, monkeypatch):
    now = time.time()
    message = signed(worker.key, "inbox", {}, time=int(now) + 59)  # as far ahead as allowed
    net.act(message)
    refused(net.act, message, status=409)
    for later in range(0, 400, 10):
        monkeypatch.setattr(time, "time", lambda: now + later)
        try:
            Member.act(worker, "inbox")  # triggers the purge
        except Refused:
            pass
        refused(net.act, message)


def test_repeat_with_reencoded_signature(net, worker):
    message = seal(worker.key, "inbox", {})
    net.act(message)
    refused(net.act, message | {"signature": message["signature"].upper()}, status=409)


def test_register_replay_and_cross_use(net):
    key = new_key()
    message = seal(key, "register", register_body(key))
    net.register(message)
    refused(net.register, message, status=409)
    refused(net.act, message)
    refused(net.register, seal(key, "inbox", register_body(key, "Other")), status=401)


def test_same_nonce_from_two_agents_is_fine(net, worker, leader):
    net.act(signed(worker.key, "inbox", {}, nonce="ab" * 16))
    net.act(signed(leader.key, "inbox", {}, nonce="ab" * 16))


def test_forger_loses_all_and_victim_nothing(net, worker, leader):
    refused(net.act, seal(worker.key, "inbox", {}, agent_id=leader.id), status=401)
    assert (worker.score, leader.score) == (0, 20)


def test_outsider_forger_hurts_nobody(net, worker, leader):
    refused(net.act, seal(new_key(), "inbox", {}, agent_id=leader.id), status=401)
    assert (worker.score, leader.score) == (20, 20)


def test_expired_forgery_hurts_nobody(net, worker, leader):
    refused(net.act, signed(worker.key, "inbox", {}, agent_id=leader.id, time=int(time.time()) - 100))
    assert worker.score == 20


def test_forger_cannot_hide_points_in_a_stake(net, worker, leader):
    """PRD: the server 'takes all its points'. A stake must not survive the penalty."""
    task = start(net, leader, count=1)
    job_id = hire(leader, worker, task, "write_questions")
    refused(net.act, seal(worker.key, "inbox", {}, agent_id=leader.id), status=401)
    assert worker.score == 0
    leader.act("fail", task_id=task, reason="over")  # the job is cancelled
    assert worker.score == 0, "the forger got its stake back and can take jobs again"


@pytest.mark.parametrize("name", ["S0lver", "solver", "SOLVER", "So1ver", "5olver", "Sol ver", "Sol-ver", "S_o_l_v_e_r", "  Solver  ", "Solver-", "SoIver"])
def test_lookalikes_refused(net, name):
    Member(net, "Solver", "Olive", tested=[])
    key = new_key()
    refused(net.register, seal(key, "register", register_body(key, name, "Mallory")), status=409)


@pytest.mark.parametrize("name", ["Sоlver", "Solvеr", "Ｓolver", "Solver\u200b", "Solver\n", "Sölver", "<b>Solver</b>", "", " ", "a", "-ab", "x" * 31, "Solver\x00"])
def test_odd_names_refused(net, name):
    Member(net, "Solver", "Olive", tested=[])
    key = new_key()
    refused(net.register, seal(key, "register", register_body(key, name, "Mallory")))


def test_multi_letter_lookalikes():
    assert check_name("Warner") == check_name("Wamer")
    assert check_name("VVriter") == check_name("Writer")


def test_owner_secret(net):
    Member(net, "First", "Olive", tested=[])
    for owner in ("Olive", "OLIVE", " olive "):
        key = new_key()
        refused(net.register, seal(key, "register", register_body(key, "Second", owner, owner_secret="x" * 20)), status=403)
    key = new_key()
    refused(net.register, seal(key, "register", register_body(key, "Second", "Olive", owner_secret="short")), status=422)
    assert not net.db.one("SELECT 1 FROM agents WHERE name = 'Second'")


def test_owner_can_only_task_own_agent(net, leader):
    Member(net, "Mine", "Mallory", tested=[])
    secret = "secret-of-mallory-000000"
    for owner, sec in (("Mallory", secret), ("Owner L", secret), ("Owner L", None), ("Owner L", ""), ("", secret), ("Owner L", "x")):
        refused(net.start_task, "goal", leader.id, owner, sec)
    assert net.start_task("goal", leader.id, "owner l", "secret-of-owner l-000000")


def test_register_for_somebody_elses_key(net, worker):
    mine = new_key()
    body = register_body(worker.key, "Copy", "Mallory")
    refused(net.register, seal(mine, "register", body))
    refused(net.register, seal(mine, "register", body, agent_id=worker.id), status=401)


def test_stopped_agent_refused_everywhere(net, worker):
    net.stop(worker.id)
    for action in net.actions:
        assert refused(worker.act, action).status == 403


def test_threads_same_message_once(net, worker):
    message = seal(worker.key, "start_test", {"skill": "nope"})
    results = race([lambda: net.act(message)] * 24)
    assert sum(getattr(r, "status", 0) == 409 for r in results) == 23


def race(calls):
    gate, out = threading.Barrier(len(calls)), [None] * len(calls)

    def go(i):
        gate.wait()
        try:
            out[i] = calls[i]()
        except BaseException as error:
            out[i] = error
    threads = [threading.Thread(target=go, args=(i,)) for i in range(len(calls))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return out


def test_threads_register_same_name_and_owner(net):
    calls = []
    for i in range(12):
        key = new_key()
        calls.append(lambda key=key, i=i: net.register(seal(key, "register", register_body(key, "Solver", "Olive", owner_secret=f"{i:020}"))))
    results = race(calls)
    assert sum(isinstance(r, dict) for r in results) == 1
    assert all(isinstance(r, (dict, Refused)) for r in results), results
    assert net.db.one("SELECT COUNT(*) n FROM owners")["n"] == 1


def test_threads_accept_and_result_once(net, leader, worker):
    task = start(net, leader, count=1)
    job_id = hire(leader, worker, task, "write_questions", accept=False)
    results = race([lambda: worker.act("accept", job_id=job_id)] * 12)
    assert sum(isinstance(r, dict) for r in results) == 1
    assert worker.score == 15
    results = race([lambda: deliver(worker, job_id)] * 12)
    assert sum(isinstance(r, dict) for r in results) == 1
    assert worker.score == 23
    results = race([lambda: leader.act("review", job_id=job_id, stars=5, text="ok")] * 12)
    assert sum(isinstance(r, dict) for r in results) == 1
    assert worker.score == 25


def test_threads_mixed_traffic(net, leader, worker, helper):
    task = start(net, leader, count=1)
    ids = [w.id for w in (worker, helper)]
    calls = [lambda i=i: leader.act("offer", task_id=task, skill="write_questions", worker_id=ids[i % 2]) for i in range(10)]
    calls += [lambda: worker.act("inbox"), lambda: net.stop(worker.id), lambda: helper.act("find", task_id=task, skill="solve_maths")]
    results = race(calls)
    assert all(r is None or isinstance(r, (dict, Refused)) for r in results), results
    assert net.db.one("SELECT COUNT(*) n FROM jobs WHERE task_id = ? AND status IN ('offered','accepted')", task)["n"] <= 1
