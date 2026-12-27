"""The three skills. Honest agents check their own work before handing it in."""
from typing import Callable

from network import checker

from .ai import Ai, CannotDo

# ask(question, words) asks about an unclear question. It returns the text to use, or None if the question was dropped.
Ask = Callable[[dict, str], str | None]


def write_questions(ai: Ai, payload: dict, ask: Ask) -> list[dict]:
    mistakes = ""
    for _ in range(2):
        work = ai.write(payload["topic"], payload["grade"], payload["count"], mistakes)
        _, problems = checker.check_questions(work, payload["count"])
        if not problems:
            return work
        mistakes = "; ".join(problems)
    raise CannotDo(f"could not write correct questions: {mistakes}"[:280])


def solve_maths(ai: Ai, payload: dict, ask: Ask) -> list[dict]:
    answers = []
    for question, found in zip(payload["questions"], ai.solve(payload["questions"])):
        if found["unclear"].strip():
            text = ask(question, found["unclear"].strip()[:280])
            if text is None:
                continue
            if text != question["text"]:
                found = ai.solve([question | {"text": text}])[0]
        answers.append({"no": question["no"], "answer": found["answer"]})
    return answers


def explain_steps(ai: Ai, payload: dict, ask: Ask) -> list[dict]:
    questions = payload["questions"]
    work = _explain(ai, questions)
    wrong = [q for q in questions if checker.check_steps([work[q["no"]]], [q])[1]]
    if wrong:
        work |= _explain(ai, wrong)
        _, problems = checker.check_steps(list(work.values()), questions)
        if problems:
            raise CannotDo(f"could not explain correctly: {problems[0]}"[:280])
    return list(work.values())


def _explain(ai: Ai, questions: list[dict]) -> dict[int, dict]:
    """AI likes to finish with a step such as 38 = 38. Leave those out."""
    return {e["no"]: e | {"steps": [s for s in e["steps"] if not checker.only_repeats(s["equation"])]} for e in ai.explain(questions)}


SKILLS = {"write_questions": write_questions, "solve_maths": solve_maths, "explain_steps": explain_steps}
