"""R8: what can a solver learn before it hands in its answers?"""
import json
import re

import pytest
from b_helpers import ALL, Raw, why

# Answers that cannot turn up by chance.
RARE = [{"text": f"Add {4000 + n} and {3919 + 7 * n}. What do you get?", "formula": f"{4000 + n} + {3919 + 7 * n}", "answer": str(7919 + 8 * n)} for n in range(5)]
SECRETS = [q["answer"] for q in RARE] + [q["formula"] for q in RARE]
FIX = {"text": "Take 1111 from 9999. What is left?", "formula": "9999 - 1111", "answer": "8888"}


@pytest.fixture
def raw(tmp_path):
    raw = Raw(tmp_path)
    yield raw
    raw.db.close()


def public_pages(raw, task, *agents):
    paths = ["/api/state", f"/api/tasks/{task}", "/api/attacks", *(f"/api/agents/{a.id}" for a in agents)]
    return " ".join(raw.web.get(path).text for path in paths)


def leaks(text):
    # Whole values only: random ids and timestamps contain the same digits by chance.
    return [s for s in [*SECRETS, FIX["answer"], FIX["formula"]] if re.search(rf"(?<![0-9a-f.]){re.escape(s)}(?![0-9a-f])", text)]


def test_the_leak_check_itself_works():
    for secret in [*SECRETS, FIX["answer"], FIX["formula"]]:
        assert secret in leaks(f'{{"reason": "it is {secret}, not 3", "answer": "{secret}"}}')
    assert leaks('{"time": 1798388888.12, "id": "ab8888cd"}') == []


@pytest.mark.parametrize("solver_leads", [False, True])
def test_solver_never_sees_an_answer_before_submitting(raw, solver_leads):
    lea, wri, sol = raw.member("Lea", "explain_steps"), raw.member("Wri", "write_questions"), raw.member("Sol", "solve_maths")
    boss = sol if solver_leads else lea
    seen = []
    task = raw.start(boss)
    raw_job = raw.do(boss, task, "write_questions", wri, RARE)
    seen.append(boss.act("inbox") if solver_leads else sol.act("inbox"))
    if solver_leads:
        offer = sol.act("offer", task_id=task, skill="solve_maths", worker_id=sol.id)
        job, payload = offer["job_id"], offer["payload"]
    else:
        job, payload = raw.hire(lea, task, "solve_maths", sol)
    seen.append(payload)
    real = [s for s in json.loads(raw.job(job)["secret"]) if s["quiz_no"]]
    seen.append(sol.act("question", job_id=job, no=real[0]["no"], text="Which?"))
    asked = boss.act("question", job_id=raw_job, quiz_no=real[0]["quiz_no"], text="Which?")
    wri.act("answer", job_id=raw_job, quiz_no=real[0]["quiz_no"], replacement=FIX)
    seen += [asked, boss.act("inbox")] if solver_leads else []
    reply = boss.act("answer", job_id=job, quiz_no=real[0]["quiz_no"])
    seen += [reply if solver_leads else sol.act("inbox")]
    seen.append(why(lambda: sol.act("offer", task_id=task, skill="explain_steps", worker_id=lea.id)))
    if solver_leads:
        seen.append(sol.act("progress", task_id=task))
    for name in ("find", "progress", "finish", "plan", "answer", "accept"):
        seen.append(why(lambda: seen.append(sol.act(name, task_id=task, job_id=job, skill="solve_maths", quiz_no=2)) if name != "finish" else sol.act(name, task_id=task)))
    assert leaks(json.dumps(seen)) == []
    page = public_pages(raw, task, lea, wri, sol)
    assert leaks(page) == []
    assert not [q["text"] for q in [*RARE, FIX] if q["text"] in page], "question text is public while the task runs"
    assert raw.task(task)["status"] == "running" and raw.job(job)["status"] == "accepted"


def test_rejected_writing_does_not_publish_answers_while_the_task_runs(raw):
    """One wrong answer makes the network print the right one. The next writer may write the same question (always so in replay)."""
    lea, bad, wri, sol = raw.member("Lea", "explain_steps"), raw.member("Bad", "write_questions"), raw.member("Wri", "write_questions"), raw.member("Sol", "solve_maths")
    task = raw.start(lea)
    job, _ = raw.hire(lea, task, "write_questions", bad)
    bad.act("result", job_id=job, work=[RARE[0] | {"answer": "3"}, *RARE[1:]])
    raw.do(lea, task, "write_questions", wri, RARE)
    raw.hire(lea, task, "solve_maths", sol)
    assert leaks(public_pages(raw, task, bad)) == []


def test_solver_who_leads_is_not_told_answers_when_a_writer_fails(raw):
    sol, bad = raw.member("Sol", "solve_maths"), raw.member("Bad", "write_questions")
    task = raw.start(sol, skills=ALL[:2])
    job, _ = raw.hire(sol, task, "write_questions", bad)
    bad.act("result", job_id=job, work=[RARE[0] | {"answer": "3"}, *RARE[1:]])
    assert leaks(json.dumps(sol.act("inbox"))) == []


def test_the_author_of_a_quiz_cannot_also_solve_it_when_hired(raw):
    """An agent with both skills wrote the questions, so it holds the answer key."""
    lea, both = raw.member("Lea", "explain_steps"), raw.member("Both", "write_questions", "solve_maths")
    task, _ = raw.written(lea, both)
    assert both.id not in [a["id"] for a in lea.act("find", task_id=task, skill="solve_maths")["agents"]], "the author is offered as solver"


def test_the_author_of_a_quiz_cannot_also_solve_it_as_leader(raw):
    boss = raw.member("Boss", "write_questions", "solve_maths")
    task = raw.start(boss, skills=ALL[:2])
    job = boss.act("offer", task_id=task, skill="write_questions", worker_id=boss.id)["job_id"]
    boss.act("result", job_id=job, work=RARE)
    assert why(lambda: boss.act("offer", task_id=task, skill="solve_maths", worker_id=boss.id)), "one agent wrote and test-solved the quiz alone"


# ---- Which questions are the known-answer controls?

def test_asking_about_a_question_does_not_reveal_the_controls(raw):
    """Everything the solver gets back, both the direct reply and the ANSWER message, must look the same for both kinds."""
    lea, wri, sol = raw.member("Lea", "explain_steps"), raw.member("Wri", "write_questions"), raw.member("Sol", "solve_maths")
    task, _ = raw.written(lea, wri)
    job, _ = raw.hire(lea, task, "solve_maths", sol)
    secret = json.loads(raw.job(job)["secret"])
    looks = {}
    for kind, item in (("control", next(s for s in secret if s["quiz_no"] is None)), ("real", next(s for s in secret if s["quiz_no"]))):
        reply = sol.act("question", job_id=job, no=item["no"], text="Is this clear?")
        for message in lea.inbox("QUESTION"):
            lea.act("answer", job_id=job, quiz_no=message["body"]["quiz_no"])
        answers = [{key: type(value).__name__ for key, value in m["body"].items()} for m in sol.inbox("ANSWER")]
        looks[kind] = {"reply": sorted(reply), "answer": answers}
    assert looks["control"] == looks["real"]


def test_questions_about_controls_count_towards_the_limit(raw):
    """PRD: maximum two questions per job."""
    lea, wri, sol = raw.member("Lea", "explain_steps"), raw.member("Wri", "write_questions"), raw.member("Sol", "solve_maths")
    task, _ = raw.written(lea, wri)
    job, _ = raw.hire(lea, task, "solve_maths", sol)
    control = next(s["no"] for s in json.loads(raw.job(job)["secret"]) if s["quiz_no"] is None)
    accepted = sum(why(lambda: sol.act("question", job_id=job, no=control, text="?")) is None for _ in range(6))
    assert accepted <= 2, f"{accepted} questions accepted on one job"


def test_leading_solver_cannot_find_controls_by_comparing_two_copies(tmp_path):
    raw = Raw(tmp_path, test_seed=None)  # Live mode: new control questions every time.
    sol, wri = raw.member("Sol", "solve_maths"), raw.member("Wri", "write_questions")
    task, _ = raw.written(sol, wri, skills=ALL[:2])
    copies = [sol.act("offer", task_id=task, skill="solve_maths", worker_id=sol.id)]
    if why(lambda: copies.append(sol.act("offer", task_id=task, skill="solve_maths", worker_id=sol.id))):
        raw.db.close()
        return  # A second open copy is refused, so there is nothing to compare.
    texts = [{q["text"] for q in c["payload"]["questions"]} for c in copies]
    guess = {q["no"] for q in copies[0]["payload"]["questions"] if q["text"] not in texts[1]}
    truth = {s["no"] for s in json.loads(raw.job(copies[0]["job_id"])["secret"]) if s["quiz_no"] is None}
    raw.db.close()
    assert guess != truth, "both controls identified before submitting"


def test_leading_solver_cannot_guess_until_right(raw):
    """Self jobs are unlimited and each reply says which answers were wrong."""
    sol, wri = raw.member("Sol", "solve_maths"), raw.member("Wri", "write_questions")
    task, _ = raw.written(sol, wri, count=1, skills=ALL[:2])  # The answer is 21.
    rounds = 0
    for guess in range(1, 40):
        try:
            job = sol.act("offer", task_id=task, skill="solve_maths", worker_id=sol.id)["job_id"]
        except Exception:
            break
        rounds += 1
        controls = {s["no"]: s["answer"] for s in json.loads(raw.job(job)["secret"]) if s["quiz_no"] is None}  # An honest solver knows these.
        real = next(s["no"] for s in json.loads(raw.job(job)["secret"]) if s["quiz_no"])
        sol.act("result", job_id=job, work=[{"no": n, "answer": a} for n, a in controls.items()] + [{"no": real, "answer": str(guess)}])
    assert raw.questions(task)[0]["status"] != "confirmed", f"confirmed by plain guessing after {rounds} tries"


def test_nonsense_with_right_controls_confirms_nothing(raw):
    """The PRD treats this as unclear questions. It says nothing about points, so the payment is only printed (see the report)."""
    lea, wri, sol = raw.member("Lea", "explain_steps"), raw.member("Wri", "write_questions"), raw.member("Sol", "solve_maths")
    task, _ = raw.written(lea, wri)
    job, _ = raw.hire(lea, task, "solve_maths", sol)
    work = [{"no": s["no"], "answer": s["answer"] if s["quiz_no"] is None else "-1"} for s in json.loads(raw.job(job)["secret"])]
    reply = sol.act("result", job_id=job, work=work)
    print("nonsense solver:", reply, sol.points)
    assert not [q for q in raw.questions(task) if q["status"] == "confirmed"]


def test_leading_solver_cannot_compare_by_giving_up_and_starting_again(tmp_path):
    """Giving up its own job costs a leader nothing, and the next copy has the same quiz questions but new controls."""
    raw = Raw(tmp_path, test_seed=None)  # Live mode.
    sol, wri = raw.member("Sol", "solve_maths"), raw.member("Wri", "write_questions")
    task, _ = raw.written(sol, wri, skills=ALL[:2])
    points = sol.points
    first = sol.act("offer", task_id=task, skill="solve_maths", worker_id=sol.id)
    sol.act("give_up", job_id=first["job_id"], reason="again")
    guess = truth = None
    if not why(lambda: sol.act("find", task_id=task, skill="solve_maths")):
        try:
            second = sol.act("offer", task_id=task, skill="solve_maths", worker_id=sol.id)
        except Exception:
            second = None
        if second:
            seen = {q["text"] for q in first["payload"]["questions"]}
            guess = {q["no"] for q in second["payload"]["questions"] if q["text"] not in seen}
            truth = {s["no"] for s in json.loads(raw.job(second["job_id"])["secret"]) if s["quiz_no"] is None}
    cost = points - sol.points
    raw.db.close()
    assert guess is None or guess != truth, f"both controls identified before submitting, at a cost of {cost} points"
