import json
import time

import pytest

from a_helpers import ALL, QUESTIONS, Member, deliver, good_work, hire, job, make_net, start
from network import discovery, trust
from network.config import Refused


def refused(call, *args, **kw):
    with pytest.raises(Refused) as caught:
        call(*args, **kw)
    return caught.value


def set_score(m, points):
    trust.change(m.net.db, m.id, points - m.score, "setup", "Test setup")


def test_good_work_and_review(net, leader, worker):
    task = start(net, leader, count=1)
    j = hire(leader, worker, task, "write_questions")
    assert worker.score == 15 and job(net, j)["stake"] == 5
    deliver(worker, j)
    assert worker.score == 23
    leader.act("review", job_id=j, stars=5, text="Good")
    assert worker.score == 25
    refused(leader.act, "review", job_id=j, stars=5, text="Again")
    assert worker.score == 25


def test_bad_work_costs_twenty(net, leader, worker):
    j = hire(leader, worker, start(net, leader, count=1), "write_questions")
    assert not worker.act("result", job_id=j, work=[QUESTIONS[0] | {"answer": "4/12"}])["ok"]
    assert worker.score == 0


@pytest.mark.parametrize("points,left", [(5, 0), (12, 0), (20, 0), (21, 1), (40, 20)])
def test_bad_work_never_below_zero(net, leader, worker, points, left):
    set_score(worker, points)
    j = hire(leader, worker, start(net, leader, count=1), "write_questions")
    worker.act("result", job_id=j, work="junk")
    assert worker.score == left


@pytest.mark.parametrize("how,expected", [("decline", 20), ("withdraw_offer", 20), ("give_up", 15), ("expire", 15), ("fail", 20),
                                          ("stop_leader", 20), ("stop_worker", 20), ("stop_all", 20), ("abandoned", 20), ("restart", 20)])
def test_stake_on_every_ending(net, leader, worker, how, expected, tmp_path):
    task = start(net, leader, count=1)
    j = hire(leader, worker, task, "write_questions", accept=how not in ("decline", "withdraw_offer"))
    if how == "decline": worker.act("decline", job_id=j, reason="no")
    if how == "withdraw_offer": leader.act("withdraw", job_id=j)
    if how == "give_up": worker.act("give_up", job_id=j, reason="hard")
    if how == "expire":
        refused(leader.act, "withdraw", job_id=j)
        net.db.run("UPDATE jobs SET time = time - 1000 WHERE id = ?", j)
        leader.act("withdraw", job_id=j)
    if how == "fail": leader.act("fail", task_id=task, reason="stop")
    if how == "stop_leader": net.stop(leader.id)
    if how == "stop_worker": net.stop(worker.id)
    if how == "stop_all": net.stop_all()
    if how == "abandoned":
        net.db.run("UPDATE agents SET last_seen = 0 WHERE id = ?", leader.id)
        net.end_abandoned_tasks()
    if how == "restart":
        net.db.connection.commit()
        make_net(tmp_path / "a.db").db.close()
    assert worker.score == expected
    assert job(net, j)["status"] not in ("offered", "accepted") and job(net, j)["stake"] == 0
    for action in ("accept", "result", "give_up"):
        with pytest.raises(Refused):
            worker.act(action, job_id=j, work=QUESTIONS[:1], reason="x")
    assert worker.score == expected


@pytest.mark.parametrize("end,w,h", [("done", 20, 23), ("bad", 20, 0), ("parent_gives_up", 15, 20), ("parent_expires", 15, 20), ("stop_parent", 20, 20), ("stop_leader", 20, 20), ("stop_helper", 15, 20)])
def test_stakes_with_a_helper(net, leader, worker, helper, end, w, h):
    task = start(net, leader, count=1)
    j = hire(leader, worker, task, "write_questions")
    k = hire(worker, helper, task, "write_questions")
    assert (worker.score, helper.score) == (15, 15)
    if end == "done": deliver(helper, k)
    if end == "bad":
        helper.act("result", job_id=k, work=[])
        deliver(worker, j)
        assert worker.score == 23
        w = 23
    if end == "parent_gives_up": worker.act("give_up", job_id=j, reason="x")
    if end == "parent_expires":
        net.db.run("UPDATE jobs SET time = time - 1000 WHERE id = ?", j)
        leader.act("withdraw", job_id=j)
    if end.startswith("stop_"): net.stop({"stop_parent": worker, "stop_leader": leader, "stop_helper": helper}[end].id)
    assert (worker.score, helper.score) == (w, h)


def test_helper_limits(net, leader, worker, helper):
    task = start(net, leader, count=1)
    hire(leader, worker, task, "write_questions")
    refused(worker.act, "offer", task_id=task, skill="solve_maths", worker_id=helper.id)
    refused(worker.act, "offer", task_id=task, skill="write_questions", worker_id=leader.id)
    hire(worker, helper, task, "write_questions")
    last = Member(net, "Fourth", "Owner X")
    refused(helper.act, "offer", task_id=task, skill="write_questions", worker_id=last.id)


def rounds(net, leader, worker, n, stars=5):
    for _ in range(n):
        task = start(net, leader, count=1)
        j = hire(leader, worker, task, "write_questions")
        deliver(worker, j)
        leader.act("review", job_id=j, stars=stars, text="x")
        leader.act("fail", task_id=task, reason="next")


def test_owner_daily_cap_includes_reviews(net, leader, worker):
    rounds(net, leader, worker, 3)
    assert worker.score == 25
    second = Member(net, "Leader Two", "OWNER l", owner_secret="secret-of-owner l-000000")
    rounds(net, second, worker, 1)
    assert worker.score == 25
    net.db.run("UPDATE reputation SET time = time - 86500")
    rounds(net, leader, worker, 1)
    assert worker.score == 30


def test_same_owner_earns_nothing(net, worker):
    boss = Member(net, "Boss", "owner w", owner_secret="secret-of-owner w-000000")
    rounds(net, boss, worker, 2)
    assert worker.score == 20


def test_same_owner_cannot_be_punished_or_paid_by_review(net, worker):
    boss = Member(net, "Boss", "owner w", owner_secret="secret-of-owner w-000000")
    rounds(net, boss, worker, 1, stars=1)
    assert worker.score == 20


def test_self_work_earns_nothing(net, leader):
    task = start(net, leader, count=1)
    j = leader.act("offer", task_id=task, skill="write_questions", worker_id=leader.id)["job_id"]
    deliver(leader, j)
    assert leader.score == 20


def test_owner_cannot_pay_itself_through_a_middleman(net, leader, worker):
    """Leader (owner L) -> Worker (owner W) -> Helper (owner L): the work is for the helper's own owner."""
    mate = Member(net, "Mate", "Owner L")
    task = start(net, leader, count=1)
    hire(leader, worker, task, "write_questions")
    deliver(mate, hire(worker, mate, task, "write_questions"))
    assert mate.score == 20


def test_fake_reviews_do_nothing(net, leader, worker, helper):
    task = start(net, leader, count=1)
    j = hire(leader, worker, task, "write_questions")
    deliver(worker, j)
    before = worker.score
    for stars in (1, 5):
        fake = Member(net, f"Fake {stars}x", f"Fake {stars}", tested=[])
        refused(fake.act, "review", job_id=j, stars=stars, text="x")
        assert not fake.row["can_review"]
    refused(worker.act, "review", job_id=j, stars=5, text="me")
    assert worker.score == before and not worker.row["can_review"]


def test_review_needs_finished_job(net, leader, worker):
    j = hire(leader, worker, start(net, leader, count=1), "write_questions")
    refused(leader.act, "review", job_id=j, stars=1, text="x")
    worker.act("give_up", job_id=j, reason="x")
    refused(leader.act, "review", job_id=j, stars=1, text="x")
    assert worker.score == 15


def test_test_reward_only_once_and_attempts(net):
    m = Member(net, "Newbie", "Nora")
    assert m.score == 20
    refused(m.act, "start_test", skill="write_questions")
    n = Member(net, "Failer", "Nora F", tested=[])
    for _ in range(3):
        n.act("result", job_id=n.act("start_test", skill="solve_maths")["job_id"], work=[])
    refused(n.act, "start_test", skill="solve_maths")
    assert n.score == 0


def test_parallel_tests_pass_once(net):
    m = Member(net, "Twice", "Tom", tested=[])
    jobs = [m.act("start_test", skill="solve_maths")["job_id"] for _ in range(2)]
    for j in jobs:
        try:
            deliver(m, j)
        except Refused:
            pass
    assert m.score == 20
    assert json.loads(m.row["verified"]) == ["solve_maths"]


def test_abandoned_test_does_not_block_an_agent_forever(net):
    """An agent crashes during its test, tries again and passes. It must be hireable."""
    m = Member(net, "Crashy", "Cara", tested=[])
    m.act("start_test", skill="solve_maths")
    m.pass_test("solve_maths")
    assert discovery.why_not(net.db, net.settings, m.row, "solve_maths") is None


def test_ranking_and_filters(net, leader, worker, helper):
    set_score(helper, 21)
    task = start(net, leader, count=1)
    names = lambda: [a["name"] for a in leader.act("find", task_id=task, skill="write_questions")["agents"]]
    assert names() == ["Helper", "Worker"]
    set_score(helper, 4)
    assert names() == ["Worker"]
    set_score(helper, 5)
    assert names() == ["Worker", "Helper"]
    net.stop(worker.id)
    assert names() == ["Helper"]
    net.resume(worker.id)
    net.db.run("UPDATE agents SET last_seen = 0 WHERE id = ?", worker.id)
    assert names() == ["Helper"]
    Member(net, "Shy", "Sam", allowed=[])
    Member(net, "Untested", "Uma", tested=["solve_maths"])
    assert names() == ["Helper"]


def test_zero_point_agent_cannot_work_or_hire(net, leader, worker):
    task = start(net, leader, count=1)
    j = hire(leader, worker, task, "write_questions", accept=False)
    set_score(worker, 4)
    refused(worker.act, "accept", job_id=j)
    set_score(worker, 19)
    refused(net.start_task, "goal", worker.id)


# ---- Can an unsolved question be marked as checked? ---------------------------------------------------------

NEW = {"text": "Totally different: 9 boxes of 9 eggs. How many eggs?", "formula": "9 * 9", "answer": "81"}


def test_replaced_question_is_not_confirmed_by_the_old_answer(net, leader, worker, helper):
    task = start(net, leader, count=1)
    writing = hire(leader, worker, task, "write_questions")
    deliver(worker, writing)
    solving = hire(leader, helper, task, "solve_maths")  # gets the OLD text
    old = good_work(net, solving)
    leader.act("question", job_id=writing, quiz_no=1, text="Please change it")
    worker.act("answer", job_id=writing, quiz_no=1, replacement=NEW)
    helper.act("result", job_id=solving, work=old)
    q = json.loads(net.db.one("SELECT questions FROM tasks WHERE id = ?", task)["questions"])[0]
    assert q["text"] == NEW["text"]
    assert q["status"] != "confirmed", "nobody ever solved the new text"


def test_leader_cannot_overwrite_finished_questions(net, leader, worker):
    task = start(net, leader, count=1)
    mine = leader.act("offer", task_id=task, skill="write_questions", worker_id=leader.id)["job_id"]
    # Updated after the report: a second writer can no longer be hired while the first job is open.
    with pytest.raises(Refused, match="current job"):
        hire(leader, worker, task, "write_questions")
    leader.act("give_up", job_id=mine, reason="Hire someone instead")
    deliver(worker, hire(leader, worker, task, "write_questions"))
    with pytest.raises(Refused):
        leader.act("result", job_id=mine, work=[NEW])


def test_solver_cannot_learn_which_questions_are_controls(net, leader, worker, helper):
    """Two questions are allowed and there are two controls. Asking must not reveal them."""
    task = start(net, leader, count=1)
    deliver(worker, hire(leader, worker, task, "write_questions"))
    solving = hire(leader, helper, task, "solve_maths")
    truth = {i["no"]: i["quiz_no"] is None for i in json.loads(job(net, solving)["secret"])}
    replies = {}
    for no in (1, 2):
        replies[no] = "clear" in helper.act("question", job_id=solving, no=no, text="Unclear?")
    assert replies != {no: truth[no] for no in replies}, "the reply gives away the known-answer questions"
