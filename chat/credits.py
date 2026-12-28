"""Usage, as in other AI apps. Everyone has the same number of credits, and they are filled up again a day after the first use.

What is left is never stored: it is what one period gives, minus the uses recorded in it.
"""
import time

from network.config import Refused
from network.db import Database

FULL = 100
PERIOD = 86400
TASK, JOB, REPLY = 5, 3, 1  # starting a task, each job that an agent does in it, a direct reply


def state(db: Database, user_id: int) -> dict:
    period = db.one("SELECT period FROM users WHERE id = ?", user_id)["period"]
    if time.time() >= period + PERIOD:
        return {"left": FULL, "full": FULL, "filled_up": None}
    used = db.one("SELECT COALESCE(SUM(credits), 0) AS n FROM uses WHERE user_id = ? AND time >= ?", user_id, period)["n"]
    return {"left": FULL - used, "full": FULL, "filled_up": period + PERIOD}


def require(db: Database, user_id: int) -> None:
    now = state(db, user_id)
    if now["left"] < TASK:
        hours = max(1, round((now["filled_up"] - time.time()) / 3600))
        raise Refused(402, f"You have {now['left']} credits left, and a task needs at least {TASK}. They are filled up in about {hours} {'hour' if hours == 1 else 'hours'}")


def use(db: Database, entry: dict, what: str, words: str, credits: int) -> None:
    """Record one use. The same thing is never counted twice, and the credits never go below 0."""
    with db.transaction():
        if db.one("SELECT 1 FROM uses WHERE entry_id = ? AND what = ?", entry["id"], what):
            return
        now = state(db, entry["user_id"])
        if now["filled_up"] is None:
            db.run("UPDATE users SET period = ? WHERE id = ?", time.time(), entry["user_id"])
        db.add("uses", entry_id=entry["id"], user_id=entry["user_id"], what=what, words=words, credits=min(credits, now["left"]), time=time.time())


def give_back(db: Database, entry: dict) -> None:
    with db.transaction():
        db.run("UPDATE uses SET credits = 0 WHERE entry_id = ?", entry["id"])


def used_by(db: Database, entry_id: int) -> dict:
    items = db.all("SELECT words, credits FROM uses WHERE entry_id = ? ORDER BY time, rowid", entry_id)
    return {"total": sum(item["credits"] for item in items), "items": items}
