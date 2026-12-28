"""The demo account on a server: finished work without any AI, made once, and never in place of something else."""
import json
import re

import pytest
import test_chat
from test_chat import Person, until

from chat import demo, links

PASSWORD = "only for this test"
app = test_chat.app  # the running app with its stand-in AI


@pytest.fixture
def web(monkeypatch):
    """The demo account's own agent at its web address."""
    monkeypatch.setattr(links.WebLink, "_send", lambda self, kind, body, end: (200, json.dumps({"answer": "[good] Finished work"})))


def visitor(app):
    person = Person(app, "Demo")
    person.post("/api/login", username="Demo", password=PASSWORD)
    return person


def test_the_file_holds_nothing_private():
    text = demo.FILE.read_text(encoding="utf-8")
    assert not re.search(r"@\w+\.\w|gsk_|nvapi-|AIza|owner_secret|\"(code|key|salt|password)\"|C:\\\\", text)
    for chat in json.loads(text)["chats"]:
        view = json.loads(json.dumps(chat["entries"][0]["view"]))
        team = {view["leader"], *(job["worker"] for job in view["jobs"]), *(job["hirer"] for job in view["jobs"])}
        assert set(view["agents"]) == set(view["ids"]) == team  # No names of people who had nothing to do with it.


def test_a_visitor_sees_the_finished_work_and_can_send_something(app, web):
    demo.add(app.personal, PASSWORD, "an access key")
    asked, person = len(app.mind.asked), visitor(app)
    me = person.get("/api/me")
    assert len(me["chats"]) == 8 and me["credits"]["left"] == 100
    quiz = next(e for e in (person.last(chat["id"]) for chat in me["chats"]) if "percentages" in e["text"] and len(e["team"]) == 4)
    assert [a["name"] for a in quiz["team"]] == ["Assistant", "Writer", "Solver", "Translator"] and quiz["verdict"]["score"] == 5 and quiz["used"]["total"] == 14
    attacks = person.get("/api/simulations")["history"]
    assert {(run["attack"], run["result"]) for run in attacks} == {("fake_reviews", "BLOCKED"), ("bad_work", "BLOCKED"), ("fake_reviews_collude", "GOT THROUGH")}
    assert person.get(f"/api/simulations/runs/{attacks[0]['id']}")["report"] and len(app.mind.asked) == asked  # Reading needs no AI.
    until(lambda: person.agent("Poet")["points"] == 20)  # From its own entry test here. Points are never copied.
    assert person.agent("Poet")["main"]
    assert person.ends(person.send())["status"] == "done"


def test_the_next_start_changes_nothing(app, web):
    demo.add(app.personal, PASSWORD, "an access key")
    everything = lambda: [app.personal.db.all(f"SELECT * FROM {table}") for table in ("users", "chats", "entries", "uses", "attack_runs", "agents")]  # noqa: E731
    before = everything()
    demo.add(app.personal, PASSWORD, "an access key")
    assert everything() == before


def test_a_strangers_account_with_that_name_stays_untouched(app, capsys):
    stranger = Person(app, "Demo").sign_up()
    demo.add(app.personal, PASSWORD, "an access key")
    assert stranger.get("/api/me")["chats"] == [] and stranger.get("/api/simulations")["history"] == []
    assert "not added" in capsys.readouterr().out


def test_one_visitor_cannot_spoil_it_for_the_others(app, web):
    demo.add(app.personal, PASSWORD, "an access key")
    person = visitor(app)
    poet, before = person.agent("Poet")["id"], app.personal.db.all("SELECT * FROM agents")
    link, skills = {"where": "online", "address": "https://example.com"}, [{"name": "Poems", "does": "Writes poems"}]
    for path, body in (("", {"name": "Other", "about": "Other", "skills": skills, "link": link}), (f"/{poet}/change", {"about": "Other", "skills": skills, "link": link}),
                       (f"/{poet}/pause", {"paused": True}), (f"/{poet}/main", {}), ("/check", {"link": link, "agent": poet}), ("/code", {})):
        person.post(f"/api/my-agents{path}", 403, **body)
    assert app.personal.db.all("SELECT * FROM agents") == before
    for _ in range(7):
        person.post("/api/login", 401, username="Demo", password="a wrong password")
    visitor(app)  # Nobody is locked out.


def test_a_visitor_can_ask_for_another_test_when_an_agent_failed(app, web):
    demo.add(app.personal, PASSWORD, "an access key")
    person = visitor(app)
    poet = person.agent("Poet")["id"]
    until(lambda: person.agent("Poet")["points"] == 20)
    person.post(f"/api/my-agents/{poet}/test", 409)  # Nothing is left to test.
    app.db.run("UPDATE agents SET verified = '[]' WHERE id = ?", poet)
    app.db.run("UPDATE jobs SET status = 'bad' WHERE worker_id = ?", poet)
    person.post(f"/api/my-agents/{poet}/test")
    until(lambda: app.db.one("SELECT verified FROM agents WHERE id = ?", poet)["verified"] != "[]")


def test_an_agent_that_sleeps_is_asked_again(app, web, monkeypatch):
    awake, first = links.WebLink._send, [(503, "")]
    monkeypatch.setattr(links.WebLink, "_send", lambda *all: first.pop() if first else awake(*all))
    demo.add(app.personal, PASSWORD, "an access key", waits=(0, 0))
    assert visitor(app).agent("Poet")["name"] == "Poet" and app.personal.db.one("SELECT COUNT(*) AS n FROM chats")["n"] == 8
