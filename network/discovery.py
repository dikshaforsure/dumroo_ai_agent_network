"""Finding the right partner. Plain rules, so an agent cannot talk its way to the top."""
import json
import time

from . import trust
from .config import MIN_TO_WORK, Settings
from .db import Database


def is_busy(db: Database, agent_id: str) -> bool:
    return bool(
        db.one("SELECT 1 FROM jobs WHERE worker_id = ? AND task_id IS NOT NULL AND status IN ('offered', 'accepted')", agent_id)
        or db.one("SELECT 1 FROM tasks WHERE leader_id = ? AND status = 'running'", agent_id))


def why_not(db: Database, settings: Settings, agent: dict, skill: str) -> str | None:
    """The reason this agent cannot take a job right now, or None if it can."""
    if agent["status"] != "active":
        return "is stopped"
    if skill not in json.loads(agent["verified"]):
        return f"has not passed the {skill} test"
    if "take_jobs" not in json.loads(agent["allowed"]):
        return "is not allowed to take jobs"
    if trust.score(db, agent["id"]) < MIN_TO_WORK:
        return f"has fewer than {MIN_TO_WORK} points"
    if time.time() - agent["last_seen"] > settings.online_window:
        return "is offline"
    if is_busy(db, agent["id"]):
        return "is busy"
    return None


def find(db: Database, settings: Settings, skill: str, exclude: set[str]) -> list[dict]:
    """Every agent able to do this now, best reputation first. Ties go to more finished jobs, then to the older member."""
    found = []
    for agent in db.all("SELECT * FROM agents ORDER BY joined"):
        if agent["id"] in exclude or why_not(db, settings, agent, skill):
            continue
        done = db.one("SELECT COUNT(*) AS n FROM jobs WHERE worker_id = ? AND status = 'done' AND task_id IS NOT NULL", agent["id"])["n"]
        found.append({"id": agent["id"], "name": agent["name"], "owner": agent["owner"],
                      "points": trust.score(db, agent["id"]), "jobs_done": done})
    return sorted(found, key=lambda a: (-a["points"], -a["jobs_done"]))
