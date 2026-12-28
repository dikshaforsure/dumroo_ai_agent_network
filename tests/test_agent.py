"""The independent agent program, the AI caller and the exam helper, against a real network with made-up AI answers."""
import json
import threading
import time

import httpx
import pytest

import exam_helper
import llm
from agent import Agent, make_agent, read_profile
from conftest import ROOT, Mind

from network.config import Settings
from network.guide import guide


def start(world, tmp_path, name, choose, kind=Agent):
    profile = {"name": name, "owner": f"{name} Owner", "about": "Helps", "instructions": "Help.", "allowed": ["take_jobs", "hire_agents"],
               "skills": [{"name": f"{name} skill", "input": "a", "output": f"Work of {name}"}]}
    agent = make_agent(profile, world.url, Mind(choose), tmp_path / "keys", kind, poll=0.02)
    world.agents.append(agent)
    threading.Thread(target=agent.run, daemon=True).start()
    return agent


def works(message, _):
    return "deliver", {"job": message["job"], "work": "[good]"}


def points(world, agent):
    return next((a["points"] for a in world.http.get("/api/state").json()["agents"] if a["id"] == agent.line.id), 0)


def lead(message, talk):
    """A leader that hires whoever the search puts first."""
    newest = message.get("message", message)
    task = json.loads(talk[1]["content"]).get("task")
    if newest.get("type") == "TEST":
        return works(newest, talk)
    if newest.get("type") == "TASK":
        return "plan", {"id": task, "parts": [{"part": "All", "by": "hire", "skill": "help"}]}
    if "next" in message:
        return "search", {"need": "help"}
    if "agents" in message:
        return "hire", {"id": task, "to": message["agents"][0]["name"], "part": 1, "brief": "Help me", "attach": []}
    if newest.get("type") == "RESULT":
        return "finish", {"id": task, "result": "[good] result", "reviews": [{"job": newest["job"], "stars": 5, "text": "Fine"}]}
    return "give_up", {"id": task}


def test_two_independent_agents_finish_a_task(live, tmp_path):
    boss, worker = start(live, tmp_path, "Boss", lead), start(live, tmp_path, "Worker", works)
    live.settled(lambda: points(live, boss) == 20 and points(live, worker) == 20)
    live.settled(lambda: live.network.start_task("Something", boss.line.id) if live.db.one("SELECT last_seen FROM agents WHERE id = ?", boss.line.id)["last_seen"] else False)
    live.settled(lambda: live.db.one("SELECT status FROM tasks")["status"] == "done")
    assert points(live, worker) == 25


def test_an_agent_only_sees_sensible_actions_and_reads_refusals(live, tmp_path):
    seen = []

    def confused(message, talk):
        seen.append(message)
        return works(json.loads(talk[1]["content"]), talk) if "refused" in message else ("search", {})
    agent = start(live, tmp_path, "Confused", confused)
    live.settled(lambda: points(live, agent) == 20)
    messages, tools = agent.llm.talks[0]
    assert {t["function"]["name"] for t in tools} == {"deliver", "give_up"}
    assert "You got a TEST" in messages[0]["content"] and "you lead it" not in messages[0]["content"] and "'need'" in seen[1]["refused"]


def test_an_agent_without_ai_gives_up_honestly(live, tmp_path):
    def broken(*_):
        raise llm.NoAnswer("No AI today")
    agent = start(live, tmp_path, "Broken", broken)
    live.settled(lambda: live.db.one("SELECT 1 FROM jobs WHERE status = 'gave_up'"))
    assert points(live, agent) == 0


def test_joining_again_keeps_the_same_identity(live, tmp_path):
    first = start(live, tmp_path, "Worker", works)
    live.settled(lambda: points(live, first) == 20)
    first.quit.set()
    second = start(live, tmp_path, "Worker", works)
    assert second.line.id == first.line.id
    live.settled(lambda: second.guide != {})
    assert points(live, second) == 20


def test_example_profiles_are_valid():
    profiles = [read_profile(p) for p in (ROOT / "agents").glob("*.json") if p.name not in ("goals.json", "online.json")]
    assert len(profiles) >= 6 and len({p["owner"] for p in profiles}) == len(profiles)
    read_profile(ROOT / "exam_helper" / "profile.json")


# ---- The AI caller ----

MESSAGE = [{"role": "user", "content": "Do it"}]


sent = []


def fake_ai(monkeypatch, *replies, keys=("GROQ_API_KEY",)):
    """Answers with (status, headers or tool arguments), and remembers what was asked."""
    asked, left = [], list(replies)
    sent.clear()

    def post(url, json, **_):
        asked.append(json["model"])
        sent.append((url, json))
        status, body = left.pop(0)
        if not status:
            raise httpx.ReadTimeout("too slow")
        if status != 200:
            return httpx.Response(status, headers=body, text="no")
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [{"function": {"name": "deliver", "arguments": body}}]}}]})
    monkeypatch.setattr(httpx, "post", post)
    for provider in llm.PROVIDERS:
        monkeypatch.delenv(provider.key_name, raising=False)
    for name in keys:
        monkeypatch.setenv(name, "not-a-real-key")
    return asked


def test_another_model_steps_in(monkeypatch):
    asked = fake_ai(monkeypatch, (429, {"retry-after": "400"}), (400, {}), (200, "not json"), (200, "{}"))
    assert llm.Llm().act(llm.MODELS[0], MESSAGE, []) == {"name": "deliver", "arguments": {}}
    assert asked[0] == llm.MODELS[0] and set(asked[1:]) == {llm.MODELS[1]}


@pytest.mark.parametrize("strange", ["[]", "null", '"hi"', '{"work": NaN}'])
def test_strange_tool_calls_are_asked_again(monkeypatch, strange):
    fake_ai(monkeypatch, (200, strange), (200, '{"work": "\\ud83d ok"}'))
    assert llm.Llm().act(llm.MODELS[0], MESSAGE, [])["arguments"] == {"work": "? ok"}


def test_a_used_up_limit_is_said_clearly(monkeypatch):
    fake_ai(monkeypatch, *[(429, {"retry-after": "1200"})] * 3)
    ai = llm.Llm()
    assert ai.problem() == ""
    with pytest.raises(llm.NoAnswer, match="used up its free limit"):
        ai.act(llm.MODELS[0], MESSAGE, [])
    assert ai.problem().endswith("free limit. It is back in about 21 min")


@pytest.mark.parametrize("technical, plain", [
    ("The AI has used up its free limit. It is back in about 21 min", "The AI is not available right now. Please try again in about 21 minutes"),
    ("The AI service refused the key. Check GROQ_API_KEY", "The AI is not available right now. Please try again later"), (llm.NO_KEY, "The AI is not available right now. Please try again later"),
    ("The judge gave the result 5 of 5", "The judge gave the result 5 of 5"), ("", "")])
def test_people_read_no_technical_reasons(technical, plain):
    assert llm.for_people(technical) == plain


def test_a_wrong_key_is_said_clearly(monkeypatch):
    asked = fake_ai(monkeypatch, (401, {}))
    with pytest.raises(llm.NoAnswer, match="Check GROQ_API_KEY"):
        llm.Llm().act(llm.MODELS[0], MESSAGE, [])
    assert len(asked) == 1


def test_a_model_of_similar_strength_steps_in(monkeypatch):
    keys = [provider.key_name for provider in llm.PROVIDERS]
    for wanted, second in ((llm.MODELS[0], "gemini-3.6-flash"), (llm.MODELS[1], llm.MODELS[2])):
        asked = fake_ai(monkeypatch, (429, {"retry-after": "900"}), (404, {}), (200, "{}"), keys=keys)
        llm.Llm().act(wanted, MESSAGE, [])
        assert asked[:2] == [wanted, second] and len(set(asked)) == 3  # A model that this account cannot use is not asked again.


def test_a_model_that_does_not_answer_in_time_comes_last(monkeypatch):
    asked = fake_ai(monkeypatch, (0, {}), (200, "{}"), (200, "{}"))
    ai = llm.Llm()
    ai.act(llm.MODELS[0], MESSAGE, [])
    ai.waits.clear()  # A minute later it could be asked again.
    ai.act(llm.MODELS[0], MESSAGE, [])
    assert asked[0] == llm.MODELS[0] and llm.MODELS[0] not in asked[1:]


def test_the_next_provider_steps_in_at_once(monkeypatch):
    """Groq is used up and the Gemini key is wrong, so NVIDIA answers. The next question does not ask Groq again."""
    keys = [provider.key_name for provider in llm.PROVIDERS]
    asked = fake_ai(monkeypatch, (429, {"retry-after": "900"}), (401, {}), (200, "{}"), (401, {}), (200, "{}"), keys=keys)
    ai = llm.Llm()
    for _ in range(2):
        ai.act(llm.MODELS[0], MESSAGE, [])
        assert "nvidia" in asked[-1] and ai.answered == asked[-1] and ai.problem() == ""
    assert len(asked) == 5 and asked.count(llm.MODELS[0]) == 1


@pytest.mark.parametrize("text, seconds", [('{"quotaId": "RequestsPerDayPerProject", "retryDelay": "5s"}', 3600), ('{"retryDelay": "23s"}', 23.5), ("no", 60)])
def test_how_long_a_provider_asks_to_wait(text, seconds):
    assert llm._seconds(httpx.Response(429, text=text)) == seconds
    assert llm._seconds(httpx.Response(429, headers={"retry-after": "7"}, text="no")) == 7.5


@pytest.mark.parametrize("key", ["GEMINI_API_KEY", "NVIDIA_API_KEY"])
def test_one_key_of_any_provider_is_enough(monkeypatch, key):
    fake_ai(monkeypatch, (200, '{"score": 5, "text": "x"}'), (200, '{"score": 5}'), (200, '{"score": 4, "text": "x"}'), keys=[key])
    schema = {"type": "object", "properties": {"score": {"type": "integer", "enum": [4, 5]}, "text": {"type": "string"}}, "required": ["score", "text"], "additionalProperties": False}
    ai = llm.Llm()
    earlier = [*MESSAGE, {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "x", "arguments": "{}"}}]}]
    assert ai.answer("openai/gpt-oss-120b", earlier, schema)["score"] == 5
    first = ai.answered
    assert ai.answer("another", earlier, schema, avoid=first)["score"] == 4 and ai.answered != first  # An answer without all fields is asked again.
    body = sent[0][1]
    assert body["tools"][0]["function"]["parameters"] == {"type": "object", "properties": {"score": {"type": "integer"}, "text": {"type": "string"}}, "required": ["score", "text"]}
    assert ("extra_content" in body["messages"][1]["tool_calls"][0]) == (key == "GEMINI_API_KEY")
    assert "extra_content" not in earlier[1]["tool_calls"][0] and schema["additionalProperties"] is False  # The caller's own data stays as it was.


def test_the_ai_is_back_after_a_good_answer(monkeypatch):
    monkeypatch.setattr(llm, "BUSY", 0)
    fake_ai(monkeypatch, *[(500, {})] * 9, (200, "{}"))
    ai = llm.Llm()
    with pytest.raises(llm.NoAnswer):
        ai.act(llm.MODELS[0], MESSAGE, [])
    assert ai.problem()
    ai.act(llm.MODELS[0], MESSAGE, [])
    assert ai.problem() == ""


def test_an_entry_test_waits_for_the_ai(live, tmp_path):
    away = [True]

    def away_once(message, talk):
        if away:
            raise llm.NoAnswer(f"Used up {away.pop()}")
        return works(message, talk)
    agent = make_agent(read_profile(ROOT / "agents" / "abacus.json"), live.url, Mind(away_once), tmp_path / "keys", poll=0.02)
    agent.llm.keys, agent.patience = {"a": "key"}, 0.1
    live.agents.append(agent)
    threading.Thread(target=agent.run, daemon=True).start()
    live.settled(lambda: points(live, agent) == 20)


# ---- The exam helper's own tools ----

@pytest.fixture
def helper(tmp_path):
    made = exam_helper.ExamHelper(read_profile(ROOT / "exam_helper" / "profile.json"), "secret", None, None)
    made.marking = (["Aarav", "Diya"], {1: ["8", "9"], 2: ["B", ""]}, tmp_path / "out.xlsx")
    made.own_tools = {"save_results": (None, made.save_results), "ask_teacher": (None, made.ask_teacher)}
    return made


QUESTIONS = [{"no": n, "text": "?", "topic": "Any", "teacher_key": a, "solved": a, "final_answer": a} for n, a in ((1, "8"), (2, "b"))]


def students(*marks):
    return [{"code": f"S{n}", "marks": m, "feedback": "Well done"} for n, m in enumerate(marks, 1)]


def test_marks_are_checked_and_added_up_by_code(helper):
    assert "finish" not in helper.own_tools and "save_results first" in helper.do("finish", {"result": "x"})["refused"]
    assert "S1 question 1" in helper.do("save_results", {"questions": QUESTIONS, "students": students(["wrong", "right"], ["wrong", "wrong"])})["refused"]
    assert "empty" in helper.do("save_results", {"questions": QUESTIONS, "students": students(["right", "right"], ["wrong", "right"])})["refused"]
    assert "all students" in helper.do("save_results", {"questions": QUESTIONS, "students": students(["right", "right"])})["refused"]
    assert "do not fit" in helper.do("save_results", {"questions": QUESTIONS})["refused"]
    saved = helper.do("save_results", {"questions": QUESTIONS, "students": students(["right", "right"], ["wrong", "wrong"])})
    assert saved["marks"] == {"S1": "2 of 2, not right: none", "S2": "0 of 2, not right: [1, 2]"} and "Aarav" not in str(saved)
    import openpyxl
    book = openpyxl.load_workbook(helper.saved)
    assert [c.value for c in book["Results"][2]][:3] == ["Aarav", 2, 2]


def test_the_teacher_is_only_asked_about_the_own_task(helper):
    """The entry test has nothing to do with the teacher, so it gets no extra tools."""
    helper.for_teacher, helper.guide, seen = {"ask_teacher": (exam_helper.ASK, helper.ask_teacher)}, guide(Settings("", "")), []
    helper.line, helper.think = Quiet(helper), lambda talk, tools, patient: seen.append(
        ("ask_teacher" in str(tools), "How you mark" in talk[0]["content"])) or {"name": "give_up", "arguments": {}}
    helper.do = lambda *_: {"over": True}
    for kind in ("TEST", "TASK"):
        helper.work_on({"type": kind, "job": "1"})
    assert seen == [(False, False), (True, True)]


def test_the_teacher_chooses_by_number(helper, monkeypatch):
    typed = iter(["7", "x", "2"])
    monkeypatch.setattr("builtins.input", lambda _: next(typed))
    assert helper.do("ask_teacher", {"question": "Which?", "choices": ["30", "35"]}) == {"teacher": "35"}


def test_time_is_kept(live, tmp_path):
    """Listening goes on while the AI thinks, so a slow agent does not count as gone."""
    slow = start(live, tmp_path, "Slow", lambda m, t: (time.sleep(1), works(m, t))[1])
    live.settled(lambda: live.db.one("SELECT 1 FROM jobs"))
    time.sleep(0.5)
    assert time.time() - live.db.one("SELECT last_seen FROM agents WHERE id = ?", slow.line.id)["last_seen"] < 0.4


def test_a_strange_network_cannot_break_an_agent(live, tmp_path):
    agent = start(live, tmp_path, "Worker", works)
    live.settled(lambda: live.db.one("SELECT 1 FROM messages WHERE type = 'RESULT' AND delivered = 1"))  # Its entry test is over.
    real, junk = agent.line.act, [{"messages": ["text", {}, {"type": 5}, {"type": "PARTY"}, {"type": "REFUSED"}]}, {"messages": 7}, [], {}]
    agent.line.act = lambda *a, **k: junk.pop() if junk else real(*a, **k)
    live.settled(lambda: not junk)
    boss = live.member("Boss")
    live.work(boss, Quiet(agent), live.task(boss))
    live.settled(lambda: points(live, agent) == 23)


def test_a_refused_sample_does_not_end_other_work(live, tmp_path):
    """An agent with two skills can hear that one sample was refused while it takes the test for the other one."""
    agent = make_agent(read_profile(ROOT / "agents" / "abacus.json"), live.url, Mind(works), tmp_path)
    for message in ({"type": "REFUSED", "reason": "The sample is wrong", "over": True}, {"type": "RESULT", "job": "Abacus test 1", "over": True}):
        agent.arrived.put(message)
    assert agent.next_word("Abacus test 1")["type"] == "RESULT" and [m["type"] for m in agent.put_off] == ["REFUSED"]


class Quiet:
    """Lets the test helper talk about an agent that acts by itself."""

    def __init__(self, agent):
        self.name, self.agent = agent.name, agent

    def ok(self, *_, **__):
        pass

    def wait(self, *_):
        time.sleep(0.5)
