"""Record real Groq answers for replay mode. Needs GROQ_API_KEY and uses about 9 requests.

One question is replaced with a deliberately unclear one, so replay always shows a solver asking about it.
Nothing is saved unless every answer passes the same checks the network uses.

python record.py                  the network's agents, then the exam helper
python record.py --exam-helper    only the exam helper, about 3 requests
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from agents.ai import SAVED, Ai
from agents.skills import explain_steps, solve_maths, write_questions
from exam_helper.exam_helper import Brain
from network import checker
from network.config import REPLAY_SEED, Settings
from network.guide import guide

GOAL = "Make a 5-question Grade 6 quiz on fractions"
UNCLEAR = {"text": "Meena has a ribbon 3/4 m long and a piece of 1/3 m. How much ribbon is there, in m?", "formula": "3/4 - 1/3", "answer": "5/12"}


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        ai = Ai(live=True, record=True, folder=Path(folder))
        no_questions = lambda question, words: question["text"]
        plan = ai.plan(GOAL)
        write_questions(ai, {"topic": "fractions", "grade": 5, "count": 4}, no_questions)  # the writer's entry test
        size = {key: plan[key] for key in ("topic", "grade", "count")}
        quiz = write_questions(ai, size, no_questions)
        quiz[1] = UNCLEAR
        ai._save("write", {f"{size['topic'].lower()} | grade {size['grade']} | {size['count']}": quiz})

        first = ai.solve([{"no": no, "text": q["text"]} for no, q in enumerate(quiz, 1)])
        complaint = first[1]["unclear"] or "A solver got a different answer. Please make the wording clear."
        fixed = ai.fix(UNCLEAR["text"], complaint)
        problems = checker.check_questions([fixed], 1)[1]

        final = [quiz[0], fixed, *quiz[2:], *checker.KnownQuestions(REPLAY_SEED).pool]
        numbered = [{"no": no, "text": q["text"]} for no, q in enumerate(final, 1)]
        answers = solve_maths(ai, {"questions": numbered}, no_questions)
        key = [{"no": no, "answer": str(checker.calculate(q["answer"])), "quiz_no": None} for no, q in enumerate(final, 1)]
        problems += checker.check_answers(answers, key)[2]
        explain_steps(ai, {"questions": [{"no": k["no"], "text": q["text"], "answer": k["answer"]} for k, q in zip(key, final)]}, no_questions)
        if problems:
            raise SystemExit("Nothing was saved. Run it again. Problems: " + "; ".join(problems))
        shutil.copytree(folder, SAVED, dirs_exist_ok=True)
        print(f"Saved. Solver's question about the unclear one: {complaint}\nFixed to: {fixed['text']}")


def record_exam_helper() -> None:
    """Its thoughts about a quiz and about something the network cannot do, and its explanations."""
    brain = Brain(live=True, record=True)
    for request in (GOAL, "Write a poem about rain for my class"):
        print(f"{request}: {brain.think(request, guide(Settings('', '')))}")
    saved = {kind: json.loads((SAVED / f"{kind}.json").read_text(encoding="utf-8")) for kind in ("plan", "write", "fix")}
    plan = saved["plan"][GOAL]
    quiz = [saved["fix"].get(q["text"], q) for q in saved["write"][f"{plan['topic'].lower()} | grade {plan['grade']} | {plan['count']}"]]
    questions = [{"no": no, "text": q["text"], "answer": str(checker.calculate(q["answer"]))}
                 for no, q in enumerate(quiz + checker.KnownQuestions(REPLAY_SEED).pool, 1)]
    _, problems = checker.check_steps(brain.explain(questions), questions)
    print("Problems: " + "; ".join(problems) if problems else "The exam helper's answers are saved.")


if __name__ == "__main__":
    if "--exam-helper" not in sys.argv:
        main()
    record_exam_helper()
