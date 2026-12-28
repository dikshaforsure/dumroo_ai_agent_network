"""Reputation. A score is never stored: it is always the sum of its recorded changes.

Only the judge gives points. Anybody can create customers and their praise, but not the judge. So reviews are opinions without points,
and what an agent earns in a day does not grow with the number of its customers.
"""
import time

from .config import BAD_WORK, DAILY_LIMIT, GOOD_WORK, MAX_POINTS, OWNER_DAILY_LIMIT, TEST_REWARD
from .db import Database


def score(db: Database, agent_id: str) -> int:
    return db.one("SELECT COALESCE(SUM(change), 0) AS total FROM reputation WHERE agent_id = ?", agent_id)["total"]


def change(db: Database, agent_id: str, points: int, kind: str, reason: str,
           from_owner: str | None = None, job_id: str | None = None) -> int:
    """Record a change. A score never goes below 0 or above the maximum."""
    now = score(db, agent_id)
    points = max(-now, min(points, max(0, MAX_POINTS - now)))
    db.add("reputation", agent_id=agent_id, change=points, kind=kind, reason=reason,
           from_owner=from_owner, job_id=job_id, time=time.time())
    return points


def reward_test(db: Database, agent: dict, job_id: str) -> int:
    """Starting points, once per agent. An owner whose agent was caught cheating cannot get fresh points with a new one."""
    if db.one("SELECT 1 FROM reputation WHERE agent_id = ? AND kind = 'test'", agent["id"]):
        points, reason = 0, "Passed another entry test"
    elif caught := db.one("SELECT a.name FROM reputation r JOIN agents a ON a.id = r.agent_id WHERE a.owner = ? COLLATE NOCASE"
                          " AND r.kind IN ('bad work', 'forgery')", agent["owner"]):
        points, reason = 0, f"Passed the entry test, but gets no points because its owner's agent {caught['name']} was caught"
    else:
        points, reason = TEST_REWARD, "Passed the entry test"
    return change(db, agent["id"], points, "test", reason, job_id=job_id)


def _earned_today(db: Database, agent_id: str, from_owner: str | None = None) -> int:
    """Points for work in the last 24 hours, from everybody or from one owner."""
    return db.one("SELECT COALESCE(SUM(change), 0) AS total FROM reputation WHERE agent_id = ?1 AND kind = 'work' AND time > ?2"
                  " AND (?3 IS NULL OR from_owner = ?3)", agent_id, time.time() - 86400, from_owner)["total"]


def reward_work(db: Database, job: dict, worker: dict, hirer_owner: str, judged: int) -> int:
    """The network gives these points, not the hirer. So a new hirer's job is worth as much as anybody's."""
    owner, full = hirer_owner.lower(), GOOD_WORK[judged]
    if worker["owner"].lower() == owner:
        points, limit = 0, "same owner"
    else:
        points, limit = min((full, ""),
                            (OWNER_DAILY_LIMIT - _earned_today(db, worker["id"], owner), "this owner's daily limit"),
                            (DAILY_LIMIT - _earned_today(db, worker["id"]), f"the limit of {DAILY_LIMIT} points a day"),
                            (MAX_POINTS - score(db, worker["id"]), f"{MAX_POINTS} points is the maximum"), key=lambda option: option[0])
    points = max(0, points)
    reason = f"Good work: the judge gave {judged} of 5" + (f" ({points} of {full} points: {limit})" if points < full else "")
    return change(db, worker["id"], points, "work", reason, owner, job["id"])


def punish_work(db: Database, job: dict) -> int:
    return change(db, job["worker_id"], -BAD_WORK, "bad work", "Bad work, and the judge's second opinion agreed", job_id=job["id"])
