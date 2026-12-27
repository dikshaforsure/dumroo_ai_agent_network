"""Checks the agents' maths with exact fractions. No AI and no eval."""
import ast
import operator
import random
import re
from fractions import Fraction

OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
SYMBOLS = str.maketrans({"×": "*", "÷": "/", "−": "-", "–": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " "})


class BadMaths(ValueError):
    pass


def calculate(formula) -> Fraction:
    """Work out a formula made only of numbers, brackets and + - * /."""
    if not isinstance(formula, str) or not formula.strip() or len(formula) > 100:
        raise BadMaths("not a short formula")
    text = _without_commas(formula.translate(SYMBOLS).strip())
    if not re.fullmatch(r"[0-9+\-*/(). ]+", text):
        raise BadMaths(f"'{formula}' has something other than numbers and + - * /")
    text = re.sub(r"(?<![\d./])(\d+) +(\d+/\d+)(?![\d./])", r"(\1 + \2)", text)  # 2 1/2 means 2 + 1/2
    text = re.sub(r"\d+\.\d*|\.\d+", lambda decimal: f"({Fraction(decimal[0].rstrip('.'))})", text)  # 0.1 is exactly 1/10
    try:
        return _value(ast.parse(text, mode="eval").body)
    except ZeroDivisionError:
        raise BadMaths(f"'{formula}' divides by zero") from None
    except (SyntaxError, RecursionError, MemoryError):
        raise BadMaths(f"'{formula}' is not a valid formula") from None


def _value(node) -> Fraction:
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return Fraction(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        return OPERATORS[type(node.op)](_value(node.left), _value(node.right))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_value(node.operand)
    raise BadMaths("only + - * / are allowed")


def _without_commas(text: str) -> str:
    """1,200 and 1,50,000 are single numbers."""
    return re.sub(r"(?<=\d),(?=\d{2,3}(?!\d))", "", text)


def _numbers(text: str) -> set[Fraction]:
    return {Fraction(n) for n in re.findall(r"\d+(?:\.\d+)?|\.\d+", _without_commas(text))}


def _is_text(value, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= limit


def check_questions(work, count: int) -> tuple[list[dict], list[str]]:
    """Check written questions. Returns the clean questions and a list of problems."""
    if not isinstance(work, list) or len(work) != count:
        return [], [f"Expected {count} questions"]
    clean, problems = [], []
    for no, item in enumerate(work, 1):
        problem = _question_problem(item)
        if problem:
            problems.append(f"Question {no}: {problem}")
        else:
            clean.append({"text": item["text"].strip(), "formula": item["formula"], "answer": str(calculate(item["answer"]))})
    if len({q["text"].lower() for q in clean}) != len(clean):
        problems.append("Two questions are the same")
    return clean, problems


def _question_problem(item) -> str | None:
    if not isinstance(item, dict) or not _is_text(item.get("text"), 400):
        return "the question text is missing or too long"
    try:
        right, given = calculate(item.get("formula")), calculate(item.get("answer"))
    except BadMaths as error:
        return str(error)
    if right != given:
        return f"{item['formula']} is {right}, not {item['answer']}"
    if not re.search(r"[+\-*/×÷−]", item["formula"].strip().lstrip("-")):
        return "the formula has nothing to work out"
    # 1 often means "the whole" and 100 often comes from a percentage, so neither has to be written out.
    implied = {Fraction(1)} | ({Fraction(100)} if re.search(r"%|per\s*cent", item["text"], re.I) else set())
    missing = _numbers(item["formula"]) - _numbers(item["text"]) - implied
    if missing:
        return f"the question never mentions {', '.join(str(n) for n in sorted(missing))}"
    return None


def check_answers(work, items: list[dict]) -> tuple[list[int], list[int], list[str]]:
    """Compare a solver's answers with the key.

    `items` have a number, the right answer and `quiz_no`, which is None for a known-answer control question.
    A wrong control means bad solving. A wrong quiz answer with every control right means an unclear question.
    """
    given = {}
    if not isinstance(work, list):
        return [], [], ["Expected a list of answers"]
    for entry in work:
        if isinstance(entry, dict) and type(entry.get("no")) is int:
            given[entry["no"]] = entry.get("answer")
    agreed, disagreed, problems = [], [], []
    for item in items:
        try:
            right = calculate(given.get(item["no"])) == Fraction(item["answer"])
        except BadMaths:
            problems.append(f"Answer {item['no']} is missing or is not a number")
            continue
        if item["quiz_no"] is None and not right:
            problems.append(f"Answer {item['no']} is wrong, and the network knows the right one")
        elif item["quiz_no"] is not None:
            (agreed if right else disagreed).append(item["quiz_no"])
    return agreed, disagreed, problems


def check_steps(work, questions: list[dict]) -> tuple[dict[int, list], list[str]]:
    """Every equation must be true, and the last one must reach the answer."""
    given = {}
    if isinstance(work, list):
        for entry in work:
            if isinstance(entry, dict) and type(entry.get("no")) is int:
                given[entry["no"]] = entry.get("steps")
    clean, problems = {}, []
    for question in questions:
        no = question["no"]
        try:
            clean[no] = _check_explanation(given.get(no), Fraction(question["answer"]))
        except BadMaths as error:
            problems.append(f"Explanation {no}: {error}")
    return clean, problems


def only_repeats(equation: str) -> bool:
    """38 = 38 or (5/8) = 5/8 is true, but explains nothing."""
    return len({re.sub(r"[\s()]", "", side) for side in equation.split("=")}) == 1


def _check_explanation(steps, answer: Fraction) -> list[dict]:
    if not isinstance(steps, list) or not 1 <= len(steps) <= 8:
        raise BadMaths("needs 1 to 8 steps")
    clean, last = [], None
    for step in steps:
        if not isinstance(step, dict) or not _is_text(step.get("note"), 200) or not _is_text(step.get("equation"), 200):
            raise BadMaths("each step needs a short note and an equation")
        sides = [side.strip() for side in step["equation"].split("=")]
        if len(sides) < 2 or only_repeats(step["equation"]):
            raise BadMaths(f"'{step['equation']}' shows no working")
        values = [calculate(side) for side in sides]
        if len(set(values)) != 1:
            raise BadMaths(f"'{step['equation']}' is not true")
        last = values[-1]
        clean.append({"note": step["note"].strip(), "equation": step["equation"].strip()})
    if last != answer:
        raise BadMaths(f"ends at {last}, but the answer is {answer}")
    return clean


class KnownQuestions:
    """Questions with answers the network already knows, for entry tests and for checking solvers.

    Live, the numbers are new every time. Replay has a fixed pool, because only those have saved AI answers.
    """

    def __init__(self, seed: int | None = None):
        self.random = random.SystemRandom()
        self.pool = self._make_pool(random.Random(seed), 8) if seed is not None else None

    def pick(self, count: int) -> list[dict]:
        return self.random.sample(self.pool or self._make_pool(self.random, count), count)

    @staticmethod
    def _make_pool(rng, count: int) -> list[dict]:
        pool = {}
        while len(pool) < count:
            a, b, c = rng.randint(2, 9), rng.randint(3, 9), rng.randint(2, 9)
            text, formula = rng.choice([
                (f"A box holds {a * b} pencils. {a} equal boxes are filled. How many pencils are there in total?", f"{a * b} * {a}"),
                (f"Asha walks {a}/{a + b} km, then {c}/{a + b} km more. How far does Asha walk in total, in km?", f"{a}/{a + b} + {c}/{a + b}"),
                (f"A tank has {a * 10 + b} litres of water. {b + c} litres are used. How many litres are left?", f"{a * 10 + b} - {b + c}"),
                (f"{a * b * c} sweets are shared equally among {b} children. How many sweets does each child get?", f"{a * b * c} / {b}"),
            ])
            pool[text] = {"text": text, "formula": formula, "answer": str(calculate(formula))}
        return list(pool.values())
