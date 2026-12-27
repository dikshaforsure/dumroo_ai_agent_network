"""The maths checker: exact, and safe with hostile input."""
from fractions import Fraction

import pytest

from network.checker import BadMaths, KnownQuestions, calculate, check_answers, check_questions, check_steps


@pytest.mark.parametrize("formula, value", [
    ("1/4 + 3/8", "5/8"), ("2/3 * 24", "16"), ("0.1 + 0.2", "3/10"), ("(1 + 2) * 3", "9"),
    ("2 1/2 * 3", "15/2"), ("3 - 2 1/2", "1/2"), ("-3/4", "-3/4"), ("6 ÷ 4 × 2", "3")])
def test_calculates_exactly(formula, value):
    assert calculate(formula) == Fraction(value)


@pytest.mark.parametrize("formula", ["__import__('os')", "2 ** 9", "9 // 2", "1/0", "", "x + 1", "1 (2)", None, 5, "1" * 101])
def test_refuses_anything_else(formula):
    with pytest.raises(BadMaths):
        calculate(formula)


def question(text="Add 1/4 and 3/8.", formula="1/4 + 3/8", answer="5/8"):
    return {"text": text, "formula": formula, "answer": answer}


@pytest.mark.parametrize("bad", [question(answer="4/12"), question(text="Add them."), question(formula="5/8"), {}, None])
def test_bad_questions_are_caught(bad):
    assert check_questions([bad], 1)[1]


def test_good_question_passes():
    assert check_questions([question()], 1)[1] == []


def test_wrong_control_is_bad_work_but_a_disagreement_is_not():
    items = [{"no": 1, "answer": "5", "quiz_no": None}, {"no": 2, "answer": "7", "quiz_no": 1}]
    assert check_answers([{"no": 1, "answer": "4"}, {"no": 2, "answer": "7"}], items)[2]
    assert check_answers([{"no": 1, "answer": "5"}, {"no": 2, "answer": "8"}], items) == ([], [1], [])


@pytest.mark.parametrize("equation, fine", [("1/4 + 3/8 = 5/8", True), ("1/4 + 3/8 = 4/12", False), ("5/8 = 5/8", False), ("1/4 = 2/8", False)])
def test_explanations(equation, fine):
    work = [{"no": 1, "steps": [{"note": "Add", "equation": equation}]}]
    assert (check_steps(work, [{"no": 1, "answer": "5/8"}])[1] == []) is fine


def test_known_questions_are_correct():
    questions = KnownQuestions().pick(50)
    assert check_questions(questions, 50)[1] == []
