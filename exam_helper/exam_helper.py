"""Exam helper: a teacher's own agent. It is not part of the network and only knows its address.

python exam_helper/exam_helper.py "Make a 4-question Grade 6 quiz on fractions"
python exam_helper/exam_helper.py --quiz exam_helper/sample/test.pdf --answers exam_helper/sample/answers.xlsx
Its AI needs a key in GROQ_API_KEY, GEMINI_API_KEY or NVIDIA_API_KEY.

It is the same general agent as every other one (agent.py): its AI plans, searches and hires. It only has two extra tools
that work on the teacher's computer: asking the teacher something, and saving marks to Excel. Student names never leave this computer.
"""
import argparse
import re
import sys
import threading
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from agent import DATA, Agent, Refusal, make_agent, read_profile  # noqa: E402
from files import BadFile, read_answers, read_pdf, write_results  # noqa: E402
from llm import Llm  # noqa: E402

MARKING = """Mark this test for my class. For each student, the result gives the total, the numbers of the questions that are not right, and one
or two short, friendly sentences of feedback that fit these marks. My answer key can contain mistakes. The result names each question where the
key was changed, with the old and the new answer. An empty answer is wrong, and one that nobody can read counts as not right.

THE TEST, WITH MY KEY
{quiz}

THE ANSWERS, by question number. S1, S2 and so on are the students.
{answers}"""


# Only the agent gets this. The judge cannot see what happens on the teacher's computer, so it is not part of the goal.
STEPS = """
How you mark a test: first hire somebody to solve all questions, without my key in the brief. If a solution differs from the key, call
ask_teacher to ask which answer counts. Then hire somebody to mark every answer with the final key. Write the feedback yourself, and
mention only what the marks show. Call save_results, and call it again if you correct something later. Then finish."""


def _tool(name: str, about: str, **fields) -> dict:
    return {"type": "function", "function": {"name": name, "description": about, "parameters": {
        "type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}}}


def _list(**fields) -> dict:
    return {"type": "array", "items": {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}}


TEXT, NUMBER = {"type": "string"}, {"type": "integer"}
ASK = _tool("ask_teacher", "Ask your teacher to choose. Only for decisions that are really the teacher's",
            question=TEXT, choices={"type": "array", "items": TEXT, "description": "2-4 short choices"})
SAVE = _tool("save_results", "Save the finished marks as an Excel file for the teacher. It checks them and adds up the totals",
             questions=_list(no=NUMBER, text=TEXT, topic={"type": "string", "description": "1-3 words"}, teacher_key=TEXT | {"description": "Exactly what the teacher's key said at first, also if it was wrong"},
                             solved=TEXT | {"description": "What the hired agent worked out"}, final_answer=TEXT | {"description": "What counts for the marks"}),
             students=_list(code=TEXT, marks={"type": "array", "items": {"type": "string", "enum": ["right", "wrong", "unreadable"]},
                                              "description": "One for each question, in order"}, feedback=TEXT))


class ExamHelper(Agent):
    """The general agent, plus what it needs to report back to its teacher."""

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.result, self.ended, self.marking, self.saved = "", "", None, None
        self.for_teacher, self.instructions = {}, self.profile["instructions"]
        self.finished = threading.Event()

    def work_on(self, message: dict) -> dict:
        """The extra tools and steps are only for the teacher's own task, not for an entry test or somebody else's job."""
        mine = message["type"] == "TASK"
        self.own_tools = self.for_teacher if mine else {}
        self.profile = self.profile | {"instructions": self.instructions + (STEPS if mine and self.marking else "")}
        last = super().work_on(message)
        if message["type"] == "TASK":
            self.ended = last.get("reason", "")
            self.result = self.result if last.get("status") == "done" else ""
            self.finished.set()
        return last

    def do(self, name: str, arguments: dict) -> dict:
        if name == "finish":
            if self.marking and not self.saved:
                return {"refused": "Save the marks with save_results first"}
            self.result = str(arguments.get("result", ""))
        return super().do(name, arguments)

    def ask_teacher(self, question: str, choices: list[str]) -> dict:
        print(f"\n{question}")
        for number, choice in enumerate(choices, 1):
            print(f"  {number}. {choice}")
        while True:
            try:
                typed = input("Type the number of your choice: ").strip()
            except EOFError:
                return {"teacher": "The teacher is not here. Use the answer that was solved, and say so in the result"}
            if typed.isdigit() and 1 <= int(typed) <= len(choices):
                return {"teacher": choices[int(typed) - 1]}

    def save_results(self, questions: list[dict], students: list[dict]) -> dict:
        """The AI marks, but code checks that nothing is missing and does the adding up."""
        names, answers, out = self.marking
        numbers, codes = sorted(answers), [f"S{at}" for at in range(1, len(names) + 1)]
        if [q["no"] for q in questions] != numbers:
            return {"refused": f"Give all questions in this order: {numbers}"}
        if [s["code"] for s in students] != codes:
            return {"refused": f"Give all students in this order: {', '.join(codes)}"}
        plain = lambda text: re.sub(r"\s+", "", str(text)).lower()  # noqa: E731
        problems, sheets = [], []
        for at, student in enumerate(students):
            written = [answers[no][at] for no in numbers]
            if len(student["marks"]) != len(numbers):
                problems.append(f"{student['code']} needs {len(numbers)} marks")
                continue
            for q, text, mark in zip(questions, written, student["marks"]):
                if plain(text) == plain(q["final_answer"]) and mark != "right":
                    problems.append(f"{student['code']} question {q['no']}: '{text}' is exactly the final answer, but it is marked {mark}")
                if not text.strip() and mark == "right":
                    problems.append(f"{student['code']} question {q['no']} is empty, but it is marked right")
            right = [mark == "right" for mark in student["marks"]]
            sheets.append({"answers": written, "marks": student["marks"], "right": right, "total": sum(right), "comment": student["feedback"]})
        if problems:
            return {"refused": "; ".join(problems[:10])}
        self.saved = write_results(out, names, {"questions": questions, "sheets": sheets})
        not_right = {code: [no for no, right in zip(numbers, s["right"]) if not right] for code, s in zip(codes, sheets)}
        return {"saved": True, "marks": {code: f"{s['total']} of {len(numbers)}, not right: {not_right[code] or 'none'}" for code, s in zip(codes, sheets)},
                "next": "If a feedback sentence does not fit these marks, correct it and save again. Then finish"}


def give_goal(agent: ExamHelper, goal: str) -> None:
    """Wait until the agent has passed its entry test and nobody else is still taking one, then hand over the teacher's request."""
    for _ in range(600):
        state = agent.line.http.get("/api/state").json()
        if problem := agent.llm.problem() or state["ai"]:
            raise SystemExit(f"I cannot work now. {problem}.")
        everyone = {a["id"]: a for a in state["agents"]}
        me = everyone.get(agent.line.id)
        if me and me["points"] >= 20 and not me["busy"] and me["online"]:
            agent.line.send("/api/tasks", {"goal": goal, "leader_id": agent.line.id, "owner": agent.profile["owner"], "owner_secret": agent.owner_secret})
            return
        time.sleep(1)
    raise SystemExit("I could not pass the network's entry test in time.")


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("request", nargs="?", help="what the teacher needs, in plain words")
    options.add_argument("--quiz", type=Path, help="the test with its answer key, as a PDF")
    options.add_argument("--answers", type=Path, help="Excel file with Name, Q1, Q2 and so on")
    options.add_argument("--out", type=Path, default=Path("results.xlsx"), help="where to save the marks")
    options.add_argument("--network", default="http://127.0.0.1:8000")
    options.add_argument("--data", type=Path, default=DATA, help="folder for this agent's private key")
    args = options.parse_args()
    if bool(args.quiz) != bool(args.answers) or bool(args.request) == bool(args.quiz):
        options.error("Give either a request in quotes, or both --quiz and --answers")

    marking, goal = None, args.request
    try:
        if args.quiz:
            names, answers = read_answers(args.answers)
            marking = (names, answers, args.out)
            table = "\n".join(f"{no}. " + "  ".join(f"S{at}: {text or '(empty)'}" for at, text in enumerate(answers[no], 1)) for no in sorted(answers))
            goal = MARKING.format(quiz=read_pdf(args.quiz).strip().replace("\r\n", "\n"), answers=table)
            if len(goal) > 6000:
                raise BadFile("this class or test is too large for the free AI limits. Split it into smaller files")
            if any(len(name) > 3 and name.lower() in goal.lower() for name in names):
                raise BadFile("a student's name also appears in the test or the answers. Remove it there, so it does not leave this computer")
    except BadFile as problem:
        raise SystemExit(f"I cannot do this: {problem}.") from None

    agent = make_agent(read_profile(HERE / "profile.json"), args.network, Llm(), args.data, ExamHelper)
    agent.marking = marking
    agent.for_teacher = {"ask_teacher": (ASK, agent.ask_teacher)} | ({"save_results": (SAVE, agent.save_results)} if marking else {})
    try:
        agent.line.http.get("/api/guide").raise_for_status()
        agent.join()  # Here, so a refusal ends the program with its reason.
        threading.Thread(target=agent.live, daemon=True).start()
        give_goal(agent, goal)
        while not agent.finished.wait(1):
            if agent.quit.is_set():
                raise SystemExit("The network is gone.")
    except httpx.HTTPError:
        raise SystemExit(f"There is no network at {args.network}. Start it with python run.py --with-agents") from None
    except Refusal as refusal:
        raise SystemExit(f"The network refused: {refusal.reason}") from None
    agent.quit.set()
    if not agent.result:
        saved = f" The marks in {agent.saved} were not accepted, so check every one of them." if agent.saved else ""
        raise SystemExit(f"\nI could not finish this. {agent.ended}{saved}")
    print(f"\n{agent.result}\n\n{agent.ended}.")
    if agent.saved:
        print(f"Saved the marks in {agent.saved}. Please look through them before you give them to students.")


if __name__ == "__main__":
    main()
