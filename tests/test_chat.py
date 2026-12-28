"""The app for people, on a real network with made-up AI answers: accounts, chats, own agents, credits and Stop."""
import json
import threading
import time

import httpx
import pytest
from conftest import World, on_a_port

from chat import chats, credits, links, my_agents, simulations
from chat.routes import PersonalApp
from chat.simulations import Simulations
from llm import NO_KEY, NoAnswer
from network import attack_runs
from network.config import Refused
from network.db import Database


class AppAi:
    """Stands in for every AI in the app, and for the agents that people built themselves."""
    keys = {}

    def __init__(self):
        self.read, self.asked, self.seen = {}, [], []
        self.down, self.hold_reading, self.hold_work = "", threading.Event(), threading.Event()
        self.hold_reading.set()
        self.hold_work.set()
        self.outside = lambda name, body: {"answer": "[good] Finished work"}
        self.meaning = lambda text: {"kind": "work", "skill": "", "request": ""}

    def problem(self):
        return self.down

    def answer(self, model, messages, schema, avoid=""):
        if self.down:
            raise NoAnswer(self.down)
        if "kind" in schema["properties"]:  # What a short reply of an outside agent means.
            return self.meaning(messages[1]["content"])
        self.asked.append(schema["properties"]["name"]["enum"][:-1])
        return {"name": self.asked[-1][0], "why": "Best fit"}

    def act(self, model, messages, tools):
        if self.down:
            raise NoAnswer(self.down)
        last = messages[-1]["content"]
        if tools[0]["function"]["name"] == "reply":
            self.seen.append(messages)
            self.hold_reading.wait(10)
            if last == "Hi":
                return {"name": "reply", "arguments": {"kind": "greeting", "text": "Hello! What shall we make?"}}
            return {"name": "pass_on", "arguments": {"goal": f"Goal: {last}", "use_last_result": "harder" in last}}
        name, arguments = self.lead_or_work(json.loads(last), messages)
        return {"name": name, "arguments": {"why": "Best fit"} | arguments}

    def lead_or_work(self, now, talk):
        first = json.loads(talk[1]["content"])
        if first["type"] == "GOAL":  # The assistant
            main = first.get("main_agent")
            if now == first and main and "Painting pictures" in main["tested_skills"]:
                return "hand_over", {"id": first["task"], "to": main["name"]}
            if "agents" in now:
                self.asked.append([a["name"] for a in now["agents"]])
                return ("hand_over", {"id": first["task"], "to": now["agents"][0]["name"]}) if now["agents"] else ("give_up", {"id": first["task"], "why": "Nobody can do this"})
            return "search", {"need": "painting pictures"}
        if first["type"] != "TASK":
            if first.get("first_step") == "plan" and now.get("type") == "OFFER":
                return "plan", {"id": first["job"], "parts": [{"part": "Paint it", "by": "me", "skill": "Painting pictures"}]}
            if "Part 1" in now.get("next", ""):
                return "do_part", {"id": first["job"], "part": 1, "work": "A cat"}
            if first["type"] == "OFFER":
                self.hold_work.wait(10)
                if self.down:
                    raise NoAnswer(self.down)
            return "deliver", {"job": first["job"], "work": "[good] Finished work"}
        task, told = first["task"], now.get("message", {})
        if now.get("type") == "TASK":
            return "plan", {"id": task, "parts": [{"part": "Paint it", "by": "hire", "skill": "painting pictures"}]}
        if "agents" in now:
            self.asked.append([a["name"] for a in now["agents"]])
            if not now["agents"]:
                return "give_up", {"id": task, "why": "Nobody can do this"}
            return "hire", {"id": task, "to": now["agents"][0]["name"], "part": 1, "brief": "Paint a picture", "attach": []}
        if told.get("accepted"):
            return "finish", {"id": task, "result": "[good] " + told["work"], "reviews": []}
        return "search", {"need": "painting pictures"}


class Person:
    def __init__(self, world, name, password="long enough"):
        self.name, self.http = name, httpx.Client(base_url=world.url, timeout=20, trust_env=False)
        self.password = password

    def post(self, path, status=200, **body):
        reply = self.http.post(path, json=body)
        assert reply.status_code == status, reply.text
        return reply.json()

    def get(self, path, status=200):
        reply = self.http.get(path)
        assert reply.status_code == status, reply.text
        return reply.json()

    def sign_up(self):
        self.post("/api/signup", username=self.name, password=self.password)
        until(lambda: self.agent("Assistant")["points"] == 20)
        self.world = world_of[self.http.base_url.port]
        return self

    def agent(self, name):
        return next(a for a in self.get("/api/me")["agents"] if a["name"].endswith(name))

    def connect(self, name):
        """What connect.py does, with a made-up agent behind it. Returns the link to add."""
        code = self.post("/api/my-agents/code")["code"]
        http, mind = httpx.Client(base_url=self.http.base_url, timeout=20, trust_env=False), self.world.mind

        def answer(work):
            if work["body"]["conversation"] != "check" and " test " not in work["body"]["conversation"]:
                mind.hold_work.wait(10)
            said = mind.outside(name, work["body"])
            http.post("/api/connect/answer", json={"code": code, "id": work["id"], "text": said if isinstance(said, str) else json.dumps(said)})

        def serve():
            while not self.world.closed.is_set():
                try:
                    reply = http.post("/api/connect/next", json={"code": code})
                except httpx.HTTPError:
                    return
                if reply.status_code == 200 and reply.json()["work"]:
                    threading.Thread(target=answer, args=(reply.json()["work"],), daemon=True).start()
                time.sleep(0.03)
        threading.Thread(target=serve, daemon=True).start()
        until(lambda: self.world.personal.agents.box(code).seen)
        return {"where": "home"}

    def add(self, name, skill="Painting pictures", passes=True):
        agent = self.post("/api/my-agents", name=name, about=f"{name} paints", skills=[{"name": skill, "does": "Needs a subject. Gives back a picture"}], link=self.connect(name))["id"]
        until(lambda: self.agent(name)["points"] == 20 if passes else self.agent(name)["tests"][0]["state"] == "failed")
        return agent

    def send(self, text="Paint a cat", chat=None):
        return self.post("/api/chats", text=text, chat=chat)["chat"]

    def last(self, chat):
        return self.get(f"/api/chats/{chat}")["entries"][-1]

    def ends(self, chat):
        until(lambda: self.last(chat)["status"] not in chats.WORKING)
        return self.last(chat)

    @property
    def left(self):
        return self.get("/api/me")["credits"]["left"]


world_of = {}


def until(check, seconds=12):
    end = time.time() + seconds
    while not check():
        assert time.time() < end, "This never happened"
        time.sleep(0.03)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(my_agents, "POLL", 0.03)
    monkeypatch.setattr(chats, "PAUSE", 0.05)
    world = World(tmp_path)
    world.mind, world.closed = AppAi(), threading.Event()

    def prepare(world):
        world.personal = PersonalApp(world.app, world.url, tmp_path, world.mind)
    with on_a_port(world, prepare):
        world_of[httpx.URL(world.url).port] = world
        yield world
        world.closed.set()
        world.mind.hold_reading.set()
        world.mind.hold_work.set()
        world.personal.close()


@pytest.fixture
def two(app):
    """Asha has no agent of her own. Ravi has a painter."""
    asha, ravi = Person(app, "Asha").sign_up(), Person(app, "Ravi").sign_up()
    ravi.add("Painter")
    return app, asha, ravi


# ---- Accounts ----------------------------------------------------------------------------------------

def test_sign_up_log_out_and_log_in(app):
    asha = Person(app, "Asha").sign_up()
    cookie = asha.http.cookies.jar.__iter__().__next__()
    assert cookie.has_nonstandard_attr("HttpOnly") and cookie.get_nonstandard_attr("SameSite") == "strict"
    old = asha.http.cookies["session"]
    asha.post("/api/logout")
    asha.get("/api/me", 401)
    assert httpx.get(app.url + "/api/me", cookies={"session": old}, trust_env=False).status_code == 401  # The old session is gone on the server too.
    asha.post("/api/login", 401, username="Asha", password="wrong password")
    asha.post("/api/login", username="asha", password="long enough")
    assert asha.get("/api/me")["name"] == "Asha"
    saved = json.dumps([app.personal.db.all(f"SELECT * FROM {table}") for table in ("users", "sessions")])
    assert "long enough" not in saved and asha.http.cookies["session"] not in saved and old not in saved


@pytest.mark.parametrize("name, password, status", [("As", "long enough", 422), ("Asha Rao", "long enough", 422), ("../Asha", "long enough", 422), ("Asha", "short", 422), ("ASHA2", "long enough", 200)])
def test_what_a_new_account_needs(app, name, password, status):
    Person(app, name).post("/api/signup", status, username=name, password=password)


def test_a_username_cannot_be_taken_twice_or_taken_from_a_network_owner(app):
    Person(app, "Asha").sign_up()
    for name in ("Asha", "asha", "Asha-", "A5ha"):
        assert "taken" in Person(app, name).post("/api/signup", 409, username=name, password="long enough")["error"]
    app.member("Outsider", owner="Meera")
    Person(app, "Meera").post("/api/signup", 409, username="Meera", password="long enough")
    assert app.personal.db.one("SELECT COUNT(*) AS n FROM users")["n"] == 1  # A failed sign up leaves nothing behind.


def test_guessing_passwords_is_limited(app):
    asha = Person(app, "Asha").sign_up()
    for _ in range(5):
        asha.post("/api/login", 401, username="Asha", password="a wrong guess")
    asha.post("/api/login", 429, username="Asha", password="long enough")
    asha.post("/api/login", 401, username="Nobody", password="a wrong guess")  # The same answer as for a wrong password.


def test_pages_need_a_login(app):
    asha = Person(app, "Asha")
    for path in ("/", "/my-agents", "/usage", "/attacks", "/attacks/report"):
        assert asha.http.get(path).headers["location"] == "/login"
    for path in ("/api/me", "/api/chats/1", "/api/usage", "/api/owner-code", "/api/simulations", "/api/simulations/report", "/api/simulations/runs/1"):
        asha.get(path, 401)
    asha.post("/api/chats", 401, text="Hi")
    assert asha.http.get("/login").status_code == 200
    asha.sign_up()
    assert asha.http.get("/login").headers["location"] == "/" and asha.http.get("/").status_code == 200


# ---- Tasks -------------------------------------------------------------------------------------------

def test_a_person_without_agents_gets_a_finished_result(two):
    app, asha, ravi = two
    chat = asha.send()
    done = asha.ends(chat)
    assert done["status"] == "done" and done["result"] == "[good] Finished work" and done["verdict"]["score"] == 5
    assert [(a["name"], a["role"], a["mine"], a["doing"]) for a in done["team"]] == [("Assistant", "handed the task over", True, "Finished"), ("Painter", "leads the task", False, "Work accepted")]
    assert done["says"] == "Painter led this. The judge gave the result 5 of 5."
    assert done["parts"] == [{"part": "Do the work", "by": "Painter", "work": "[good] Finished work"}]
    assert any(step["text"] == "Assistant handed the task to Painter (20 points)" and step["reason"] == "Best fit" for step in done["steps"])
    assert done["used"]["total"] == 8 and asha.left == 92 and ravi.left == 100
    assert ravi.agent("Painter")["points"] == 23  # Its owner earned trust, not credits.
    assert asha.get("/api/me")["chats"][0] | {"updated": 0} == {"id": chat, "title": "Paint a cat", "updated": 0, "working": 0}
    assert asha.get("/api/usage")["entries"][0]["used"]["items"] == [{"words": "Starting the task", "credits": 5}, {"words": "Work by Painter", "credits": 3}]


def test_nobody_reaches_what_belongs_to_someone_else(two):
    app, asha, ravi = two
    chat = asha.send()
    asha.ends(chat)
    ravi.get(f"/api/chats/{chat}", 404)
    ravi.post(f"/api/chats/{chat}/stop", 404)
    ravi.post("/api/chats", 404, text="Hi", chat=chat)
    for action in ("pause", "main"):
        asha.post(f"/api/my-agents/{ravi.agent('Painter')['id']}/{action}", 404, paused=True)
    assert ravi.get("/api/me")["chats"] == [] and ravi.get("/api/usage")["entries"] == []
    assert "owner_secret" not in asha.http.get(f"/api/chats/{chat}").text


def test_small_talk_is_answered_without_a_task(app):
    asha = Person(app, "Asha").sign_up()
    said = asha.ends(asha.send("Hi"))
    assert said["status"] == "replied" and said["reply"].startswith("Hello") and said["team"] == [] and asha.left == 99
    assert app.db.one("SELECT COUNT(*) AS n FROM tasks")["n"] == 0


def test_a_follow_up_carries_the_last_result(two):
    app, asha, _ = two
    chat = asha.send()
    asha.ends(chat)
    asha.send("Make it harder", chat=chat)
    assert asha.ends(chat)["status"] == "done"
    goal = app.db.one("SELECT goal FROM tasks WHERE id = 'T2'")["goal"]
    assert goal.startswith("Goal: Make it harder") and goal.endswith("[good] Finished work")
    assert "Paint a cat" in str(app.mind.seen[-1]) and len(asha.get(f"/api/chats/{chat}")["entries"]) == 2


def test_the_main_agent_gets_the_first_look_and_hires_others(two):
    app, asha, ravi = two
    asha.add("Artist")
    app.mind.outside = lambda name, body: {"hire": {"skill": "painting pictures", "request": "Paint a tail"}} if name == "Artist" and "Work from" not in body["request"] else {"answer": "[good] Finished work"}
    done = asha.ends(asha.send())  # It leads, so it hires Ravi's.
    assert [(p["part"], p["by"]) for p in done["parts"]] == [("1. painting pictures: Paint a tail", "Painter"), ("Complete the work", "Artist")]
    assert [(a["name"], a["role"]) for a in done["team"]] == [("Assistant", "handed the task over"), ("Artist", "leads the task"), ("Painter", "")]
    assert done["status"] == "done" and done["says"] == "Your agent Artist led this, with help from Painter. The judge gave the result 5 of 5."
    assert not any("Assistant searched" in step["text"] for step in done["steps"])  # Nobody else was considered.
    assert asha.agent("Artist")["points"] == 20  # Work for the same owner earns no points.


def test_a_main_agent_that_does_not_fit_is_not_asked_to_try(two):
    app, asha, ravi = two
    asha.add("Poet", skill="Writing poems")
    done = asha.ends(asha.send())
    assert [a["name"] for a in done["team"]] == ["Assistant", "Painter"] and any("Assistant searched" in step["text"] for step in done["steps"])
    assert asha.agent("Poet")["points"] == 20 and asha.agent("Poet")["main"]


def test_choosing_the_main_agent(two):
    app, asha, ravi = two
    assert not any(agent["main"] for agent in asha.get("/api/me")["agents"])  # The assistant never is.
    asha.add("Artist")
    second = asha.add("Second")
    main = lambda: [agent["name"] for agent in asha.get("/api/me")["agents"] if agent["main"]]  # noqa: E731
    assert main() == ["Artist"]  # The first one, until its person chooses.
    asha.post(f"/api/my-agents/{second}/main")
    assert main() == ["Second"] and asha.ends(asha.send())["team"][1]["name"] == "Second"
    asha.post(f"/api/my-agents/{asha.agent('Assistant')['id']}/main", 404)
    asha.post(f"/api/my-agents/{second}/pause", paused=True)
    app.db.run("UPDATE agents SET last_seen = 0 WHERE id = ?", second)
    done = asha.ends(asha.send())
    assert done["status"] == "done" and done["team"][1]["name"] == "Artist"  # Found by the search, where own agents come first.
    assert any(step["text"] == "Second, the main agent, is offline" for step in done["steps"])


# ---- Stopping, waiting and failing -------------------------------------------------------------------

def test_stop_while_the_assistant_is_still_reading(two):
    app, asha, _ = two
    app.mind.hold_reading.clear()
    chat = asha.send()
    asha.post(f"/api/chats/{chat}/stop")
    app.mind.hold_reading.set()
    time.sleep(0.3)
    assert asha.last(chat)["status"] == "stopped" and app.db.one("SELECT COUNT(*) AS n FROM tasks")["n"] == 0 and asha.left == 100


def test_stop_while_a_hired_agent_works(two):
    app, asha, ravi = two
    app.mind.hold_work.clear()
    chat = asha.send()
    until(lambda: len(asha.last(chat)["team"]) == 2)
    assert asha.last(chat)["team"][0]["doing"] == "Waiting for Painter" and asha.get("/api/me")["chats"][0]["working"]
    assert "still working" in asha.post("/api/chats", 409, text="More", chat=chat)["error"]
    assert "busy" in asha.post("/api/chats", 409, text="Another")["error"]
    assert "working" in ravi.post(f"/api/my-agents/{ravi.agent('Painter')['id']}/pause", 409, paused=True)["error"]
    asha.post(f"/api/chats/{chat}/stop")
    ended = asha.ends(chat)
    assert ended["says"] == "This was not finished. You stopped it."
    assert ended["status"] == "stopped" and ended["team"][1]["doing"] == "Stopped" and ended["used"]["total"] == 5
    app.mind.hold_work.set()
    until(lambda: not ravi.agent("Painter")["busy"])
    assert ravi.agent("Painter")["points"] == 20  # Being stopped is not its fault.
    asha.post(f"/api/chats/{chat}/stop")  # A second click changes nothing.
    assert asha.ends(asha.send("Again"))["status"] == "done"


def test_without_ai_nothing_starts_and_the_reason_is_shown(two):
    app, asha, _ = two
    app.ai.reason = "The AI has used up its free limit"
    assert "not available right now" in asha.post("/api/chats", 503, text="Paint")["error"]
    assert asha.get("/api/me")["ai"] == "The AI is not available right now. Please try again later" and asha.get("/api/me")["chats"] == []


def test_credits_come_back_if_the_ai_fails_during_a_task(two):
    app, asha, _ = two
    app.mind.hold_work.clear()
    app.mind.outside = lambda name, body: {"hire": {"skill": "painting pictures", "request": "Paint a tail"}}  # Choosing somebody needs the AI.
    chat = asha.send()
    until(lambda: len(asha.last(chat)["team"]) == 2)
    assert asha.left == 95
    app.member("Other", skills=[{"name": "Painting pictures", "does": "Paints"}])
    app.mind.down = "The AI has used up its free limit"
    app.mind.hold_work.set()
    ended = asha.ends(chat)
    assert ended["status"] == "failed" and ended["outcome"] == "The AI is not available right now. Please try again later" and "used up" not in json.dumps(ended) and ended["used"]["total"] == 0 and asha.left == 100


def test_a_restart_ends_open_chats_honestly(two):
    app, asha, _ = two
    app.mind.hold_work.clear()
    chat = asha.send()
    until(lambda: asha.last(chat)["status"] == "running")
    app.personal.chats.closing.set()  # The app goes down, and the network ends the task while it is away.
    with app.db.transaction():
        app.network._end_task(app.db.one("SELECT * FROM tasks"), "failed", "The network was restarted")
    app.personal.db.run("INSERT INTO entries (chat_id, user_id, text, lead_id, status, time) VALUES (?, 1, 'Lost', 'x', 'reading', 0)", chat)
    app.personal.chats.closing.clear()
    app.personal.chats.go_on()
    until(lambda: asha.get(f"/api/chats/{chat}")["entries"][0]["status"] == "failed")
    assert "restarted" in asha.last(chat)["reply"] and asha.last(chat)["status"] == "failed" and asha.left == 100


# ---- Own agents --------------------------------------------------------------------------------------

def test_connecting_an_agent(app):
    asha, ravi = Person(app, "Asha").sign_up(), Person(app, "Ravi").sign_up()
    first = asha.post("/api/my-agents/code")["code"]
    assert asha.post("/api/my-agents/code")["code"] == first
    agent = asha.add("Artist")
    assert asha.post("/api/my-agents/code")["code"] != first  # Every agent has its own.
    shown = asha.agent("Artist")
    assert shown["tests"] == [{"skill": "Painting pictures", "state": "passed", "why": ""}] and shown["link"]["code"] == first
    assert shown["points"] >= shown["needs"]["hire"]  # It can hire and be hired at once.
    skills, home = [{"name": "Painting", "does": "Paints"}], {"where": "home"}
    assert "already" in asha.post("/api/my-agents", 409, name="artist", about="x", skills=skills, link=home)["error"]
    for name in ("../../evil", "a/b", "."):
        asha.post("/api/my-agents", 422, name=name, about="x", skills=skills, link=home)
    assert "connector is not running" in asha.post("/api/my-agents", 409, name="Second", about="x", skills=skills, link=home)["error"]
    for path in ("change", "test", "pause"):
        ravi.post(f"/api/my-agents/{agent}/{path}", 404, about="x", skills=skills, link=home, paused=True)
    ravi.post("/api/my-agents/check", 404, link=home, agent=agent)
    public = httpx.get(f"{app.url}/api/agents/{agent}", trust_env=False).text + httpx.get(f"{app.url}/api/state", trust_env=False).text
    assert first not in public and first not in ravi.http.get("/api/me").text
    assert httpx.post(f"{app.url}/api/connect/next", json={"code": "a guess"}, trust_env=False).status_code == 404
    assert httpx.get(f"{app.url}/connect.py", trust_env=False).text.startswith('"""Connect an agent')


def test_a_connected_agent_corrects_its_work_once(two):
    app, asha, ravi = two
    app.mind.outside = lambda name, body: {"answer": "[good] Better" if "A mistake" in body["request"] and "[fix] Draft" in body["request"] else "[fix] Draft"}
    done = asha.ends(asha.send())
    assert done["status"] == "done" and done["result"] == "[good] Better" and ravi.agent("Painter")["points"] == 23


def test_a_connected_agent_may_refuse_and_nobody_may_be_there(two):
    app, asha, ravi = two
    app.mind.outside = lambda name, body: {"refuse": "I only paint cats"}
    assert asha.ends(asha.send())["status"] == "failed" and ravi.agent("Painter")["points"] == 20  # An honest no costs nothing.
    asked = []

    def nobody(name, body):
        asked.append(body["request"])
        return {"answer": "[good] Alone"} if "Nobody could do this" in body["request"] else {"hire": {"skill": "painting pictures", "request": "Paint a tail"}}
    app.mind.outside = nobody
    done = asha.ends(asha.send())
    assert done["result"] == "[good] Alone" and len(asked) == 2
    app.mind.outside = lambda name, body: {"hire": {"skill": "x", "request": "y"}}  # It never answers.
    assert asha.ends(asha.send())["status"] == "failed" and not ravi.agent("Painter")["busy"]


def test_an_agent_with_its_own_format_asks_for_help_in_its_own_words(two):
    app, asha, _ = two
    asha.add("Artist")

    def artist(name, body):
        if name == "Artist" and "Work from" not in body["messages"][0]["content"]:
            return {"choices": [{"message": {"role": "assistant", "content": "I need somebody who paints a tail for this cat"}}]}
        return {"choices": [{"message": {"role": "assistant", "content": "[good] Finished work"}}]}
    app.mind.outside = artist
    app.mind.meaning = lambda text: {"kind": "needs_help", "skill": "painting pictures", "request": "Paint a tail"} if "somebody who paints" in text else {"kind": "work", "skill": "", "request": ""}
    done = asha.ends(asha.send())
    assert done["status"] == "done" and [p["by"] for p in done["parts"]] == ["Painter", "Artist"]


def test_the_format_of_an_agent_is_kept_and_an_older_connection_still_works(two):
    app, asha, ravi = two
    agent = ravi.agent("Painter")["id"]
    saved = lambda: json.loads(app.personal.db.one("SELECT profile FROM agents WHERE id = ?", agent)["profile"])  # noqa: E731
    assert saved()["link"]["shape"]["type"] == "json" and "shape" not in ravi.agent("Painter")["link"]
    old = saved()
    old["link"] = {"where": "home", "code": old["link"]["code"], "field": "chatInput"}  # As it was stored before.
    ravi.post(f"/api/my-agents/{agent}/pause", paused=True)
    app.personal.db.run("UPDATE agents SET profile = ? WHERE id = ?", json.dumps(old), agent)
    ravi.post(f"/api/my-agents/{agent}/pause", paused=False)
    until(lambda: ravi.agent("Painter")["online"] and app.personal.agents.running[agent].reachable())
    assert "field" not in ravi.agent("Painter")["link"] and asha.ends(asha.send())["status"] == "done"


def test_a_task_that_nobody_can_do_says_why_the_main_agent_did_not_take_it(app):
    asha = Person(app, "Asha").sign_up()
    app.mind.outside = lambda name, body: {"answer": "[bad] Something else"}
    asha.add("Odd", passes=False)
    done = asha.ends(asha.send())
    assert done["status"] == "failed" and done["says"].endswith(
        "Your main agent Odd has not passed an entry test, so it could not take this. Select Test again under My agents.")


def test_a_skill_that_does_not_match_is_tested_again_only_when_the_owner_asks(app):
    asha = Person(app, "Asha").sign_up()
    app.mind.outside = lambda name, body: {"answer": "[bad] Something else"}
    agent = asha.add("Odd", passes=False)
    shown = asha.agent("Odd")
    assert time.time() - shown["tests"][0].pop("time") < 60  # So nobody takes an old result for a new one.
    assert shown["tests"] == [{"skill": "Painting pictures", "state": "failed", "why": "A mistake"}] and shown["verified"] == [] and shown["points"] == 0
    tests = lambda: app.db.one("SELECT COUNT(*) AS n FROM jobs WHERE worker_id = ?", agent)["n"]  # noqa: E731
    time.sleep(0.3)
    assert tests() == 1
    app.mind.outside = lambda name, body: {"hire": {"skill": "painting", "request": "Do my test"}} if body["conversation"] != "check" else "Hi"
    asha.post(f"/api/my-agents/{agent}/test")
    until(lambda: "hire somebody instead" in asha.agent("Odd")["note"])
    app.mind.outside = lambda name, body: "[good] A picture"  # Plain text is fine.
    asha.post(f"/api/my-agents/{agent}/test")
    until(lambda: asha.agent("Odd")["points"] == 20)
    assert "have passed" in asha.post(f"/api/my-agents/{agent}/test", 409)["error"]


def test_an_unclear_skill_is_refused_with_the_reason(app):
    asha = Person(app, "Asha").sign_up()
    asha.add("Odd", skill="nonsense", passes=False)
    assert asha.agent("Odd")["note"] == "The sample is nonsense"


def test_changing_an_agent(two):
    app, asha, ravi = two
    painter = ravi.agent("Painter")
    old, new = [{key: skill[key] for key in ("name", "does")} for skill in painter["skills"]], {"name": "Drawing maps", "does": "Needs a place. Gives back a map"}
    change = lambda status=200, **more: ravi.post(f"/api/my-agents/{painter['id']}/change", status, **({"about": "Paints", "skills": old, "link": {"where": "home"}} | more))  # noqa: E731
    app.mind.outside = lambda name, body: "[bad] No map"
    change(skills=[*old, new])
    until(lambda: ravi.agent("Painter")["tests"][1]["state"] == "failed")
    assert ravi.agent("Painter")["verified"] == ["Painting pictures"] and ravi.agent("Painter")["about"] == "Paints"
    change(skills=old, about="Paints cats")
    assert [test["state"] for test in ravi.agent("Painter")["tests"]] == ["passed"]
    assert "public web address" in change(409, link={"where": "online", "address": "https://127.0.0.1"})["error"]
    app.mind.outside = lambda name, body: "[good] A cat"
    assert ravi.agent("Painter")["link"]["where"] == "home" and asha.ends(asha.send())["status"] == "done"  # Still connected as before.
    app.mind.hold_work.clear()
    chat = asha.send()
    until(lambda: ravi.agent("Painter")["busy"])
    assert "is working" in change(409, about="Other")["error"]
    asha.post(f"/api/chats/{chat}/stop")


def test_a_connector_stays_open_while_the_app_starts(two, monkeypatch):
    app, _, ravi = two
    code = ravi.agent("Painter")["link"]["code"]
    monkeypatch.setattr(app.personal.agents, "running", {})  # as in the first moment after a restart
    assert app.personal.agents.box(code).code == code
    with pytest.raises(Refused):
        app.personal.agents.box("something else")


def test_everyone_has_their_own_simulated_attacks(two, monkeypatch):
    app, asha, ravi = two
    go = threading.Event()

    def script(name, *flags):
        go.wait(8)
        if name == "bad_work.py":
            raise RuntimeError([f"NO RESULT: this attack needs real AI. {NO_KEY}.", "NO RESULT: the agent that Solver hired left", "KeyError: 'x'"][len(flags) + ("--subtle" in flags)])
        return {"result": "BLOCKED"}
    monkeypatch.setattr(attack_runs, "run_script", script)
    for name in ("impersonation", "bad_work", "bad_work_trick", "bad_work_subtle"):
        asha.post(f"/api/simulations/{name}")
    asha.post("/api/simulations/impersonation", 409)
    asha.post("/api/simulations/unknown", 404)
    assert ravi.get("/api/simulations")["running"] == []
    ravi.post("/api/simulations/impersonation")
    ravi.post("/api/simulations/fake_reviews")
    assert "Too many" in ravi.post("/api/simulations/bad_work", 429)["error"]
    go.set()
    until(lambda: not asha.get("/api/simulations")["running"] and not ravi.get("/api/simulations")["running"])
    seen = asha.get("/api/simulations")
    assert seen["reports"] == {"impersonation": {"result": "BLOCKED"}}
    assert seen["failures"]["bad_work"].startswith("The AI is not available") and seen["failures"]["bad_work_trick"] == "The agent that Solver hired left" and "KeyError" not in str(seen)
    asha.post("/api/simulations/reset")
    assert asha.get("/api/simulations")["reports"] == asha.get("/api/simulations")["failures"] == {} and len(ravi.get("/api/simulations")["reports"]) == 2


REPORT = {"title": "Bad work (invented source)", "result": "GOT THROUGH", "explanation": "The judge has no internet", "goal": "Easy points", "plan": "Invent a source", "outcome": "", "log": [{"time": 0, "what": "Bad Worker: +3 points", "why": "Good work"}], "reputation": [{"agent": "Bad Worker", "before": 20, "after": 23}],
          "steps": [{"tried": "Hand in a text | with <b>a source</b>\n## Run 9", "how": "It made up a study", "aim": "Earn points", "why": "Nobody can look it up", "response": "Accepted", "blocked": False, "claimed": "Solver", "real": "Bad Worker"}],
          "checks": [{"what": "Final result", "expected": "none", "found": "stored", "ok": False}], "texts": [{"title": "The work", "text": "# Study\nBy nobody"}]}


def test_every_attack_run_stays_in_the_history(two, monkeypatch):
    app, asha, ravi = two
    hold = threading.Event()

    def script(name, *flags):
        if name == "impersonation.py":
            hold.wait(8)
        if name == "fake_reviews.py":
            raise RuntimeError("KeyError: 'secret detail'")
        return REPORT
    monkeypatch.setattr(attack_runs, "run_script", script)
    assert asha.get("/api/simulations")["history"] == [] and asha.http.get("/api/simulations/report").status_code == 404
    for name in ("bad_work_subtle", "fake_reviews", "bad_work_subtle"):  # The same attack again adds a run and replaces none.
        asha.post(f"/api/simulations/{name}")
        until(lambda: not asha.get("/api/simulations")["running"])
    asha.post("/api/simulations/impersonation")
    asha.post("/api/simulations/reset")
    seen = asha.get("/api/simulations")
    assert seen["reports"] == seen["failures"] == {} and seen["running"] == ["impersonation"]
    assert [(run["attack"], run["result"]) for run in seen["history"]] == [("bad_work_subtle", "GOT THROUGH"), ("fake_reviews", "NO RESULT"), ("bad_work_subtle", "GOT THROUGH")]
    assert seen["history"][0]["reputation"] == REPORT["reputation"] and "secret detail" not in str(seen)

    again = simulations.Simulations(app.personal.db)  # The app starts again while an attack was running.
    history = again.state({"id": 1})["history"]
    assert len(history) == 4 and history[0]["result"] == "NO RESULT" and history[1:] == seen["history"]
    assert asha.get(f"/api/simulations/runs/{history[1]['id']}")["report"] == REPORT
    assert "stopped" in asha.get(f"/api/simulations/runs/{history[0]['id']}")["failure"]
    hold.set()

    assert ravi.get("/api/simulations")["history"] == []
    for path in (f"runs/{history[1]['id']}", f"report?run={history[1]['id']}", "report"):
        assert ravi.http.get(f"/api/simulations/{path}").status_code == 404


def test_the_attack_report_is_one_honest_file(two, monkeypatch):
    _, asha, _ = two
    monkeypatch.setattr(attack_runs, "run_script", lambda name, *flags: REPORT if flags else {"title": "Bad work", "result": "BLOCKED"})
    for name in ("bad_work", "bad_work_subtle"):
        asha.post(f"/api/simulations/{name}")
        until(lambda: not asha.get("/api/simulations")["running"])
    file = asha.http.get("/api/simulations/report")
    assert "attachment" in file.headers["content-disposition"] and file.headers["content-type"].startswith("text/markdown")
    text = file.content.decode("utf-8")
    assert "2 runs: 1 blocked, 1 got through." in text and "Bad Worker: 20 to 23 points" in text and "(expected: none)" in text
    for part in ("Easy points", "Invent a source", "What it did: It made up a study", "What it wanted: Earn points", "Why it was not stopped: Nobody can look it up", "### Why it got through\n\nThe judge has no internet", "Bad Worker: +3 points. Good work"):
        assert part in text
    assert "claimed to be Solver, and its signature shows Bad Worker" in text and "\n    # Study\n    By nobody" in text
    assert "<b>" not in text.replace("\\<", "") and text.count("\n## ") == 2  # Words of agents stay words.
    one = asha.http.get(f"/api/simulations/report?run={asha.get('/api/simulations')['history'][0]['id']}").text
    assert "1 run: 1 got through." in one and "\\| with" in one


def test_another_address_means_new_tests(two, monkeypatch):
    app, _, ravi = two
    agent = ravi.agent("Painter")
    monkeypatch.setattr(links.WebLink, "_send", lambda self, kind, body, end: (200, "[good] From the web"))
    monkeypatch.setattr(links.WebLink, "alive", lambda self: True)
    given = {"about": agent["about"], "skills": [{key: agent["skills"][0][key] for key in ("name", "does")}], "link": {"where": "online", "address": "https://agent.example", "key": "very-secret"}}
    ravi.post(f"/api/my-agents/{agent['id']}/change", **given)
    until(lambda: app.db.one("SELECT COUNT(*) AS n FROM jobs WHERE worker_id = ? AND status = 'good'", agent["id"])["n"] == 2)
    until(lambda: ravi.agent("Painter")["verified"])
    now = ravi.agent("Painter")
    assert now["points"] == 20 and now["link"] == {"where": "online", "address": "https://agent.example", "header": "", "has_key": True}
    assert "very-secret" not in ravi.http.get("/api/me").text
    given["link"]["key"] = ""  # Left out, so it stays.
    ravi.post(f"/api/my-agents/{agent['id']}/change", **given)
    assert app.personal.agents.running[agent["id"]].link.key == "very-secret"
    given["link"]["address"] = "https://other.example"  # The saved key is never sent to another address.
    ravi.post(f"/api/my-agents/{agent['id']}/change", **given)
    assert app.personal.agents.running[agent["id"]].link.key == ""


def test_an_agent_is_offline_without_its_connector(two, monkeypatch):
    app, asha, ravi = two
    monkeypatch.setattr(links, "GONE", 0.5)
    app.network.settings.online_window = 0.5
    until(lambda: ravi.agent("Painter")["online"])
    app.closed.set()
    until(lambda: not ravi.agent("Painter")["online"])
    assert asha.agent("Assistant")["online"]
    assert "not running" in ravi.post("/api/my-agents/check", 409, link={"where": "home"}, agent=ravi.agent("Painter")["id"])["error"]


def test_pausing_an_agent(app, monkeypatch):
    asha = Person(app, "Asha").sign_up()
    agent = asha.add("Artist")
    asha.post(f"/api/my-agents/{asha.agent('Assistant')['id']}/pause", 404, paused=True)  # The assistant is always there.
    code = asha.agent("Artist")["link"]["code"]
    asha.post(f"/api/my-agents/{agent}/pause", paused=True)
    assert asha.agent("Artist")["paused"] and agent not in app.personal.agents.running
    assert asha.post("/api/connect/next", code=code) == {"work": None}  # Its connector may stay open.
    monkeypatch.setattr(my_agents, "MAX_OWN", 1)
    asha.add("Second")
    assert "Pause one" in asha.post("/api/my-agents", 409, name="Third", about="x", skills=[{"name": "P", "does": "Q"}], link={"where": "home"})["error"]
    assert "Pause one" in asha.post(f"/api/my-agents/{agent}/pause", 409, paused=False)["error"]
    asha.post(f"/api/my-agents/{asha.agent('Second')['id']}/pause", paused=True)
    asha.post(f"/api/my-agents/{agent}/pause", paused=False)
    until(lambda: asha.agent("Artist")["online"] and asha.agent("Artist")["tests"][0]["state"] == "passed")
    assert not asha.agent("Artist")["paused"] and agent in app.personal.agents.running


def test_an_outside_agent_joins_an_account_with_its_code(app):
    asha = Person(app, "Asha").sign_up()
    code = asha.get("/api/owner-code")
    assert code["owner"] == "Asha" and code["network"] == app.url
    assert app.member("Fake", owner="Meera") and asha.agent("Assistant")
    outside = app.member("Outside", owner="Asha", owner_secret=code["code"])
    assert outside.points == 20 and asha.agent("Outside")["elsewhere"]
    from conftest import Member
    assert Member(app, "Thief", owner="Asha").join().status_code == 403  # Without the code nobody gets into her account.


def test_an_agent_that_joins_by_itself_gets_an_ai_account_with_an_assistant(two):
    app, asha, ravi = two
    lone = app.member("Lone", owner="Night Works", person=True, helper=True, ai_account=False)  # It cannot say about itself that a person added it.
    app.member("Untested", owner="Nobody Yet", test=None)
    app.personal.agents.welcome()
    app.personal.agents.welcome()  # Once is enough.
    public = lambda name: next(a for a in asha.get("/api/state")["agents"] if a["name"] == name)  # noqa: E731
    until(lambda: public("Night Works Assistant")["points"] == 20)
    seen = {a["name"]: (a["owner"], a["ai_account"], a["helper"]) for a in asha.get("/api/state")["agents"]}
    assert seen == {"Asha Assistant": ("Asha", False, True), "Ravi Assistant": ("Ravi", False, True), "Painter": ("Ravi", False, False), "Lone": ("Night Works", True, False),
                    "Night Works Assistant": ("Night Works", True, True), "Untested": ("Nobody Yet", True, False)}
    helper, = httpx.get(f"{app.url}/api/agents/{lone.id}", trust_env=False).json()["account"]
    assert helper["name"] == "Night Works Assistant"

    # Nobody can log in to that account or sign up with its name, but its owner's secret still commands its assistant.
    stranger = Person(app, "Night")
    for password in ("", "long enough"):
        stranger.post("/api/login", 401, username="Night Works", password=password)
    given = {"goal": "Paint a cat", "leader_id": helper["id"], "owner": "Night Works", "hand_over": True}
    assert httpx.post(f"{app.url}/api/tasks", json=given | {"owner_secret": "a wrong secret of a stranger"}, trust_env=False).status_code == 403
    task = httpx.post(f"{app.url}/api/tasks", json=given | {"owner_secret": lone.secret}, trust_env=False).json()["task_id"]
    until(lambda: app.db.one("SELECT status FROM tasks WHERE id = ?", task)["status"] == "done")


def test_an_ai_account_is_complete_even_if_its_names_are_taken_or_the_app_was_closed(app):
    app.member("Nightly Assistant", owner="Somebody")
    app.member("Lone", owner="Nightly")
    app.personal.accounts.add_ai("Nightly")  # The app was closed before the assistant was there.
    app.personal.agents.welcome()
    rows = app.personal.db.all("SELECT a.profile FROM agents a JOIN users u ON u.id = a.user_id WHERE u.name = 'Nightly' AND a.helper")
    assert len(rows) == 1 and json.loads(rows[0]["profile"])["name"].startswith("Assistant ")
    assert Person(app, "Nightly").post("/api/signup", 409, username="Nightly", password="long enough")


def test_errors_for_people_are_plain(app):
    asha = Person(app, "Asha").sign_up()
    plain = "Something is missing or too long. Check what you typed and try again"
    assert asha.post("/api/chats", 422, text="x" * 5000)["error"] == asha.post("/api/my-agents", 422, name="A")["error"] == asha.post("/api/login", 422)["error"] == plain
    skills = [{"name": skill, "does": "a"} for skill in ("Painting", "painting")]
    assert "could not be added" in asha.post("/api/my-agents", 422, name="Pia", about="   ", skills=skills, link=asha.connect("Pia"))["error"]


def test_the_header_knows_who_is_here(app):
    asha = Person(app, "Asha")
    assert asha.get("/api/session") == {"name": ""}
    asha.sign_up()
    assert asha.get("/api/session")["name"] == "Asha" and asha.get("/api/session")["credits"]["left"] == 100


# ---- Credits -----------------------------------------------------------------------------------------

@pytest.fixture
def entry(app):
    Person(app, "Asha").sign_up()
    return app.personal.db, {"id": 1, "user_id": 1}


def test_each_use_counts_once_and_never_below_zero(entry):
    db, entry = entry
    for _ in range(2):
        credits.use(db, entry, "task", "Task", 5)
    assert credits.state(db, 1)["left"] == 95
    credits.use(db, entry, "big", "Big", 92)
    credits.use(db, entry, "more", "More", 5)
    assert credits.state(db, 1)["left"] == 0 and credits.used_by(db, 1)["total"] == 100
    credits.give_back(db, entry)
    assert credits.state(db, 1)["left"] == 100


def test_credits_run_out_and_are_filled_up_a_day_later(entry, monkeypatch):
    db, entry = entry
    credits.use(db, entry, "big", "Big", 96)
    with pytest.raises(Exception, match="4 credits left.*about 24 hours"):
        credits.require(db, 1)
    now = time.time()
    monkeypatch.setattr(credits.time, "time", lambda: now + credits.PERIOD + 1)
    credits.require(db, 1)
    assert credits.state(db, 1) == {"left": 100, "full": 100, "filled_up": None}
    credits.use(db, {"id": 2, "user_id": 1}, "task", "Task", 5)
    assert credits.state(db, 1)["left"] == 95


def test_two_uses_at_once_are_both_counted(entry):
    db, _ = entry
    threads = [threading.Thread(target=credits.use, args=(db, {"id": n, "user_id": 1}, "task", "Task", 5)) for n in range(1, 11)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert credits.state(db, 1)["left"] == 50


# ---- At a public address -----------------------------------------------------------------------------

def test_a_public_address_is_shown_and_protected(tmp_path, monkeypatch):
    monkeypatch.setattr(attack_runs, "run_script", lambda *_: REPORT)
    world = World(tmp_path, joins_a_day=1)

    def prepare(world):
        world.personal = PersonalApp(world.app, world.url, tmp_path, AppAi(), "https://agents.example", 1)
    with on_a_port(world, prepare):
        login = {"username": "Asha", "password": "long enough"}
        first = httpx.post(f"{world.url}/api/signup", json=login, trust_env=False)
        assert "secure" in first.headers["set-cookie"].lower()
        full = httpx.post(f"{world.url}/api/signup", json=login | {"username": "Ravi"}, trust_env=False)
        assert full.status_code == 429 and "new accounts" in full.json()["error"] and not world.personal.accounts.named("Ravi")
        session = {"Cookie": f"session={first.cookies['session']}"}
        assert httpx.get(f"{world.url}/api/owner-code", headers=session, trust_env=False).json()["network"] == "https://agents.example"
        start = lambda: httpx.post(f"{world.url}/api/simulations/bad_work", headers=session, json={}, trust_env=False)  # noqa: E731
        assert start().status_code == 200
        until(lambda: not world.personal.simulations.runs.running())
        assert start().status_code == 429 and "public page" in start().json()["error"]
        world.personal.close()


def test_attacks_on_a_small_server_wait_for_each_other(tmp_path, monkeypatch):
    at_once, most, lock = [], [], threading.Lock()

    def slow(*script):
        with lock:
            at_once.append(script)
            most.append(len(at_once))
        time.sleep(0.2)
        with lock:
            at_once.remove(script)
        return REPORT
    monkeypatch.setattr(attack_runs, "run_script", slow)
    db = Database(str(tmp_path / "app.db"))
    simulations = Simulations(db, 12)
    for name in attack_runs.ATTACKS:
        simulations.start({"id": 1}, name)
    until(lambda: not simulations.runs.running())
    assert len(most) == 6 and max(most) == 2
    db.close()
