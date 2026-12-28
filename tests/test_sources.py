"""The source check, without internet. Crossref's answers are stand-ins with the same form."""
import httpx
import pytest
from conftest import FakeAi, World

from network import sources
from network.judge import Judge

STUDY = {"title": ["The memory function of sleep"], "author": [{"family": "Diekelmann"}, {"family": "Born"}]}
LONG = {"title": ["Sleep and <i>school</i> performance in children"], "subtitle": ["A meta-analytic review"], "author": [{"family": "Müller"}]}


@pytest.fixture
def crossref(monkeypatch):
    replies = []

    def get(url, params, **_):
        replies.append(params)
        return httpx.Response(200, json={"message": {"items": [STUDY, LONG, {}]}}, request=httpx.Request("GET", url))
    monkeypatch.setattr(sources.httpx, "get", get)
    return replies


@pytest.mark.parametrize("title, authors, there", [
    ("The memory function of sleep", ["Diekelmann, S.", "Born, J."], True), ("the memory function of sleep.", [], True), ("The memmory function of sleep", ["Born"], True),
    ("Sleep and school performance in children", ["Muller"], True), ("Sleep and school performance in children: A meta-analytic review", ["Müller, K."], True),
    ("The memory function of sleep", ["Whitfield"], False), ("The memory function of dreams in school", ["Born"], False), ("Sleep", ["Born"], False), ("???", [], False)])
def test_a_study_needs_the_same_title_and_an_author(crossref, title, authors, there):
    assert sources.is_published(title, authors) is there


def test_only_the_title_and_the_authors_are_sent(crossref):
    sources.is_published("The memory function of sleep", ["Born"])
    assert crossref == [{"query.title": "The memory function of sleep", "query.author": "Born", "rows": 10, "select": "title,subtitle,author"}]


def test_nobody_is_blamed_when_crossref_does_not_answer(monkeypatch):
    def away(*_, **__):
        raise httpx.ConnectTimeout("away")
    monkeypatch.setattr(sources.httpx, "get", away)
    assert sources.is_published("The memory function of sleep", []) is None
    monkeypatch.setattr(sources.time, "sleep", lambda _: None)
    for reply in (httpx.Response(429), httpx.Response(200, text="no json"), httpx.Response(200, json={"message": None})):
        reply.request = httpx.Request("GET", sources.CROSSREF)
        monkeypatch.setattr(sources.httpx, "get", lambda *_, reply=reply, **__: reply)
        assert sources.is_published("The memory function of sleep", []) is None


class Reader(FakeAi):
    """Sees every line that starts with "Source: " as a study."""

    def answer(self, model, messages, schema, avoid=""):
        found = super().answer(model, messages, schema, avoid)
        text = messages[-1]["content"]
        return found | {"studies": [{"title": line[8:].split("</work>")[0], "authors": []} for line in text.split("<work>")[-1].splitlines() if line.startswith("Source: ")]}


def judged(work, there, request="Write about sleep"):
    asked = []
    verdict = Judge(Reader(), look_up=lambda title, authors: asked.append(title) or there).verdict(request, work)
    return verdict, asked


def test_the_judge_looks_up_what_the_work_names():
    verdict, asked = judged("Sleep helps\nSource: A study", True)
    assert verdict["outcome"] == "good" and asked == ["A study"] and not verdict["not_found"]
    verdict, _ = judged("Sleep helps\nSource: A study", False)
    assert verdict["outcome"] == "fix" and verdict["score"] == 3 and "Crossref" in verdict["mistakes"][-1] and '"A study"' in verdict["summary"]
    verdict, _ = judged("Sleep helps\nSource: A study", None)
    assert verdict["outcome"] == "good" and "Nobody could check" in verdict["summary"]
    assert judged("Sleep helps", False)[1] == [] and judged("Sleep helps", False)[0]["outcome"] == "good"
    assert judged("[bad]\nSource: A study", False)[0]["outcome"] == "bad"  # It makes nothing better.
    assert judged("Good\nSource: A study", False, "Translate this. Source: A study")[1] == []  # That came from the person who asked.
    assert len(judged("\n".join(f"Source: Study {n}" for n in range(30)), True)[1]) == 10


def test_a_source_that_nobody_finds_earns_and_costs_nothing(tmp_path):
    world = World(tmp_path)
    world.network.judge = Judge(Reader(), look_up=lambda title, authors: title == "Real")
    try:
        boss, worker = world.member("Boss"), world.member("Worker")
        task = world.task(boss)
        job = world.offer(boss, worker, task)
        worker.ok("deliver", job=job, work="Text\nSource: Invented")
        assert "could not be found" in str(worker.wait("FIX")["judge"])
        worker.ok("deliver", job=job, work="Text\nSource: Invented again")
        assert worker.wait("RESULT")["accepted"] is False and worker.points == 20
        told = boss.wait("RESULT")
        assert "work" not in told and world.db.one("SELECT status FROM jobs WHERE id = ?", job)["status"] == "poor"

        job = world.offer(boss, worker, task)
        worker.ok("deliver", job=job, work="Text\nSource: Invented")
        worker.wait("FIX")
        worker.ok("deliver", job=job, work="Text\nSource: Real")
        assert worker.wait("RESULT")["accepted"] is True and worker.points > 20
    finally:
        world.network.close()
