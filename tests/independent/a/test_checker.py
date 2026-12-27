import time
from fractions import Fraction as F

import pytest

from network import checker
from network.checker import BadMaths, calculate


@pytest.mark.parametrize("text,value", [
    ("3 - 2 1/2", F(1, 2)), ("2 1/2", F(5, 2)), ("-2 1/2", F(-5, 2)), ("2 1/2 * 2", 5), ("6 / 1 1/2", 4), ("2 1/2 - 1 1/4", F(5, 4)),
    ("(1 1/2) * (2 2/3)", 4), ("0.1 + 0.2", F(3, 10)), ("1/4+3/8", F(5, 8)), ("3 × 4 ÷ 2 − 1", 5), ("2 - 3 - 4", -5), ("8/4/2", 1),
    ("2*(3+4)", 14), ("3.50", F(7, 2)), ("--3", 3), ("9" * 100, int("9" * 100)), ("2  1/2", F(5, 2)), ("12 10/20", F(25, 2))])
def test_right_values(text, value):
    assert calculate(text) == value


@pytest.mark.parametrize("text", [
    "", " ", None, True, 5, 5.0, [], {}, b"1", "1/0", "1/(2-2)", "2**9", "9**9**9", "7//2", "7%2", "1e5", "0x10", "1_000", "1j", "()", "(1,2)", "5(3)",
    "...", "1.2.3", "1..2", "((1)", "1+", "*1", "__import__('os')", "a", "٣", "½", "²", "１+１", "1\n+1", "1;2", "1 2", "1 2 3/4", "05",
    "1/2 1/2", "3 1/2 1/2", "True", "1" * 101, "(" * 50 + "1" + ")" * 50, "#1"])
def test_rejected(text):
    with pytest.raises(BadMaths):
        calculate(text)


@pytest.mark.parametrize("text", ["(" * 49 + "1" + ")" * 49, "-" * 99 + "1", "1/" * 49 + "3", "9*" * 49 + "9", "1 " * 50, "1 1/1" * 20, "." * 100, "9" * 98 + ".9", "0." + "0" * 97 + "1"])
def test_slow_or_deep_inputs(text):
    began = time.perf_counter()
    try:
        calculate(text)
    except BadMaths:
        pass
    assert time.perf_counter() - began < 0.5


def test_long_question_text_is_fast():
    began = time.perf_counter()
    checker.check_questions([{"text": "1," * 199 + "1", "formula": "1+1", "answer": "2"}, {"text": " " * 60000 + "1", "formula": "1+1", "answer": "2"}], 2)
    assert time.perf_counter() - began < 1


@pytest.mark.parametrize("text", ["12345678901234567.5", "0.1234567890123456789", "9007199254740993.0"])
def test_decimals_are_exact(text):
    """The module promises exact fractions."""
    assert calculate(text) == F(text)


def problem(text, formula, answer):
    return checker.check_questions([{"text": text, "formula": formula, "answer": answer}], 1)[1]


@pytest.mark.parametrize("text,formula,answer", [
    ("Add 1/4 and 3/8.", "1/4 + 3/8", "5/8"), ("Take 2 1/2 from 3.", "3 - 2 1/2", "1/2"), ("What is 25% of 80?", "25/100 * 80", "20"),
    ("A town of 1,200 people gains 300.", "1200 + 300", "1500"), ("A pen costs 0.5 and a book 2.", "0.5 + 2", "2.5"),
    ("Ravi ate 3/8 of a cake. What is left?", "1 - 3/8", "5/8"), ("Share 7 cakes among 2.", "7 / 2", "3 1/2"),
    ("A pen costs 0.5 and a book 2.", ".5 + 2", "2.5"),
    ("A house costs 1,50,000 rupees and a car 50,000. Total?", "150000 + 50000", "200000")])
def test_correct_questions_accepted(text, formula, answer):
    assert problem(text, formula, answer) == []


@pytest.mark.parametrize("text,formula,answer", [
    ("Add 1/4 and 3/8.", "1/4 + 3/8", "4/12"), ("Add 1/4 and 3/8.", "1/4 + 3/9", "7/12"), ("Add 12 and 3.", "1 + 23", "24"), ("What is 5?", "5", "5"),
    ("What is 5?", "-5", "-5"), ("Take 5 from 7", "7 - 5", "2.0001"), ("Split 7 by 0", "7 / 0", "0"), ("How many of 80?", "25/100 * 80", "20")])
def test_wrong_questions_refused(text, formula, answer):
    assert problem(text, formula, answer)


def test_duplicates_and_count():
    q = {"text": "Add 1 and 2", "formula": "1 + 2", "answer": "3"}
    assert checker.check_questions([q, q | {"text": " add 1 AND 2 "}], 2)[1]
    assert checker.check_questions([q], 2)[1] and checker.check_questions([], 1)[1]


ITEMS = [{"no": 1, "answer": "5/8", "quiz_no": 1}, {"no": 2, "answer": "7/2", "quiz_no": None}]


def test_answers():
    assert checker.check_answers([{"no": 1, "answer": "0.625"}, {"no": 2, "answer": "3 1/2"}], ITEMS) == ([1], [], [])
    assert checker.check_answers([{"no": 1, "answer": "1"}, {"no": 2, "answer": "3.5"}], ITEMS) == ([], [1], [])
    assert checker.check_answers([{"no": 1, "answer": "5/8"}, {"no": 2, "answer": "3"}], ITEMS)[2]
    assert checker.check_answers([{"no": 1, "answer": "5/8"}], ITEMS)[2]
    assert checker.check_answers([{"no": True, "answer": "5/8"}, {"no": 2, "answer": "7/2"}], ITEMS)[2]


def steps(*equations, answer="5/8"):
    return checker.check_steps([{"no": 1, "steps": [{"note": "n", "equation": e} for e in equations]}], [{"no": 1, "answer": answer}])[1]


def test_steps():
    assert steps("1/4 = 2/8", "2/8 + 3/8 = 5/8") == []
    assert steps("1/4 + 3/8 = 4/12")
    assert steps("1/4 = 2/8")
    assert steps("1/4 = 2/8 = 3/8", "5/8 = 10/16")
    assert steps("5/8 = 5/8") and steps("5/8") and steps() and steps("5/8 ==5/8")


@pytest.mark.parametrize("equation", ["(5/8) = 5/8", "5 / 8 = 5/8"])
def test_restating_the_answer_is_not_working(equation):
    """The checker refuses '5/8 = 5/8' as showing no working. The same thing in disguise shows none either."""
    assert steps(equation)


def test_pool():
    known = checker.KnownQuestions(7)
    for q in known.pick(8):
        assert problem(q["text"], q["formula"], q["answer"]) == [], q
    for q in checker.KnownQuestions().pick(200):
        assert problem(q["text"], q["formula"], q["answer"]) == [], q
