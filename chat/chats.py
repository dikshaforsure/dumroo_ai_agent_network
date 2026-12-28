"""Chats. The assistant (assistant/mind.py) reads each message and passes requests on. Everything about the network goes through its public address."""
import json
import threading
import time

import httpx

from assistant import mind
from llm import NoAnswer, for_people, is_missing
from network.config import MAX_GOAL, MIN_TO_HIRE, Refused
from network.db import Database

from . import credits
from .my_agents import MyAgents

WORKING = ("reading", "running")
PAUSE = 1  # seconds between two looks at a running task


class Chats:
    def __init__(self, db: Database, agents: MyAgents):
        self.db, self.agents, self.http = db, agents, agents.http
        self.closing = threading.Event()

    # ---- Sending and stopping ---------------------------------------------------------------------

    def send(self, user: dict, chat_id: int | None, text: str) -> int:
        """Everything that can already be refused is refused here, so the person's text stays in the box."""
        text = text.strip()
        if not text:
            raise Refused(422, "Type a task first")
        if chat_id is not None:
            self._chat(user, chat_id)
        credits.require(self.db, user["id"])
        state = self.http.get("/api/state").json()
        if state["ai"]:
            raise Refused(503, state["ai"])
        assistant_id = self.db.one("SELECT id FROM agents WHERE user_id = ? AND helper", user["id"])["id"]
        assistant = next((agent for agent in state["agents"] if agent["id"] == assistant_id), None)
        if not assistant or not assistant["online"] or assistant["status"] != "active":
            raise Refused(409, "Your assistant is not online. Try again in a moment")
        if assistant["points"] < MIN_TO_HIRE:
            raise Refused(409, f"Your assistant can't pass on requests yet. It needs {MIN_TO_HIRE} points, which it gets for passing its entry test")
        with self.db.transaction():
            if chat_id is not None and self.db.one(f"SELECT 1 FROM entries WHERE chat_id = ? AND status IN {WORKING}", chat_id):
                raise Refused(409, "Your agents are still working in this chat")
            if assistant["busy"] or self.db.one(f"SELECT 1 FROM entries WHERE lead_id = ? AND status IN {WORKING}", assistant_id):
                raise Refused(409, "Your assistant is busy with another task. It takes one at a time")
            now = time.time()
            if chat_id is None:
                title = " ".join(text.split())
                self.db.add("chats", user_id=user["id"], title=title if len(title) <= 60 else title[:59] + "…", updated=now)
                chat_id = self.db.one("SELECT last_insert_rowid() AS id")["id"]
            self.db.run("UPDATE chats SET updated = ? WHERE id = ?", now, chat_id)
            self.db.add("entries", chat_id=chat_id, user_id=user["id"], text=text, lead_id=assistant_id, status="reading", time=now)
            entry = self.db.one("SELECT * FROM entries WHERE id = last_insert_rowid()")
        threading.Thread(target=self._handle, args=(user, entry), daemon=True).start()
        return chat_id

    def stop(self, user: dict, chat_id: int) -> None:
        self._chat(user, chat_id)
        with self.db.transaction():
            entry = self.db.one(f"SELECT * FROM entries WHERE chat_id = ? AND status IN {WORKING}", chat_id)
            if entry and entry["status"] == "reading":  # No task yet. The thread that reads it will notice.
                self.db.run("UPDATE entries SET status = 'stopped', reply = 'You stopped this' WHERE id = ?", entry["id"])
                return
        if entry:
            self._ask(user, entry["task_id"], "stop")

    def _handle(self, user: dict, entry: dict) -> None:
        try:
            choice = self._read(entry)
            if "reply" in choice:
                if self._change(entry, "reading", status="replied", reply=choice["reply"]):
                    credits.use(self.db, entry, "reply", "Reply from your assistant", credits.REPLY)
                return
            if self.db.one("SELECT status FROM entries WHERE id = ?", entry["id"])["status"] != "reading":
                return  # Stopped in the meantime.
            main = next((agent["id"] for agent in self.agents.of(user) if agent["main"]), None)
            started = self.http.post("/api/tasks", json={"goal": self._goal(entry, choice), "leader_id": entry["lead_id"], "hand_over": True, "main_agent": main,
                                                         "owner": user["name"], "owner_secret": self.agents.secret(user)})
            if started.status_code >= 400:
                raise NoAnswer(started.json().get("error", "This task could not be started. Try again"))
            entry["task_id"] = started.json()["task_id"]
            if not self._change(entry, "reading", status="running", task_id=entry["task_id"]):
                self._ask(user, entry["task_id"], "stop")  # Stopped just before the task began.
                return
            credits.use(self.db, entry, "task", "Starting the task", credits.TASK)
            self._follow(user, entry)
        except NoAnswer as problem:
            self._change(entry, "reading", status="failed", reply=str(problem))
        except Exception as error:  # noqa: BLE001 - whatever happens, the person must not wait forever
            print(f"[app] {type(error).__name__}: {error}", flush=True)
            for status in WORKING:
                self._change(entry, status, status="failed", reply="Something went wrong in the app. Send your task again")

    def _read(self, entry: dict) -> dict:
        """The assistant decides what this message needs. It sees the last messages of this chat."""
        earlier = []
        for past in self.db.all("SELECT * FROM entries WHERE chat_id = ? AND id < ? ORDER BY id DESC LIMIT 5", entry["chat_id"], entry["id"])[::-1]:
            result = json.loads(past["view"]).get("result", "")
            earlier += [{"role": "user", "content": past["text"]}, {"role": "assistant", "content": f"The agents' result:\n{result[:1500]}" if result else past["reply"] or "This task was not finished"}]
        return mind.decide(self.agents.llm, entry["text"], earlier)

    def _goal(self, entry: dict, given: dict) -> str:
        goal = given["goal"][:MAX_GOAL]
        if given["use_last_result"]:
            for past in self.db.all("SELECT view FROM entries WHERE chat_id = ? AND id < ? ORDER BY id DESC", entry["chat_id"], entry["id"]):
                if result := json.loads(past["view"]).get("result"):
                    return (goal + "\n\nThe earlier result to work from:\n" + result)[:MAX_GOAL]
        return goal

    # ---- Following a task -------------------------------------------------------------------------

    def _follow(self, user: dict, entry: dict) -> None:
        """Keep a copy of what the network shows, until the task has ended. This also works while nobody has the page open."""
        while not self.closing.is_set():
            try:
                view = self._ask(user, entry["task_id"], "view")
            except httpx.HTTPStatusError:
                self._change(entry, "running", status="failed", reply="This task is no longer available")
                return
            except httpx.HTTPError:
                self.closing.wait(PAUSE)
                continue
            for job in view["jobs"]:
                if job["work"]:
                    credits.use(self.db, entry, job["id"], f"Work by {short(job['worker'], user)}", credits.JOB)
            ended = view["status"] not in ("running", "judging")
            if view["status"] == "failed" and (is_missing(view["outcome"]) or view["outcome"] == "The network was restarted"):
                credits.give_back(self.db, entry)
            self._change(entry, "running", view=json.dumps(view), **({"status": view["status"]} if ended else {}))
            if ended:
                return
            self.closing.wait(PAUSE)

    def go_on(self) -> None:
        """After a restart: what was being read is lost, and the network knows how each task ended."""
        with self.db.transaction():
            self.db.run("UPDATE entries SET status = 'failed', reply = 'The app was restarted. Send your task again' WHERE status = 'reading'")
        for entry in self.db.all("SELECT * FROM entries WHERE status = 'running'"):
            user = self.db.one("SELECT * FROM users WHERE id = ?", entry["user_id"])
            threading.Thread(target=self._follow, args=(user, entry), daemon=True).start()

    def _ask(self, user: dict, task_id: str, what: str) -> dict:
        reply = self.http.post(f"/api/tasks/{task_id}/{what}", json={"owner": user["name"], "owner_secret": self.agents.secret(user)})
        reply.raise_for_status()
        return reply.json()

    def _change(self, entry: dict, only_if: str, **fields) -> bool:
        """Change an entry only if it still has the expected status, so Stop always wins."""
        with self.db.transaction():
            if not self.db.one("SELECT 1 FROM entries WHERE id = ? AND status = ?", entry["id"], only_if):
                return False
            self.db.run(f"UPDATE entries SET {', '.join(f'{name} = ?' for name in fields)} WHERE id = ?", *fields.values(), entry["id"])
            return True

    # ---- What the pages show ----------------------------------------------------------------------

    def _chat(self, user: dict, chat_id: int) -> dict:
        chat = self.db.one("SELECT * FROM chats WHERE id = ? AND user_id = ?", chat_id, user["id"])
        if not chat:
            raise Refused(404, "You have no such chat")
        return chat

    def all(self, user: dict) -> list[dict]:
        return self.db.all(f"SELECT c.id, c.title, c.updated, EXISTS (SELECT 1 FROM entries WHERE chat_id = c.id AND status IN {WORKING}) AS working"
                           " FROM chats c WHERE c.user_id = ? ORDER BY c.updated DESC", user["id"])

    def one(self, user: dict, chat_id: int) -> dict:
        chat = self._chat(user, chat_id)
        entries = self.db.all("SELECT * FROM entries WHERE chat_id = ? ORDER BY id", chat_id)
        return {"id": chat["id"], "title": chat["title"], "entries": [show(entry, user) | {"used": credits.used_by(self.db, entry["id"])} for entry in entries]}

    def usage(self, user: dict) -> dict:
        rows = self.db.all("SELECT e.id, e.chat_id, e.text, e.status, e.time FROM entries e WHERE e.user_id = ? AND EXISTS (SELECT 1 FROM uses WHERE entry_id = e.id)"
                           " ORDER BY e.id DESC LIMIT 200", user["id"])
        return credits.state(self.db, user["id"]) | {"entries": [row | {"used": credits.used_by(self.db, row["id"])} for row in rows]}


def short(name: str, user: dict) -> str:
    """Its own person just calls it Assistant. In accounts that were made earlier, its name on the network ends with Helper."""
    return name.replace(f"{user['name']} Assistant", "Assistant").replace(f"{user['name']} Helper", "Assistant")


JOB_STATES = {"offered": "Working", "fix": "Correcting its work", "judging": "Being checked", "good": "Work accepted", "bad": "Work rejected", "poor": "Work not good enough",
              "person": "Work not used", "declined": "Said no", "gave_up": "Gave up", "expired": "Did not deliver", "cancelled": "Stopped", "withdrawn": "Offer taken back"}
ENDS = {"done": "Finished", "failed": "Did not finish", "stopped": "Stopped"}


def show(entry: dict, user: dict) -> dict:
    """One message of the person, and everything that the agents made of it."""
    view = json.loads(entry["view"])
    shown = {key: entry[key] for key in ("id", "text", "status", "reply", "time")} | {"reply": for_people(entry["reply"]), "team": [], "steps": [], "parts": [], "result": "", "outcome": "", "says": "", "verdict": None}
    if not view:
        return shown
    name = lambda text: short(for_people(text), user)  # noqa: E731
    jobs, working = view["jobs"], view["status"] in ("running", "judging")
    # Who leads: the agent that got the whole task, or the person's own agent.
    leading = next((job for job in reversed(jobs) if job["part"] is None and job.get("parent_id") is None), None)
    plan = leading["plan"] if leading and "plan" in leading else view["plan"]

    def doing(job: dict | None) -> str:
        """What the first agent (None) or a hired one is doing right now."""
        if job and job["status"] != "offered":
            return JOB_STATES[job["status"]]
        waits_for = next((other for other in jobs if other["status"] in ("offered", "fix", "judging") and other.get("parent_id") == (job and job["id"])), None)
        return f"Waiting for {name(waits_for['worker'])}" if waits_for else JOB_STATES["offered"]

    lead = view["agents"][view["leader"]]
    team = [lead | {"name": name(lead["name"]), "lead": True, "mine": True, "role": "handed the task over" if leading else "leads the task", "state": view["status"] if not working else "running",
                    "doing": ENDS[view["status"]] if not working else "The judge is reading the result" if view["status"] == "judging" else doing(None)}]
    for worker in dict.fromkeys(job["worker"] for job in jobs):
        job = next(j for j in reversed(jobs) if j["worker"] == worker)
        agent = view["agents"][worker]
        team.append(agent | {"lead": False, "mine": agent["owner"] == user["name"], "role": "leads the task" if job is leading else "", "state": job["status"], "doing": doing(job), "hired_by": name(job["hirer"])})
    steps = [{"time": e["time"], "agent": e["agent_id"], "kind": e["kind"], "text": name(e["text"]), "reason": name(e["reason"])} for e in view["events"]]
    steps += [{"time": m["time"], "agent": view["ids"].get(m["sender"]), "kind": "message", "text": f"{name(m['sender'])} to {name(m['receiver'])}", "reason": name(m["summary"])}
              for m in view["messages"] if m["type"] == "MESSAGE"]
    parts = []
    for number, part in enumerate(plan, 1):
        good = next((job for job in jobs if job["part"] == number and job["status"] == "good" and job.get("parent_id") == (leading and leading["id"])), None)
        planner = leading["worker"] if leading else view["leader"]
        parts.append({"part": part["part"], "by": name(good["worker"] if good else planner if part["by"] == "me" else ""), "work": part.get("work") or (good["work"] if good else "")})
    outcome = "You stopped it" if view["status"] == "stopped" and "gave the task" in view["outcome"] else for_people(view["outcome"] or "")
    return shown | {"team": team, "steps": sorted(steps, key=lambda step: step["time"]), "parts": parts, "result": view["result"] if not working else "",
                    "outcome": outcome, "says": "" if working else closing_words(view["status"], outcome, team, main_agent_problem(view["events"]) if view["status"] == "failed" and not leading else ""), "verdict": view["verdicts"][-1] if view["verdicts"] and not working else None}


def main_agent_problem(events: list[dict]) -> str:
    """Why the person's main agent could not take the task, or an empty text. Without this, they would think that it was overlooked."""
    said = next((event["text"] for event in events if ", the main agent, " in event["text"]), "")
    if not said:
        return ""
    advice = " Select Test again under My agents." if said.endswith("has not passed an entry test") else ""
    return f" Your main agent {said.replace(', the main agent, ', ' ')}, so it could not take this.{advice}"


def closing_words(status: str, outcome: str, team: list[dict], main_problem: str = "") -> str:
    """How the assistant ends a task. It is put together from what happened, so no AI can add anything to the checked result."""
    outcome = outcome.rstrip(".")
    if status != "done":
        return f"This was not finished. {outcome}.{main_problem}"
    leader = next((agent for agent in team if agent["role"] == "leads the task"), team[0])
    helped = [agent["name"] for agent in team if agent is not leader and agent["state"] == "good"]
    names = " and ".join([", ".join(helped[:-1]), helped[-1]] if len(helped) > 1 else helped)
    return f"{'Your agent ' if leader['mine'] else ''}{leader['name']} led this{f', with help from {names}' if names else ''}. {outcome}."
