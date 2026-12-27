"""Reputation. A score is never stored: it is always the sum of its recorded changes."""
import time

from .config import BAD_WORK, GOOD_WORK, OWNER_DAILY_LIMIT, REVIEW_POINTS, STAKE
from .db import Database


def score(db: Database, agent_id: str) -> int:
    return db.one("SELECT COALESCE(SUM(change), 0) AS total FROM reputation WHERE agent_id = ?", agent_id)["total"]


def standing(db: Database, agent_id: str) -> int:
    """Score plus points currently at stake, so accepting a job does not look like losing trust."""
    staked = db.one("SELECT COALESCE(SUM(stake), 0) AS total FROM jobs WHERE worker_id = ? AND status = 'accepted'", agent_id)
    return score(db, agent_id) + staked["total"]


def change(db: Database, agent_id: str, points: int, kind: str, reason: str,
           from_owner: str | None = None, job_id: str | None = None) -> int:
    """Record a change. A score never goes below 0."""
    points = max(points, -score(db, agent_id))
    db.add("reputation", agent_id=agent_id, change=points, kind=kind, reason=reason,
           from_owner=from_owner, job_id=job_id, time=time.time())
    return points


def _owner_allowance(db: Database, agent: dict, from_owner: str) -> int:
    """How many more points this owner may add to this agent today."""
    if agent["owner"].lower() == from_owner.lower():
        return 0
    earned = db.one(
        "SELECT COALESCE(SUM(change), 0) AS total FROM reputation WHERE agent_id = ? AND from_owner = ?"
        " AND change > 0 AND time > ?", agent["id"], from_owner.lower(), time.time() - 86400)
    return max(0, OWNER_DAILY_LIMIT - earned["total"])


def take_stake(db: Database, job: dict) -> None:
    change(db, job["worker_id"], -STAKE, "stake", "Staked on a job", job_id=job["id"])
    db.run("UPDATE jobs SET stake = ? WHERE id = ?", STAKE, job["id"])


def return_stake(db: Database, job: dict, reason: str) -> None:
    if job["stake"]:
        change(db, job["worker_id"], job["stake"], "stake", reason, job_id=job["id"])
        db.run("UPDATE jobs SET stake = 0 WHERE id = ?", job["id"])


def reward_work(db: Database, job: dict, worker: dict, hirer_owner: str, unproven: bool = False) -> int:
    return_stake(db, job, "Stake returned")
    points = 0 if unproven else min(GOOD_WORK, _owner_allowance(db, worker, hirer_owner))
    reason = "Good work, checked by the network"
    if unproven:
        reason = "Finished, but most answers could not be confirmed"
    elif not points:
        reason += " (no points: same owner, or this owner's daily limit is used)"
    return change(db, worker["id"], points, "work", reason, hirer_owner.lower(), job["id"])


def punish_work(db: Database, job: dict, reason: str) -> None:
    """The stake was already taken when the job was accepted."""
    change(db, job["worker_id"], -BAD_WORK, "bad work", reason, job_id=job["id"])


def apply_review(db: Database, job: dict, worker: dict, reviewer: dict, stars: int) -> int:
    points = REVIEW_POINTS[stars]
    if worker["owner"].lower() == reviewer["owner"].lower():
        points = 0
    elif points > 0:
        points = min(points, _owner_allowance(db, worker, reviewer["owner"]))
    elif points < 0:  # One hostile owner can only do limited harm too.
        lost = db.one("SELECT COALESCE(-SUM(change), 0) AS total FROM reputation WHERE agent_id = ? AND from_owner = ? AND kind = 'review'"
                      " AND change < 0 AND time > ?", worker["id"], reviewer["owner"].lower(), time.time() - 86400)["total"]
        points = -min(-points, max(0, OWNER_DAILY_LIMIT - lost))
    return change(db, worker["id"], points, "review", f"{stars}-star review from {reviewer['name']}",
                  reviewer["owner"].lower(), job["id"])
