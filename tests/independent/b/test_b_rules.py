"""Job, task and message rules, attacked with raw signed messages."""
import json
import time

import pytest
from b_helpers import ALL, EASY, QUIZ, Raw, why

from network.config import MAX_HIRES


@pytest.fixture
def raw(tmp_path):
    raw = Raw(tmp_path)
    yield raw
    raw.db.close()


@pytest.fixture
def team(raw):
    return raw.member("Lea", "explain_steps"), raw.member("Wri", "write_questions"), raw.member("Sol", "solve_maths")


def score_is_sum(raw, *members):
    for m in members:
        total = sum(r["change"] for r in raw.db.all("SELECT change FROM reputation WHERE agent_id = ?", m.id))
        assert total == m.points >= 0


# ---- Taking a worker's stake

def test_hirer_cannot_take_stake_by_withdrawing_early(raw, team):
    lea, wri, _ = team
    task = raw.start(lea)
    job, _ = raw.hire(lea, task, "write_questions", wri)
    assert wri.points == 15
    assert why(lambda: lea.act("withdraw", job_id=job))
    lea.act("fail", task_id=task, reason="changed my mind")
    assert wri.points == 20 and raw.job(job)["status"] == "cancelled"
    score_is_sum(raw, *team)


def test_stop_returns_the_stake_once(raw, team):
    lea, wri, _ = team
    task = raw.start(lea)
    raw.hire(lea, task, "write_questions", wri)
    raw.net.stop(wri.id)
    raw.net.stop(lea.id)
    raw.net.resume(wri.id)
    assert wri.points == 20 and raw.task(task)["status"] == "stopped"


def test_silent_hirer_cannot_take_the_stake_of_a_waiting_solver(raw, team):
    """The hirer never answers the solver's question, waits for the deadline and withdraws."""
    lea, wri, sol = team
    raw.net.settings.job_timeout = 0.5
    task, _ = raw.written(lea, wri)
    job, _ = raw.hire(lea, task, "solve_maths", sol)
    real = next(s for s in json.loads(raw.job(job)["secret"]) if s["quiz_no"])
    sol.act("question", job_id=job, no=real["no"], text="Which way do you mean this?")
    time.sleep(0.7)
    why(lambda: lea.act("withdraw", job_id=job))
    assert sol.points + raw.job(job)["stake"] == 20, "the hirer caused the delay, but the solver lost its stake"


# ---- Judging, finishing and handing in

def test_leader_cannot_judge_or_finish_by_itself(raw, team):
    lea, wri, sol = team
    task = raw.start(lea)
    job, _ = raw.hire(lea, task, "write_questions", wri)
    for action in ("approve", "reject", "confirm", "accept", "decline", "result", "give_up"):
        assert why(lambda: lea.act(action, job_id=job, task_id=task, reason="x", work=EASY)), action
    assert why(lambda: lea.act("finish", task_id=task))
    wri.act("result", job_id=job, work=EASY)
    assert why(lambda: lea.act("finish", task_id=task)), "finished without solving"
    raw.do(lea, task, "solve_maths", sol)
    assert why(lambda: lea.act("finish", task_id=task)), "finished without explaining"
    assert why(lambda: wri.act("finish", task_id=task))
    assert why(lambda: wri.act("fail", task_id=task, reason="x"))


def test_result_twice_and_other_peoples_jobs(raw, team):
    lea, wri, sol = team
    task = raw.start(lea)
    job, _ = raw.hire(lea, task, "write_questions", wri, accept=False)
    for action in ("accept", "decline", "give_up", "result"):
        assert why(lambda: sol.act(action, job_id=job, reason="x", work=EASY)), action
    assert why(lambda: wri.act("result", job_id=job, work=EASY)), "result before accepting"
    wri.act("accept", job_id=job)
    assert why(lambda: wri.act("accept", job_id=job))
    wri.act("result", job_id=job, work=EASY)
    points = wri.points
    assert why(lambda: wri.act("result", job_id=job, work=EASY))
    assert wri.points == points == 23


def test_bad_work_costs_everything_and_leaves_no_trace_in_the_quiz(raw, team):
    lea, wri, _ = team
    task = raw.start(lea)
    job, _ = raw.hire(lea, task, "write_questions", wri)
    assert not wri.act("result", job_id=job, work=[EASY[0] | {"answer": "1"}, *EASY[1:]])["ok"]
    assert wri.points == 0 and raw.questions(task) == []
    assert why(lambda: lea.act("offer", task_id=task, skill="write_questions", worker_id=wri.id))


def test_reviews_only_by_the_hirer_once_and_never_for_yourself(raw, team):
    lea, wri, sol = team
    task, job = raw.written(lea, wri)
    lea.act("review", job_id=job, stars=5, text="good")
    assert wri.points == 25
    assert why(lambda: lea.act("review", job_id=job, stars=5, text="good"))
    assert why(lambda: wri.act("review", job_id=job, stars=5, text="me"))
    assert why(lambda: sol.act("review", job_id=job, stars=1, text="bad"))
    assert wri.points == 25


# ---- Questions and answers

def test_questions_and_answers_only_between_the_two_sides(raw, team):
    lea, wri, sol = team
    task, wjob = raw.written(lea, wri)
    sjob, _ = raw.hire(lea, task, "solve_maths", sol)
    real = next(s for s in json.loads(raw.job(sjob)["secret"]) if s["quiz_no"])
    n = real["quiz_no"]
    new = {"text": "Add 100 and 7. What is it?", "formula": "100 + 7", "answer": "107"}
    assert why(lambda: wri.act("answer", job_id=wjob, quiz_no=n, replacement=new)), "answer before any question"
    sol.act("question", job_id=sjob, no=real["no"], text="?")
    assert why(lambda: sol.act("answer", job_id=sjob, quiz_no=n)), "solver answered itself"
    assert why(lambda: wri.act("answer", job_id=sjob, quiz_no=n))
    assert why(lambda: sol.act("question", job_id=wjob, quiz_no=n, text="?"))
    lea.act("question", job_id=wjob, quiz_no=n, text="unclear")
    assert why(lambda: sol.act("answer", job_id=wjob, quiz_no=n, replacement=new))
    wri.act("answer", job_id=wjob, quiz_no=n, replacement=new)
    assert why(lambda: wri.act("answer", job_id=wjob, quiz_no=n, replacement=EASY[0])), "answered twice"
    reply = lea.act("answer", job_id=sjob, quiz_no=n)
    assert reply["text"] == new["text"] and "answer" not in reply


def test_inbox_only_gives_your_own_messages(raw, team):
    lea, wri, sol = team
    task = raw.start(lea)
    job, _ = raw.hire(lea, task, "write_questions", wri, accept=False)
    assert sol.act("inbox", agent_id=wri.id, receiver_id=wri.id)["messages"] == []
    assert [m["type"] for m in wri.inbox()] == ["OFFER"]


def test_confirmed_question_cannot_change(raw, team):
    lea, wri, sol = team
    task, wjob = raw.written(lea, wri)
    lea.act("question", job_id=wjob, quiz_no=1, text="unclear")
    raw.do(lea, task, "solve_maths", sol)
    before = raw.questions(task)
    assert why(lambda: wri.act("answer", job_id=wjob, quiz_no=1, replacement={"text": "Take 5 from 9", "formula": "9 - 5", "answer": "4"}))
    assert why(lambda: lea.act("question", job_id=wjob, quiz_no=1, text="x"))
    assert why(lambda: lea.act("drop_question", task_id=task, quiz_no=1))
    assert raw.questions(task) == before


def test_question_changed_while_being_solved_is_not_confirmed(raw, team):
    """Leader and writer swap a question while the solver works on the old text."""
    lea, wri, sol = team
    task, wjob = raw.written(lea, wri)
    sjob, payload = raw.hire(lea, task, "solve_maths", sol)
    lea.act("question", job_id=wjob, quiz_no=1, text="please change")
    new = {"text": "7 blue 3 what?", "formula": "7 * 3", "answer": "21"}
    wri.act("answer", job_id=wjob, quiz_no=1, replacement=new)
    assert sol.act("result", job_id=sjob, work=raw.right_work(sjob))["ok"]
    assert new["text"] not in [q["text"] for q in payload["questions"]]
    question = raw.questions(task)[0]
    assert question["text"] == new["text"]
    assert question["status"] != "confirmed", "a question no solver ever saw counts as solved and checked"


def test_answering_a_dropped_question_twice_is_refused_cleanly(raw, team):
    from network.identity import seal
    lea, wri, sol = team
    task, _ = raw.written(lea, wri)
    sjob, _ = raw.hire(lea, task, "solve_maths", sol)
    real = next(s for s in json.loads(raw.job(sjob)["secret"]) if s["quiz_no"])
    for _ in range(2):
        sol.act("question", job_id=sjob, no=real["no"], text="?")
    lea.act("drop_question", task_id=task, quiz_no=real["quiz_no"])
    codes = [raw.web.post("/api/act", json=seal(lea.key, "answer", {"job_id": sjob, "quiz_no": real["quiz_no"]})).status_code for _ in range(2)]
    assert codes[0] == 200 and codes[1] < 500, codes


# ---- Hiring limits

def test_self_hire_and_loops_and_long_chains(raw, team):
    lea, wri, sol = team
    helpers = [raw.member(f"Helper {w}", "solve_maths") for w in ("Aa", "Bb", "Cc")]
    task, _ = raw.written(lea, wri)
    assert why(lambda: lea.act("offer", task_id=task, skill="solve_maths", worker_id=lea.id)), "took a job without the skill"
    assert why(lambda: sol.act("offer", task_id=task, skill="solve_maths", worker_id=helpers[0].id)), "outsider hired"
    raw.hire(lea, task, "solve_maths", sol)
    offer = lambda who, to, skill="solve_maths": why(lambda: who.act("offer", task_id=task, skill=skill, worker_id=to.id))
    assert offer(sol, sol) and offer(sol, lea) and offer(sol, wri, "write_questions")
    raw.hire(sol, task, "solve_maths", helpers[0])
    assert offer(sol, helpers[1]), "two helpers at once"
    assert offer(helpers[0], sol) and offer(helpers[0], lea), "loop"
    assert offer(helpers[0], helpers[1]), "fourth level"


def test_helper_result_settles_the_middle_job_without_points(raw, team):
    lea, wri, sol = team
    helper = raw.member("Helper", "solve_maths")
    task, _ = raw.written(lea, wri)
    job, _ = raw.hire(lea, task, "solve_maths", sol)
    hjob, _ = raw.hire(sol, task, "solve_maths", helper)
    assert why(lambda: sol.act("result", job_id=job, work=raw.right_work(job)))
    helper.act("result", job_id=hjob, work=raw.right_work(hjob))
    assert raw.job(job)["status"] == "helped" and sol.points == 20 and helper.points == 23
    assert [m["job_id"] for m in lea.inbox("RESULT")][-1] == job
    assert why(lambda: lea.act("review", job_id=job, stars=5, text="x"))
    assert why(lambda: sol.act("result", job_id=job, work=[]))
    assert raw.db.one("SELECT can_review FROM agents WHERE id = ?", lea.id)["can_review"]


def test_ending_the_middle_job_frees_the_helper(raw, team):
    lea, wri, sol = team
    helper = raw.member("Helper", "solve_maths")
    task, _ = raw.written(lea, wri)
    job, _ = raw.hire(lea, task, "solve_maths", sol)
    hjob, _ = raw.hire(sol, task, "solve_maths", helper)
    sol.act("give_up", job_id=job, reason="no")
    assert raw.job(hjob)["status"] == "cancelled" and helper.points == 20 and sol.points == 15


def test_at_most_five_hires(raw, team):
    lea, *_ = team
    writers = [raw.member(f"Pen {w}", "write_questions") for w in ("Aa", "Bb", "Cc", "Dd", "Ee", "Ff")]
    task = raw.start(lea)
    for w in writers[:MAX_HIRES]:
        job, _ = raw.hire(lea, task, "write_questions", w)
        w.act("give_up", job_id=job, reason="no")
    reason = why(lambda: lea.act("offer", task_id=task, skill="write_questions", worker_id=writers[5].id))
    assert reason and "5 hires" in reason


def test_leader_cannot_give_itself_the_same_job_many_times(raw):
    """Self jobs skip the open-job and hire limits, so a leader can hold many copies of one job."""
    boss, wri = raw.member("Boss", "solve_maths"), raw.member("Wri", "write_questions")
    task, _ = raw.written(boss, wri, skills=ALL[:2])
    boss.act("offer", task_id=task, skill="solve_maths", worker_id=boss.id)
    assert why(lambda: boss.act("offer", task_id=task, skill="solve_maths", worker_id=boss.id)), "a second open copy was given"


def test_unfinished_entry_test_does_not_block_an_agent_forever(raw):
    """It passed one test and left another unanswered, for example because its AI could not do it."""
    lea, both = raw.member("Lea", "explain_steps"), raw.member("Both", "write_questions", "explain_steps", test=False)
    job = both.act("start_test", skill="write_questions")["job_id"]
    both.act("result", job_id=job, work=raw.right_work(job))
    both.act("start_test", skill="explain_steps")
    raw.db.run("UPDATE jobs SET time = time - 100000 WHERE worker_id = ?", both.id)  # Long ago.
    task = raw.start(lea)
    found = [a["name"] for a in lea.act("find", task_id=task, skill="write_questions")["agents"]]
    assert found == ["Both"], "still counted as busy because of an old test"


def test_repeated_low_reviews_from_one_owner_are_limited(raw, team):
    """Not a stated rule for losses: see the report. This documents what holds today: 2 points per finished job."""
    lea, wri, _ = team
    history = []
    for _ in range(4):
        task, job = raw.written(lea, wri)
        lea.act("review", job_id=job, stars=1, text="bad")
        lea.act("fail", task_id=task, reason="x")
        history.append(wri.points)
    assert all(b - a >= -2 for a, b in zip([20, *history], history)), history
    print("points of an honest writer after each 1-star job:", history)
