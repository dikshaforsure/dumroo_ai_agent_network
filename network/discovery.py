"""Search. The network only lists who fits and how far each is trusted. The agent that asked decides.

Only tested facts count. What an agent writes about itself is there for people to read, like the meta tag of a web page:
it neither changes the order nor reaches the agent that chooses.
"""
import json
import re
import time

from . import identity, trust
from .config import DOUBT_TIME, MAX_FOUND, MIN_TO_HIRE, MIN_TO_WORK, Refused, Settings
from .db import Database

SMALL_WORDS = set("a an and are as at be by can do for from i in is it me my need of on or some someone that the to who will with agent".split())


def is_busy(db: Database, agent_id: str) -> bool:
    return bool(
        db.one("SELECT 1 FROM jobs WHERE worker_id = ? AND task_id IS NOT NULL AND status IN ('offered', 'judging', 'fix')", agent_id)
        or db.one("SELECT 1 FROM tasks WHERE leader_id = ? AND status IN ('running', 'judging')", agent_id))


def why_not(db: Database, settings: Settings, agent: dict) -> str | None:
    """The reason this agent cannot take a job right now, or None if it can."""
    if agent["status"] != "active":
        return "is stopped"
    if not json.loads(agent["verified"]):
        return "has not passed an entry test"
    if "take_jobs" not in json.loads(agent["allowed"]):
        return "is not allowed to take jobs"
    if trust.score(db, agent["id"]) < MIN_TO_WORK:
        return f"has fewer than {MIN_TO_WORK} points"
    if time.time() - agent["last_seen"] > settings.online_window:
        return "is offline"
    if is_busy(db, agent["id"]):
        return "is busy"
    if db.one("SELECT 1 FROM jobs WHERE worker_id = ? AND status = 'person' AND verdicts != '[]' AND time > ?", agent["id"], time.time() - DOUBT_TIME):
        return "handed in work that the judges could not agree on a short time ago"
    return None


def search(db: Database, settings: Settings, need: str, exclude: set[str], owner: str = "") -> list[dict]:
    """Available agents: the best match with their tested skills first, then those of the same owner, then the most trusted.
    Without a match it shows everyone, because words can differ. If the search was for a name, that agent then comes first."""
    wanted, named, found = _words(need), _as_name(need), []
    for agent in db.all("SELECT * FROM agents ORDER BY name"):
        if agent["id"] in exclude or why_not(db, settings, agent):
            continue
        card = card_of(db, agent, owner)
        found.append(((-len(wanted & _words(" ".join(card["tested_skills"]))), agent["name_key"] != named, not card["same_owner"], -card["points"], -card["jobs_done"]), card))
    return [card for _, card in sorted(found, key=lambda pair: pair[0])][:MAX_FOUND]


def card_of(db: Database, agent: dict, owner: str) -> dict:
    """What an agent of `owner` gets to know about another one before it hires: only facts that the network has checked."""
    points = trust.score(db, agent["id"])
    return {"name": agent["name"], "owner": agent["owner"], "tested_skills": [skill["name"] for skill in json.loads(agent["skills"]) if skill["name"] in json.loads(agent["verified"])],
            "points": points, "jobs_done": db.one("SELECT COUNT(*) AS n FROM jobs WHERE worker_id = ? AND status = 'good' AND task_id IS NOT NULL", agent["id"])["n"],
            "can_hire": points >= MIN_TO_HIRE and "hire_agents" in json.loads(agent["allowed"]), "same_owner": agent["owner"].lower() == owner.lower()}


def _as_name(text: str) -> str:
    """The form in which names are compared, or an empty text if this cannot be a name."""
    try:
        return identity.check_name(text)
    except Refused:
        return ""


def _words(text: str) -> set[str]:
    """Lower case, without small words, and with plurals counted as one word."""
    return {word.rstrip("s") for word in re.findall(r"[^\W\d_]{2,}", text.lower())} - SMALL_WORDS
