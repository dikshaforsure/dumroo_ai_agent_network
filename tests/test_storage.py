"""The storage in PostgreSQL, against a real one. Set TEST_STORAGE_URL to an empty test database, because its contents are deleted. Otherwise these tests are skipped."""
import os
import socket
import sqlite3
import subprocess
import sys
import time

import psycopg
import pytest
from conftest import ROOT
from test_programs import NO_KEY, start, wait

import storage
from network.db import Database
from storage import Storage

URL = os.environ.get("TEST_STORAGE_URL", "")
needs_postgres = pytest.mark.skipif(not URL, reason="TEST_STORAGE_URL is not set")


def table(path, rows=()):
    database = Database(str(path), "CREATE TABLE IF NOT EXISTS notes (text TEXT)")
    with database.transaction():
        for text in rows:
            database.add("notes", text=text)
    return database


def notes(database):
    return [row["text"] for row in database.all("SELECT text FROM notes")]


@pytest.fixture
def empty():
    with psycopg.connect(URL) as database:
        database.execute("DROP SCHEMA IF EXISTS agent_network CASCADE")


def begin(folder, rows=()):
    """A start of the app in this folder."""
    folder.mkdir(exist_ok=True)
    kept = Storage(URL, folder)
    kept.restore()
    kept.databases = {"app.db": table(folder / "app.db", rows)}
    return kept


@needs_postgres
def test_everything_comes_back_on_a_new_server(empty, tmp_path):
    first = begin(tmp_path / "one", ["Hello", "नमस्ते"])
    (tmp_path / "one" / "agents" / "user1").mkdir(parents=True)
    (tmp_path / "one" / "agents" / "user1" / "poet.key").write_bytes(b"\x00\xffkey")
    (tmp_path / "one" / "notes.txt").write_text("not ours")
    assert first.save()

    second = begin(tmp_path / "two")
    assert notes(second.databases["app.db"]) == ["Hello", "नमस्ते"]
    assert (tmp_path / "two" / "agents" / "user1" / "poet.key").read_bytes() == b"\x00\xffkey" and not (tmp_path / "two" / "notes.txt").exists()

    (tmp_path / "two" / "agents" / "user1" / "poet.key").unlink()  # What is deleted stays deleted.
    assert second.save()
    begin(tmp_path / "three")
    assert not (tmp_path / "three" / "agents").exists()


@needs_postgres
def test_an_old_server_cannot_save_over_a_newer_one(empty, tmp_path):
    old = begin(tmp_path / "one", ["old"])
    assert old.save()
    new = begin(tmp_path / "two", ["new"])
    assert new.save()
    with old.databases["app.db"].transaction():
        old.databases["app.db"].add("notes", text="too late")
    assert not old.save() and not old.save()
    assert notes(begin(tmp_path / "three").databases["app.db"]) == ["old", "new"]


@needs_postgres
def test_it_saves_only_what_changed_and_never_half_a_change(empty, tmp_path):
    kept = begin(tmp_path / "one", ["first"])
    assert kept.save()

    def saved():
        with psycopg.connect(URL) as database:
            return database.execute("SELECT saved FROM agent_network.files WHERE path = 'app.db'").fetchone()[0]
    before = saved()
    assert kept.save() and saved() == before
    kept.keep(app=kept.databases["app.db"])
    kept.close()  # The last save, without waiting for the next one in the background.
    assert saved() == before
    kept.databases["app.db"].run("INSERT INTO notes VALUES ('second')")
    kept.databases["app.db"].connection.commit()
    kept.close()
    assert saved() > before


@needs_postgres
def test_forget_empties_the_storage(empty, tmp_path):
    kept = begin(tmp_path / "one", ["first"])
    assert kept.save()
    kept.forget()
    assert notes(begin(tmp_path / "two").databases["app.db"]) == []


@needs_postgres
def test_accounts_and_agents_survive_a_server_that_loses_its_files(empty, tmp_path):
    login = {"username": "Asha", "password": "long enough"}
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    with start(tmp_path / "one", STORAGE_URL=URL) as (http, _):
        assert http.post("/api/signup", json=login).status_code == 200
        code, agent = http.get("/api/owner-code").json(), http.get("/api/me").json()["agents"][0]["id"]

        def stored():
            with psycopg.connect(URL) as database:
                return database.execute("SELECT 1 FROM agent_network.files WHERE path = 'app.db' AND position(convert_to('Asha', 'UTF8') IN content) > 0").fetchone()
        end = time.time() + storage.SAVE_EVERY + 10
        while not stored():
            assert time.time() < end, "It was not saved"
            time.sleep(0.5)
    with start(tmp_path / "two", STORAGE_URL=URL) as (http, log):  # The first one was killed, and its folder is not used again.
        assert http.post("/api/login", json=login).status_code == 200
        assert http.get("/api/owner-code").json()["code"] == code["code"]
        mine, = wait(lambda: [a for a in http.get("/api/me").json()["agents"] if a["online"]])  # Its key is there, or it could not sign.
        assert mine["id"] == agent and "files restored" in log.read_text(encoding="utf-8")


STOPPED_BY_THE_SERVER = """
import signal, sys, threading, time
sys.path.insert(0, {root!r})
import run
sys.argv = ["run.py", "--port", {port!r}, "--data", {data!r}]
def stop():
    while run.signal.getsignal(signal.SIGTERM) != signal.default_int_handler:
        time.sleep(0.05)
    time.sleep(1)
    signal.raise_signal(signal.SIGTERM)
threading.Thread(target=stop, daemon=True).start()
run.main()
"""


@needs_postgres
def test_a_server_that_stops_the_app_gets_a_last_save(empty, tmp_path):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = str(free.getsockname()[1])
    program = STOPPED_BY_THE_SERVER.format(root=str(ROOT), port=port, data=str(tmp_path / "data"))
    began = time.time()
    done = subprocess.run([sys.executable, "-c", program], env=NO_KEY | {"STORAGE_URL": URL}, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0 and time.time() - began < storage.SAVE_EVERY, done.stderr[-1500:]
    with psycopg.connect(URL) as database:
        assert {"app.db", "network.db"} <= {path for path, in database.execute("SELECT path FROM agent_network.files")}


def test_without_the_database_nothing_is_saved(monkeypatch, tmp_path, capsys):
    """An empty app must never replace good data that could not be read."""
    monkeypatch.setattr(storage, "PATIENCE", -1)
    kept = Storage("postgresql://nobody:private-word@127.0.0.1:1/none", tmp_path)
    kept.restore()
    kept.keep(app=table(tmp_path / "app.db", ["new"]))
    assert not kept.thread and not kept.save()
    said = capsys.readouterr().out
    assert "NOT AVAILABLE" in said and "private-word" not in said


def test_being_online_is_no_reason_to_save(tmp_path):
    connection = sqlite3.connect(tmp_path / "network.db")
    connection.executescript("CREATE TABLE agents (name TEXT, last_seen REAL); CREATE TABLE nonces (nonce TEXT); INSERT INTO agents VALUES ('Poet', 1)")
    mark = lambda: storage._mark("network.db", connection.serialize())  # noqa: E731
    first = mark()
    connection.executescript("UPDATE agents SET last_seen = 99; INSERT INTO nonces VALUES ('x')")
    assert mark() == first
    connection.executescript("UPDATE agents SET name = 'Rhymer'")
    assert mark() != first
    connection.close()
