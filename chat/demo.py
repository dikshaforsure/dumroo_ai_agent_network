"""A demo account with finished chats and attack reports, so that visitors can look around without using up AI.

python -m chat.demo NAME     saves the account NAME from this computer to examples/demo_account.json, without its password and keys

A server with DEMO_PASSWORD gets the account at its start. Whatever is there already stays as it is.
"""
import json
import sys
import time
from pathlib import Path

import httpx

from network.config import Refused
from network.db import Database

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "examples" / "demo_account.json"
CHAT, ENTRY = ("title", "updated"), ("text", "lead_id", "status", "reply", "view", "time")
USE, RUN = ("what", "words", "credits", "time"), ("attack", "report", "failure", "started", "finished", "shown")


def saved(db: Database, name: str) -> dict:
    """Only finished work. A task's number is left out, because it means another task in another network."""
    user = db.one("SELECT id, name FROM users WHERE name = ?", name)
    if not user:
        raise SystemExit(f"There is no account called {name}")

    def rows(table: str, fields: tuple, where: str, value) -> list[dict]:
        return db.all(f"SELECT id, {', '.join(fields)} FROM {table} WHERE {where} ORDER BY id", value)
    chats = [{field: chat[field] for field in CHAT} | {"entries": [
        {field: entry[field] for field in ENTRY} | {"view": _only_team(json.loads(entry["view"])), "uses": db.all(f"SELECT {', '.join(USE)} FROM uses WHERE entry_id = ?", entry["id"])}
        for entry in rows("entries", ENTRY, "status NOT IN ('reading', 'running') AND chat_id = ?", chat["id"])]}
        for chat in rows("chats", CHAT, "user_id = ?", user["id"])]
    runs = [{field: run[field] for field in RUN} for run in rows("attack_runs", RUN, "finished IS NOT NULL AND person = ?", user["id"])]
    agents = [json.loads(row["profile"]) for row in db.all("SELECT profile FROM agents WHERE user_id = ? AND NOT helper", user["id"])]
    return {"name": user["name"], "chats": chats, "attack_runs": runs, "agents": [{field: agent[field] for field in ("name", "about", "skills")} for agent in agents]}


def _only_team(view: dict) -> dict:
    """The app's copy of a task names every agent on the network. Other people's agents that had no part in it stay out of the file."""
    if not view:
        return view
    team = {view["leader"], *(name for job in view["jobs"] for name in (job["worker"], job["hirer"]))}
    return view | {part: {name: value for name, value in view[part].items() if name in team} for part in ("agents", "ids")}


def add(app, password: str, key: str = "", file: Path = FILE, waits: tuple = (0, 30, 60, 120)) -> None:
    """Add what is missing, and try again if something isn't awake yet."""
    problem = ""
    for wait in waits:
        time.sleep(wait)
        try:
            return _add(app, password, key, json.loads(file.read_text(encoding="utf-8")))
        except NotOurs as refusal:
            return print(f"The demo account was not added: {refusal}", flush=True)
        except (Refused, httpx.HTTPError, OSError) as error:
            problem = getattr(error, "reason", "") or type(error).__name__
    print(f"The demo account is not complete: {problem}", flush=True)


class NotOurs(Exception):
    """Somebody else has an account with that name."""


def _add(app, password: str, key: str, given: dict) -> None:
    """`key` opens the account's own agents at their web addresses. Their points are not copied: they take their entry test."""
    if app.accounts.named(given["name"]):
        try:
            user = app.accounts.log_in(given["name"], password)
        except Refused as refusal:
            raise NotOurs(refusal.reason) from None
    else:
        user = app.sign_up(given["name"], password)
    app.accounts.shared = user["name"]
    if not app.db.one("SELECT 1 FROM chats WHERE user_id = ?", user["id"]):
        _add_history(app.db, user, given)
    there = {agent["name"] for agent in app.agents.of(user)}
    for agent in given["agents"]:
        if agent["name"] not in there and key:
            app.agents.add_own(user, agent | {"link": {"where": "online", "address": agent["address"], "key": key, "header": ""}})


def _add_history(db: Database, user: dict, given: dict) -> None:
    def new(table: str, row: dict) -> int:
        db.add(table, **row)
        return db.one("SELECT last_insert_rowid() AS id")["id"]
    with db.transaction():
        for chat in given["chats"]:
            chat_id = new("chats", {field: chat[field] for field in CHAT} | {"user_id": user["id"]})
            for entry in chat["entries"]:
                entry_id = new("entries", {field: entry[field] for field in ENTRY} | {"chat_id": chat_id, "user_id": user["id"]})
                for use in entry["uses"]:
                    new("uses", use | {"entry_id": entry_id, "user_id": user["id"]})
        for run in given["attack_runs"]:
            new("attack_runs", run | {"person": user["id"]})


if __name__ == "__main__":
    account, online = saved(Database(str(ROOT / "data" / "app.db"), ""), sys.argv[1]), "https://dumroo-ai-agents.onrender.com"
    for own in account["agents"]:
        own["address"] = f"{online}/{own['name'].lower()}"
    FILE.write_text(json.dumps(account, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{FILE.name}: {len(account['chats'])} chats, {len(account['attack_runs'])} attack reports, {len(account['agents'])} agents")
