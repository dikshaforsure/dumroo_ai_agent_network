"""Behaviour the PRD leaves open. These PASS and only record what happens today; they are not statements of correctness."""
import json

from a_helpers import Member, deliver, good_work, hire, job, make_net, start
from network import checker


def test_lazy_explanation_passes():
    q = [{"no": 1, "answer": "5/8"}]
    assert checker.check_steps([{"no": 1, "steps": [{"note": ".", "equation": "5/8 + 0 = 5/8"}]}], q)[1] == []


def test_solver_may_return_unworked_formula():
    assert checker.check_answers([{"no": 1, "answer": "1/4 + 3/8"}], [{"no": 1, "answer": "5/8", "quiz_no": None}])[2] == []


# Updated after the tester's report: "1,200" is now read as 1200.
def test_right_answer_as_json_number_or_with_unit_fails():
    item = [{"no": 1, "answer": "1200", "quiz_no": None}]
    assert checker.check_answers([{"no": 1, "answer": "1,200"}], item)[2] == []
    for answer in (1200, "+1200", "1200 km"):
        assert checker.check_answers([{"no": 1, "answer": answer}], item)[2]


# Updated after the report: "per cent" now counts as a percentage.
def test_per_cent_as_two_words_passes():
    assert checker.check_questions([{"text": "Find 25 per cent of 80", "formula": "25/100*80", "answer": "20"}], 1)[1] == []


# Updated after the report: disagreeing with most of the quiz now earns nothing.
def test_solver_not_paid_for_garbage_when_controls_right(net, leader, worker, helper):
    task = start(net, leader, count=2)
    deliver(worker, hire(leader, worker, task, "write_questions"))
    reply = deliver(helper, hire(leader, helper, task, "solve_maths"), wrong_quiz=True)
    assert reply["ok"] and sorted(reply["unclear"]) == [1, 2] and helper.score == 20


def test_live_controls_come_from_four_templates():
    starts = {q["text"].split()[0] for q in checker.KnownQuestions().pick(300)}
    assert {"Asha"} <= starts and all(q["text"].startswith("Asha walks") or "pencils" in q["text"] or "litres" in q["text"] or "sweets" in q["text"]
                                      for q in checker.KnownQuestions().pick(300))


def test_leader_loses_points_for_bad_work_on_its_own_job(net, leader):
    task = start(net, leader, count=1)
    j = leader.act("offer", task_id=task, skill="write_questions", worker_id=leader.id)["job_id"]
    leader.act("result", job_id=j, work=[])
    assert leader.score == 5


# Updated after the report: a mistyped id is refused without barring anyone.
def test_one_wrong_job_id_does_not_bar_an_honest_reviewer(net, leader, worker):
    import pytest
    from network.config import Refused
    with pytest.raises(Refused):
        leader.act("review", job_id="typo", stars=5, text="x")
    assert leader.row["can_review"]


def test_self_jobs_count_in_the_ranking_tie_break(net, leader, worker, helper):
    task = start(net, helper, count=1)
    deliver(helper, helper.act("offer", task_id=task, skill="write_questions", worker_id=helper.id)["job_id"])
    helper.act("fail", task_id=task, reason="x")
    task = start(net, leader, count=1)
    found = leader.act("find", task_id=task, skill="write_questions")["agents"]
    assert [a["name"] for a in found] == ["Helper", "Worker"] and found[0]["points"] == found[1]["points"] == 20
