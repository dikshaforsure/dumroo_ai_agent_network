"""Reputation. A score is never stored: it is always the sum of its recorded changes."""
import time

from .config import BAD_WORK, GOOD_WORK, OWNER_DAILY_LIMIT, REVIEW_POINTS, TEST_REWARD
from .db import Database


def score(db: Database, agent_id: str) -> int:
    return db.one("SELECT COALESCE(SUM(change), 0) AS total FROM reputation WHERE agent_id = ?", agent_id)["total"]


def change(db: Database, agent_id: str, points: int, kind: str, reason: str,
           from_owner: str | None = None, job_id: str | None = None) -> int:
    """Record a change. A score never goes below 0."""
    points = max(points, -score(db, agent_id))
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


def _owner_allowance(db: Database, agent: dict, from_owner: str) -> int:
    """How many more points this owner may add to this agent today."""
    if agent["owner"].lower() == from_owner.lower():
        return 0
    earned = db.one(
        "SELECT COALESCE(SUM(change), 0) AS total FROM reputation WHERE agent_id = ? AND from_owner = ?"
        " AND change > 0 AND time > ?", agent["id"], from_owner.lower(), time.time() - 86400)
    return max(0, OWNER_DAILY_LIMIT - earned["total"])


def reward_work(db: Database, job: dict, worker: dict, hirer_owner: str, judged: int) -> int:
    points = min(GOOD_WORK[judged], _owner_allowance(db, worker, hirer_owner))
    reason = f"Good work: the judge gave {judged} of 5"
    if not points:
        reason += " (no points: same owner, or this owner's daily limit is used)"
    return change(db, worker["id"], points, "work", reason, hirer_owner.lower(), job["id"])


def punish_work(db: Database, job: dict) -> int:
    return change(db, job["worker_id"], -BAD_WORK, "bad work", "Bad work, and the judge's second opinion agreed", job_id=job["id"])


def apply_review(db: Database, job: dict, worker: dict, reviewer: str, from_owner: str, stars: int) -> int:
    points = REVIEW_POINTS[stars]
    if worker["owner"].lower() == from_owner.lower():
        points = 0
    elif points > 0:
        points = min(points, _owner_allowance(db, worker, from_owner))
    elif points < 0:  # One hostile owner can only do limited harm too.
        lost = db.one("SELECT COALESCE(-SUM(change), 0) AS total FROM reputation WHERE agent_id = ? AND from_owner = ? AND kind = 'review'"
                      " AND change < 0 AND time > ?", worker["id"], from_owner.lower(), time.time() - 86400)["total"]
        points = -min(-points, max(0, OWNER_DAILY_LIMIT - lost))
    return change(db, worker["id"], points, "review", f"{stars}-star review from {reviewer}", from_owner.lower(), job["id"])
