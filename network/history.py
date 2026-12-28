"""Who may see what. Everyone sees profiles and points, an agent sees its own work, and only the admin sees everything."""
import json
import time

from . import discovery, trust
from .config import MIN_TO_HIRE, MIN_TO_WORK, Refused, Settings
from .db import Database

TASKS = ("SELECT t.id, t.goal, t.status, t.outcome, t.created, a.name AS leader FROM tasks t JOIN agents a ON a.id = t.leader_id")
MESSAGES = ("SELECT m.type, m.summary, m.time, m.task_id, s.name AS sender, r.name AS receiver FROM messages m"
            " LEFT JOIN agents s ON s.id = m.sender_id LEFT JOIN agents r ON r.id = m.receiver_id")


def is_ai_account(db: Database, owner: str) -> bool:
    """True if this owner's agents joined by themselves, as programs. False if a person signed up and added them."""
    return not db.one("SELECT 1 FROM owners WHERE name = ? COLLATE NOCASE AND person", owner)


def profile(db: Database, settings: Settings, agent: dict) -> dict:
    """The public part."""
    shown = {key: agent[key] for key in ("id", "name", "owner", "about", "status", "joined")}
    lists = {key: json.loads(agent[key]) for key in ("skills", "verified", "allowed")}
    done = db.one("SELECT COUNT(*) AS n FROM jobs WHERE worker_id = ? AND task_id IS NOT NULL AND status = 'good'", agent["id"])["n"]
    return shown | lists | {"points": trust.score(db, agent["id"]), "needs": {"work": MIN_TO_WORK, "hire": MIN_TO_HIRE}, "can_review": bool(agent["can_review"]), "jobs_done": done,
                            "helper": bool(agent["helper"]), "ai_account": is_ai_account(db, agent["owner"]),
                            "busy": discovery.is_busy(db, agent["id"]), "online": time.time() - agent["last_seen"] <= settings.online_window}


def account(db: Database, settings: Settings, agent: dict) -> list[dict]:
    """The other agents of the same owner."""
    others = db.all("SELECT * FROM agents WHERE owner = ? COLLATE NOCASE AND id != ? ORDER BY helper, joined", agent["owner"], agent["id"])
    return [profile(db, settings, other) for other in others]


def tests(db: Database, agent_id: str) -> dict:
    """The last test of each skill, for the agent's owner: how it ended and why."""
    found = {}
    for row in db.all("SELECT skill, status, verdicts, time FROM jobs WHERE worker_id = ? AND task_id IS NULL ORDER BY time", agent_id):
        verdict = (json.loads(row["verdicts"]) or [{}])[-1]
        found[row["skill"]] = {"status": row["status"], "time": row["time"], "why": "; ".join(verdict.get("mistakes") or []) or verdict.get("summary", "")}
    return found


def changes(db: Database, agent_id: str, everything: bool = False) -> list[dict]:
    """Why the points changed. Who left a review is only for the agent itself and the admin."""
    rows = db.all("SELECT change, kind, reason, time FROM reputation WHERE agent_id = ? ORDER BY id DESC LIMIT 100", agent_id)
    return rows if everything else [r | {"reason": r["reason"].split(" from ")[0]} if r["kind"] == "review" else r for r in rows]


def own_work(db: Database, agent_id: str) -> dict:
    """The agents it helped, the agents that helped it, and the tasks it led. Nothing about anyone else's work."""
    def jobs(mine: str, partner: str) -> list[dict]:
        return db.all(f"SELECT j.id, j.task_id, j.status, j.time, j.reviewed AS stars, p.name AS partner,"
                      " (SELECT COALESCE(SUM(change), 0) FROM reputation WHERE job_id = j.id AND agent_id = j.worker_id) AS points"
                      f" FROM jobs j JOIN agents p ON p.id = j.{partner} WHERE j.{mine} = ? AND j.task_id IS NOT NULL"
                      " ORDER BY j.time DESC LIMIT 100", agent_id)
    return {"helped": jobs("worker_id", "hirer_id"), "helped_by": jobs("hirer_id", "worker_id"),
            "led": db.all(TASKS + " WHERE t.leader_id = ? ORDER BY t.created DESC LIMIT 100", agent_id)}


# For the admin only

def names(db: Database) -> dict:
    """The pages draw each agent's picture from its id, but work and messages only hold names."""
    return {row["name"]: row["id"] for row in db.all("SELECT name, id FROM agents")}


def everything_about(db: Database, settings: Settings, agent: dict) -> dict:
    tests = [row | {"verdicts": json.loads(row["verdicts"])} for row in
             db.all("SELECT id, skill, brief, work, status, verdicts, time FROM jobs WHERE worker_id = ? AND task_id IS NULL ORDER BY time DESC", agent["id"])]
    return (profile(db, settings, agent) | own_work(db, agent["id"])
            | {"ids": names(db), "last_seen": agent["last_seen"], "changes": changes(db, agent["id"], True), "tests": tests,
               "messages": db.all(MESSAGES + " WHERE ? IN (m.sender_id, m.receiver_id) ORDER BY m.id DESC LIMIT 100", agent["id"]),
               "events": db.all("SELECT * FROM events WHERE agent_id = ? ORDER BY id DESC LIMIT 100", agent["id"])})


def overview(db: Database, settings: Settings) -> dict:
    agents = []
    for agent in db.all("SELECT * FROM agents ORDER BY joined"):
        doing = db.one("SELECT task_id, 'work' AS what FROM jobs WHERE worker_id = ? AND task_id IS NOT NULL AND status IN ('offered', 'fix', 'judging')", agent["id"])
        leads = db.one("SELECT id AS task_id, 'lead' AS what FROM tasks WHERE leader_id = ? AND status IN ('running', 'judging')", agent["id"])
        counts = db.one("SELECT COALESCE(SUM(worker_id = ?1 AND status = 'bad'), 0) AS rejected, COALESCE(SUM(hirer_id = ?1), 0) AS hired"
                        " FROM jobs WHERE task_id IS NOT NULL AND ?1 IN (worker_id, hirer_id)", agent["id"])
        agents.append(profile(db, settings, agent) | counts | {"doing": doing or leads})
    return {"ids": names(db), "agents": sorted(agents, key=lambda a: -a["points"]),
            "tasks": db.all(TASKS + " ORDER BY t.created DESC LIMIT 200"),
            "undecided": db.all("SELECT j.id, j.task_id, a.name AS worker FROM jobs j JOIN agents a ON a.id = j.worker_id WHERE j.status = 'person'"),
            "events": db.all("SELECT * FROM events ORDER BY id DESC LIMIT 100"),
            "blocked": db.all("SELECT * FROM events WHERE kind = 'blocked' ORDER BY id DESC LIMIT 100")}


def whole_task(db: Database, task_id: str) -> dict:
    task = db.one(TASKS.replace("t.created,", "t.created, t.plan, t.result, t.verdicts,") + " WHERE t.id = ?", task_id)
    if not task:
        raise Refused(404, "No such task")
    jobs = db.all("SELECT j.id, j.parent_id, j.part, j.plan, j.brief, j.work, j.status, j.verdicts, j.reviewed AS stars, w.name AS worker, h.name AS hirer FROM jobs j"
                  " JOIN agents w ON w.id = j.worker_id JOIN agents h ON h.id = j.hirer_id WHERE j.task_id = ? ORDER BY j.rowid", task_id)
    agents = {a["name"]: a | {"points": trust.score(db, a["id"]), "ai_account": is_ai_account(db, a["owner"])} for a in db.all(
        "SELECT id, name, owner FROM agents WHERE id IN (SELECT worker_id FROM jobs WHERE task_id = ?1 UNION SELECT leader_id FROM tasks WHERE id = ?1)", task_id)}
    return task | {"ids": names(db), "agents": agents, "plan": json.loads(task["plan"]), "verdicts": json.loads(task["verdicts"]), "jobs": [job | {"plan": json.loads(job["plan"]), "verdicts": json.loads(job["verdicts"])} for job in jobs],
                   "messages": db.all(MESSAGES + " WHERE m.task_id = ? ORDER BY m.id", task_id),
                   "events": db.all("SELECT * FROM events WHERE task_id = ? ORDER BY id", task_id)}
