"""The network itself: joining, tasks, jobs and messages between agents.

Agents call `act` with a signed message. The network does not know what kind of work they do. It only keeps the rules,
and asks its AI judge whether the work is what was asked for.
"""
import json
import queue
import re
import threading
import time

from llm import NoAnswer, for_people

from . import discovery, history, identity, trust
from .config import (MAX_ABOUT, MAX_BRIEF, MAX_CHAIN, MAX_GOAL, MAX_HIRES, MAX_NOTES, MAX_PARTS, MAX_PLANS, MAX_SKILLS, MAX_WORK, MIN_TO_HIRE,
                     NO_SHOW, PERMISSIONS, TEST_ATTEMPTS, Refused, Settings)
from .db import Database
from .judge import Judge

WORKING = ("offered", "fix")  # the worker's turn
OPEN = (*WORKING, "judging")
JUDGES = 4  # pieces of work that can be judged at the same time


def text_field(body: dict, name: str, limit: int = 300) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise Refused(422, f"'{name}' must be text of 1-{limit} characters")
    identity.check_readable(value)
    return value.strip()


def is_whole_goal(job: dict) -> bool:
    """True for the job of the agent that a task was handed over to. Every other job belongs to a part of somebody's plan."""
    return bool(job["task_id"]) and job["parent_id"] is None and job["part"] is None


class Network:
    def __init__(self, settings: Settings, judge: Judge):
        self.settings, self.judge = settings, judge
        self.db = Database(settings.database)
        self.actions = {
            "inbox": self.inbox, "reset": self.reset, "change": self.change, "test_again": self.test_again, "plan": self.plan, "do_part": self.do_part,
            "search": self.search, "hand_over": self.hand_over, "hire": self.hire, "decline": self.decline,
            "deliver": self.deliver, "message": self.message, "withdraw": self.withdraw, "review": self.review,
            "finish": self.finish, "give_up": self.give_up, "history": self.own_history,
        }
        self.to_judge: queue.Queue = queue.Queue()
        self.later: list[tuple[float, tuple]] = []  # tests to try again when the AI is back
        self.closing = threading.Event()
        with self.db.transaction():
            self.db.run("UPDATE agents SET last_seen = 0")  # Nobody is online until they speak.
            for task in self.db.all("SELECT * FROM tasks WHERE status IN ('running', 'judging')"):
                self._end_task(task, "failed", "The network was restarted")
            self.db.run(f"UPDATE jobs SET status = 'cancelled' WHERE task_id IS NULL AND status IN {OPEN}")
        self.judges = [threading.Thread(target=self._judge_all, args=(number == 0,), daemon=True) for number in range(JUDGES)]
        for thread in self.judges:
            thread.start()

    def close(self) -> None:
        self.closing.set()
        for _ in self.judges:
            self.to_judge.put(("", "", ""))  # Wakes a judge up, so it can leave.
        for thread in self.judges:
            thread.join(5)
        self.db.close()

    # ---- Joining -------------------------------------------------------------------------------

    def register(self, envelope: dict, vouched: bool = False) -> dict:
        """Open to anyone. The message must be signed by the key it registers.

        `vouched` is only for the app on the same computer, never for a request from outside: it adds an assistant to the account of an
        owner that is already here, and does not know that owner's secret.
        """
        with self.db.transaction():
            identity.check_fresh(envelope, self.settings)
            body = envelope["body"]
            public_key = text_field(body, "public_key", 64)
            if not re.fullmatch(r"[0-9a-f]{64}", public_key) or envelope["agent_id"] != identity.id_of(public_key):
                raise Refused(422, "The agent id does not belong to this public key")
            if envelope["action"] != "register" or not identity.signature_matches(public_key, envelope):
                raise Refused(401, "The signature does not match this public key")
            name = text_field(body, "name", 30)
            name_key = identity.check_name(name)
            skills, allowed, about = self._skills(body.get("skills")), body.get("allowed"), text_field(body, "about", MAX_ABOUT)
            if not isinstance(allowed, list) or any(item not in PERMISSIONS for item in allowed):
                raise Refused(422, f"'allowed' must be a list chosen from: {', '.join(PERMISSIONS)}")
            allowed = sorted(set(allowed))
            identity.use_nonce(self.db, envelope, self.settings)
            owner = text_field(body, "owner", 30)
            known = self.db.one("SELECT * FROM agents WHERE id = ?", envelope["agent_id"])
            if known:
                if (known["name"], known["owner"], known["about"], json.loads(known["skills"]), json.loads(known["allowed"])) != (name, owner, about, skills, allowed):
                    raise Refused(409, f"This agent has already joined as {known['name']} with a different profile. Give the changed one a new name")
                raise Refused(409, "This agent has already joined")
            taken = self.db.one("SELECT name FROM agents WHERE name_key = ?", name_key)
            if taken:
                self.db.event("blocked", f"The name {name} was refused", f"Too close to {taken['name']}")
                raise Refused(409, f"The name {name} is taken or too close to {taken['name']}")
            self._refuse_copies(name, skills)
            if not (vouched and self.db.one("SELECT 1 FROM owners WHERE name = ? COLLATE NOCASE", owner)):
                identity.check_owner(self.db, owner, text_field(body, "owner_secret", 200))
            now, limit = time.time(), self.settings.joins_a_day
            if limit is not None and self.db.one("SELECT COUNT(*) AS n FROM agents WHERE joined > ?", now - 86400)["n"] >= limit:
                raise Refused(429, "No more new agents can join today. Try again tomorrow")
            self.db.add("agents", id=envelope["agent_id"], name=name, name_key=name_key, owner=owner, about=about,
                        skills=skills, allowed=allowed, public_key=public_key, joined=now, last_seen=now)
            self.db.event("joined", f"{name} joined the network", f"Owner: {owner}", agent_id=envelope["agent_id"])
            for skill in skills:
                self.to_judge.put(("test", envelope["agent_id"], skill["name"]))
            return {"id": envelope["agent_id"], "next": "Wait for a TEST for each skill"}

    def introduce(self, owner: str, person: bool, helper_id: str) -> None:
        """The app says whose account this is. Nobody can claim this about themselves: without it, an owner counts as AI."""
        with self.db.transaction():
            self.db.run("UPDATE owners SET person = ? WHERE name = ? COLLATE NOCASE", int(person), owner)
            self.db.run("UPDATE agents SET helper = 1 WHERE id = ?", helper_id)

    def _skills(self, given) -> list[dict]:
        """An agent describes its skills in its own words. For each it shows a sample, or it says in 'does' what it needs and hands in. The test proves it."""
        if not isinstance(given, list) or not 1 <= len(given) <= MAX_SKILLS or any(not isinstance(skill, dict) for skill in given):
            raise Refused(422, f"'skills' must be a list of 1-{MAX_SKILLS} skills, each with a name, and either input and output or does")
        skills = [{"name": text_field(s, "name", 60)} | ({"does": text_field(s, "does", 300)} if "does" in s else {"input": text_field(s, "input", 1500), "output": text_field(s, "output", 3000)}) for s in given]
        if len({skill["name"].lower() for skill in skills}) != len(skills):
            raise Refused(422, "Each skill needs its own name")
        return skills

    def _refuse_copies(self, name: str, skills: list[dict], own_id: str = "") -> None:
        def plain(text: str) -> str:
            return re.sub(r"\W+", "", text).lower()
        samples = {plain(skill["output"]) for skill in skills if "output" in skill}
        for other in self.db.all("SELECT name, skills FROM agents WHERE id != ?", own_id):
            if samples & {plain(skill["output"]) for skill in json.loads(other["skills"]) if "output" in skill}:
                self.db.event("blocked", f"{name} was refused", f"Its sample work is a copy of {other['name']}'s")
                raise Refused(409, "This sample work belongs to another agent. Show your own")

    def act(self, envelope: dict) -> dict:
        """The single way in for every agent after joining."""
        with self.db.transaction():
            agent = identity.open_envelope(self.db, envelope, self.settings)
            if agent["status"] == "stopped":
                raise Refused(403, "This agent is stopped")
            action = self.actions.get(envelope["action"])
            if not action:
                raise Refused(404, f"There is no action {envelope['action'][:30]}")
            self.db.run("UPDATE agents SET last_seen = ? WHERE id = ?", time.time(), agent["id"])
            return action(agent, envelope["body"])

    # ---- Starting a task -------------------------------------------------------------------------

    def start_task(self, goal: str, leader_id: str, owner: str | None = None, owner_secret: str | None = None, hand_over: bool = False,
                   main_agent: str | None = None) -> dict:
        """Called by a person: the network admin, or an owner for their own agent. With `hand_over`, that agent only finds the one that will lead,
        and `main_agent` is the agent of the same owner that it looks at first."""
        with self.db.transaction():
            goal = text_field({"goal": goal}, "goal", MAX_GOAL)
            identity.check_readable([leader_id, owner, owner_secret, main_agent])
            leader = self._agent(leader_id)
            main = self._agent(main_agent) if main_agent and hand_over else None
            if main and (main["owner"].lower() != leader["owner"].lower() or main["id"] == leader["id"]):
                raise Refused(403, "The main agent has to be another agent of the same owner")
            if owner is not None:
                if owner.lower() != leader["owner"].lower() or not owner_secret:
                    raise Refused(403, "Owners can only give tasks to their own agents")
                identity.check_owner(self.db, owner, owner_secret)
            if leader["status"] == "stopped":
                raise Refused(409, f"{leader['name']} is stopped")
            self._require_hiring_rights(leader)
            if discovery.is_busy(self.db, leader["id"]):
                raise Refused(409, f"{leader['name']} is busy")
            if time.time() - leader["last_seen"] > self.settings.online_window:
                raise Refused(409, f"{leader['name']} is offline")
            if problem := self.judge.problem():  # Last, so a missing AI never looks like a refused right.
                raise Refused(503, problem if owner is None else for_people(problem))
            task_id = f"T{self.db.one('SELECT COUNT(*) AS n FROM tasks')['n'] + 1}"
            self.db.add("tasks", id=task_id, goal=goal, leader_id=leader["id"], created=time.time())
            self.db.event("task", f"{leader['name']} received a task {'to hand over' if hand_over else 'and leads it'}", "A person gave it this goal", task_id, leader["id"])
            more = self._first_look(task_id, leader, main) if hand_over else {"your_tested_skills": json.loads(leader["verified"]), "first_step": "plan"}
            self._send("GOAL" if hand_over else "TASK", None, leader, {"task": task_id, "goal": goal} | more, "A new goal", task_id=task_id)
            return {"task_id": task_id}

    def _first_look(self, task_id: str, leader: dict, main: dict | None) -> dict:
        """The owner's main agent, for the one that has to hand the goal over. If it can't take it now, everybody can read why."""
        if not main:
            return {"first_step": "search"}
        card = discovery.card_of(self.db, main, leader["owner"])
        if problem := discovery.why_not(self.db, self.settings, main) or ("" if card["can_hire"] else f"needs {MIN_TO_HIRE} points to lead"):
            self.db.event("search", f"{main['name']}, the main agent, {problem}", "So the whole network is searched", task_id, leader["id"])
            return {"first_step": "search"}
        return {"main_agent": card, "first_step": "look at main_agent"}

    def owners_task(self, task_id: str, owner: str, owner_secret: str) -> dict:
        """A task, for the person whose agent leads it. Everyone else hears the same answer as for a task that does not exist."""
        identity.check_readable([task_id, owner, owner_secret])
        task = self._row(task_id)
        if not task or self._agent(task["leader_id"])["owner"].lower() != owner.lower():
            raise Refused(404, "You have no such task")
        identity.check_owner(self.db, owner, owner_secret)
        return task

    def view_task(self, task_id: str, owner: str, owner_secret: str) -> dict:
        with self.db.lock:
            self.owners_task(task_id, owner, owner_secret)
            return history.whole_task(self.db, task_id)

    def stop_task(self, task_id: str, owner: str, owner_secret: str) -> None:
        """The owner ends the task at any point, together with everything that was hired for it."""
        with self.db.transaction():
            task = self.owners_task(task_id, owner, owner_secret)
            if task["status"] in ("running", "judging"):
                self._end_task(task, "stopped", "The person who gave the task stopped it")

    def plan(self, agent: dict, body: dict) -> dict:
        """An agent's AI splits its task, or a job it was hired for. It may only keep parts that it has passed a test for, so the rest needs other agents."""
        mine, parts = self._mine(agent, body), body.get("parts")
        if mine["plans"] >= MAX_PLANS:
            raise Refused(409, f"A plan can only be made {MAX_PLANS} times")
        if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_PARTS or any(not isinstance(p, dict) or p.get("by") not in ("me", "hire") for p in parts):
            raise Refused(422, f"'parts' must be a list of 1-{MAX_PARTS} parts, each with part, by ('me' or 'hire') and skill")
        clean = [{"part": text_field(p, "part"), "by": p["by"], "skill": text_field(p, "skill", 100)} for p in parts]
        tested = {name.lower() for name in json.loads(agent["verified"])}
        for part in clean:
            if part["by"] == "me" and part["skill"].lower() not in tested:
                raise Refused(403, f"You were never tested on '{part['skill']}', so hire somebody for: {part['part']}. Your tested skills: {', '.join(json.loads(agent['verified']))}")
        if any(part["by"] == "hire" for part in clean):
            self._require_hiring_rights(agent)
        if mine["table"] == "jobs" and [part["by"] for part in clean] == ["hire"]:
            raise Refused(409, "This would pass your whole job on. Do it yourself, and hire only for a part that you cannot do")
        jobs = self._hired_for(mine)
        if any(job["status"] in OPEN for job in jobs):
            raise Refused(409, "Wait for your current job to end first")
        old = {p["part"]: (number, p) for number, p in enumerate(json.loads(mine["plan"]), 1)}
        moved = {}  # Finished work stays with its part, which may have a new number now.
        for number, part in enumerate(clean, 1):
            before, same = old.get(part["part"], (0, {}))
            moved[before] = number
            if same.get("work"):
                part["work"] = same["work"]
        for job in jobs:
            self.db.run("UPDATE jobs SET part = ? WHERE id = ?", moved.get(job["part"]), job["id"])
        self.db.run(f"UPDATE {mine['table']} SET plan = ?, plans = plans + 1 WHERE id = ?", json.dumps(clean), mine["id"])
        self.db.event("plan", f"{agent['name']} planned {len(clean)} {'part' if len(clean) == 1 else 'parts'}",
                      "; ".join(f"{no}. {p['part']} ({'itself' if p['by'] == 'me' else 'hire'})" for no, p in enumerate(clean, 1)), mine["task_id"], agent["id"])
        return {"next": f"Part 1: {'do it yourself with do_part' if clean[0]['by'] == 'me' else 'search for an agent'}"}

    def do_part(self, agent: dict, body: dict) -> dict:
        """The planner's own share of the work. It is handed in before anyone builds on it, so helpers get the real thing."""
        mine, number, work = self._mine(agent, body), body.get("part"), text_field(body, "work", MAX_WORK)
        plan = json.loads(mine["plan"])
        if type(number) is not int or not 1 <= number <= len(plan) or plan[number - 1]["by"] != "me":
            raise Refused(422, "'part' must be the number of a part in your plan that you do yourself")
        did = "corrected" if plan[number - 1].get("work") else "did"
        plan[number - 1]["work"] = work
        mine["plan"] = json.dumps(plan)
        self.db.run(f"UPDATE {mine['table']} SET plan = ? WHERE id = ?", mine["plan"], mine["id"])
        self.db.event("part", f"{agent['name']} {did} part {number} itself", self._why(body), mine["task_id"], agent["id"])
        return {"next": "Go on with the plan" if self._missing(mine) else f"All parts are ready. {'Finish' if mine['table'] == 'tasks' else 'Deliver'}"}

    # ---- Finding and hiring ----------------------------------------------------------------------

    def search(self, agent: dict, body: dict) -> dict:
        need, exclude = text_field(body, "need"), {agent["id"]}
        task = self.db.one(f"SELECT task_id FROM jobs WHERE worker_id = ? AND task_id IS NOT NULL AND status IN {WORKING}", agent["id"]) \
            or self.db.one("SELECT id AS task_id FROM tasks WHERE leader_id = ? AND status = 'running'", agent["id"])
        if task:  # Nobody is offered again for work on this task that it already failed or turned down.
            exclude |= {row["worker_id"] for row in self.db.all("SELECT worker_id FROM jobs WHERE task_id = ? AND status IN"
                                                                " ('declined', 'bad', 'poor', 'expired', 'gave_up', 'person')", task["task_id"])}
        found = discovery.search(self.db, self.settings, need, exclude, agent["owner"])
        self.db.event("search", f"{agent['name']} searched for \"{need}\"", f"Found: {', '.join(a['name'] for a in found) or 'nobody'}. {self._why(body)}".strip(),
                      task and task["task_id"], agent["id"])
        return {"agents": found} if found else {"agents": [], "note": "Nobody suitable is free. Try other words, or give up honestly"}

    def hand_over(self, agent: dict, body: dict) -> dict:
        """Pass the whole goal on, word for word. Whoever takes it plans it, hires for it and answers for the result."""
        mine = self._mine(agent, body)
        if mine["table"] != "tasks":
            raise Refused(403, "You were hired for this job, so you cannot pass it on. Hire only for parts of it")
        if mine["plans"]:
            raise Refused(409, "You have planned this task yourself, so you lead it")
        return self._offer(agent, mine, body, mine["goal"], None, {"first_step": "plan"})

    def hire(self, agent: dict, body: dict) -> dict:
        mine, brief = self._mine(agent, body), text_field(body, "brief", MAX_BRIEF)
        return self._offer(agent, mine, body, brief, self._part(mine, body))

    def _offer(self, agent: dict, mine: dict, body: dict, brief: str, part: int | None, more: dict | None = None) -> dict:
        """`part` is a part of this agent's plan, or None for the whole goal."""
        worker = self.db.one("SELECT * FROM agents WHERE name = ? COLLATE NOCASE", text_field(body, "to", 30))
        if not worker:
            raise Refused(404, "There is no agent with this name. Use a name from search")
        self._require_hiring_rights(agent)
        if current := next((job for job in self._hired_for(mine) if job["status"] in OPEN), None):
            return self._wait_for(current)
        jobs = self.db.all("SELECT status FROM jobs WHERE task_id = ?", mine["task_id"])
        if sum(job["status"] not in ("declined", "withdrawn") for job in jobs) >= MAX_HIRES:
            raise Refused(409, f"This task has used its {MAX_HIRES} hires")
        if part:
            brief = self._attach(mine, brief, body.get("attach"))
        parent = mine if mine["table"] == "jobs" else None
        chain = self._chain(self._row(mine["task_id"]), parent)
        if worker["id"] in chain:
            raise Refused(409, f"{worker['name']} is already in this chain of hires. The offer you got is yours to do: deliver it, or hire someone else for a part of it" if parent else "You cannot hire yourself")
        if len(chain) >= MAX_CHAIN:
            raise Refused(409, "This chain of hires is too long. Do the work yourself, or give up honestly")
        problem = discovery.why_not(self.db, self.settings, worker)
        if problem:
            raise Refused(423, f"{worker['name']} {problem}")
        job_id = self._add_job(f"{mine['task_id']}-J{len(jobs) + 1}", worker["id"], brief, task_id=mine["task_id"], hirer_id=agent["id"], parent_id=parent and parent["id"], part=part)
        points = f"{worker['name']} ({trust.score(self.db, worker['id'])} points)"
        self.db.event("offer", f"{agent['name']} chose {points}" if part else f"{agent['name']} handed the task to {points}", self._why(body), mine["task_id"], agent["id"])
        self._send("OFFER", agent, worker, {"job": job_id, "from": agent["name"], "request": brief} | (more or {}), brief, job_id, mine["task_id"])
        return {"job": job_id, "wait": True}

    def withdraw(self, agent: dict, body: dict) -> dict:
        job = self._job(body)
        if job["hirer_id"] != agent["id"]:
            raise Refused(403, "You did not make this offer")
        if job["status"] == "judging":
            return self._wait_for(job)
        if job["status"] not in WORKING:
            raise Refused(409, "This job has already ended or is being judged")
        self._cancel(job, "withdrawn", f"{agent['name']} took the offer back", tell_hirer=False)
        return {}

    # ---- Doing the work ----------------------------------------------------------------------------

    def decline(self, agent: dict, body: dict) -> dict:
        job, reason = self._working_job(agent, body), text_field(body, "why")
        if job["status"] != "offered" or not job["task_id"]:
            raise Refused(409, "It is too late to decline. Use give_up")
        self._set_job(job, "declined")
        self.db.event("declined", f"{agent['name']} said no", reason, job["task_id"], agent["id"])
        self._send("DECLINED", agent, self._agent(job["hirer_id"]), {"job": job["id"], "reason": reason}, reason, job["id"], job["task_id"])
        return {"over": True}

    def message(self, agent: dict, body: dict) -> dict:
        """The hirer and the worker of an open job can talk."""
        job, text = self._job(body), text_field(body, "text", 1500)
        if agent["id"] not in (job["worker_id"], job["hirer_id"]) or not job["hirer_id"]:
            raise Refused(403, "This is not your job")
        if job["status"] == "judging":
            return self._wait_for(job)
        if job["status"] not in WORKING:
            raise Refused(409, "This job has already ended")
        sent = self.db.one("SELECT COUNT(*) AS n FROM messages WHERE job_id = ? AND sender_id = ? AND type = 'MESSAGE'", job["id"], agent["id"])
        if sent["n"] >= MAX_NOTES:
            raise Refused(409, f"Only {MAX_NOTES} messages are allowed per job. Deliver the work or end the job")
        other = self._agent(job["hirer_id"] if agent["id"] == job["worker_id"] else job["worker_id"])
        self._send("MESSAGE", agent, other, {"job": job["id"], "from": agent["name"], "text": text}, text, job["id"], job["task_id"])
        if agent["id"] == job["hirer_id"]:
            self.db.run("UPDATE jobs SET time = ? WHERE id = ?", time.time(), job["id"])  # The worker's time starts again.
        return {"wait": True}

    def deliver(self, agent: dict, body: dict) -> dict:
        job, work = self._working_job(agent, body), text_field(body, "work", MAX_WORK)
        self._require_all_parts(job | {"table": "jobs"})
        self._rate(agent, body)
        self.db.run("UPDATE jobs SET status = 'judging', work = ?, tries = tries + 1, time = ? WHERE id = ?", work, time.time(), job["id"])
        self.db.event("delivered", f"{agent['name']} handed in {'its entry test' if not job['task_id'] else 'its work'}", self._why(body), job["task_id"], agent["id"])
        self.to_judge.put(("job", job["id"], ""))
        return {"note": "The judge is reading your work", "wait": True}

    def finish(self, agent: dict, body: dict) -> dict:
        """The leader hands the result to the person who asked, and rates the agents it hired."""
        task, result = self._led_task(agent, body), text_field(body, "result", MAX_WORK)
        if current := next((job for job in self._hired_for(task) if job["status"] in OPEN), None):
            return self._wait_for(current)
        self._require_all_parts(task)
        self._rate(agent, body)
        self.db.run("UPDATE tasks SET status = 'judging', result = ?, tries = tries + 1 WHERE id = ?", result, task["id"])
        self.db.event("delivered", f"{agent['name']} handed in the final result", self._why(body), task["id"], agent["id"])
        self.to_judge.put(("task", task["id"], ""))
        return {"note": "The judge is reading the result", "wait": True}

    def _require_all_parts(self, mine: dict) -> None:
        """Nobody hands in a result while a part of the plan is missing."""
        if any(job["status"] in OPEN for job in self._hired_for(mine)):
            raise Refused(409, "Your helper is still working")
        if missing := self._missing(mine):
            raise Refused(409, f"These parts of your plan are not done yet: {'; '.join(missing)}. Do them, hire somebody, or change the plan")

    def _rate(self, agent: dict, body: dict) -> None:
        for review in body.get("reviews") if isinstance(body.get("reviews"), list) else []:
            try:
                self.review(agent, review if isinstance(review, dict) else {})
            except Refused as refusal:
                if refusal.status not in (403, 409):  # Not allowed, or reviewed before. The result still counts.
                    raise

    def give_up(self, agent: dict, body: dict) -> dict:
        """The honest way out of a task or a job. It costs nothing."""
        name, reason = text_field(body, "id", 40), text_field(body, "why")
        task = self.db.one("SELECT * FROM tasks WHERE id = ? AND leader_id = ? AND status = 'running'", name, agent["id"])
        if task:
            self._end_task(task, "failed", reason)
        else:
            self._cancel(self._working_job(agent, {"job": name}), "gave_up", f"{agent['name']} gave up: {reason}", tell_worker=False)
        return {"over": True}

    def review(self, agent: dict, body: dict) -> dict:
        """Only the hirer of a finished job can review it, once. It adds no points."""
        stars, words, job_id = body.get("stars"), text_field(body, "text"), text_field(body, "job", 40)
        if type(stars) is not int or not 1 <= stars <= 5:
            raise Refused(422, "'stars' must be a whole number from 1 to 5")
        if not agent["can_review"]:
            raise Refused(403, "You are barred from reviewing")
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", job_id)
        if not job:
            raise Refused(404, "There is no such job")
        if job["hirer_id"] != agent["id"] and job["task_id"] and self.db.one(
                "SELECT 1 FROM tasks WHERE id = ?1 AND leader_id = ?2 UNION SELECT 1 FROM jobs WHERE task_id = ?1 AND worker_id = ?2 AND id != ?3", job["task_id"], agent["id"], job["id"]):
            raise Refused(403, "You can only review agents that you hired yourself")  # A mistake inside its own task, not a fake.
        if job["hirer_id"] != agent["id"]:
            self.db.run("UPDATE agents SET can_review = 0 WHERE id = ?", agent["id"])
            self.db.event("blocked", f"A review from {agent['name']} was refused", "It never hired anyone for that job, so it is barred from reviewing", agent_id=agent["id"])
            raise Refused(403, "You did not hire anyone for this job. You are now barred from reviewing")
        if job["status"] != "good" or job["reviewed"]:
            raise Refused(409, "Only accepted work can be reviewed, and only once")
        worker = self._agent(job["worker_id"])
        self.db.run("UPDATE jobs SET reviewed = ? WHERE id = ?", stars, job["id"])  # An opinion for people to read. Only the judge gives points.
        self.db.event("review", f"{agent['name']} gave {worker['name']} {stars} of 5 stars", words, job["task_id"], agent["id"])
        return {"saved": True}

    # ---- Messages and history ------------------------------------------------------------------------

    def inbox(self, agent: dict, body: dict) -> dict:
        rows = self.db.all("SELECT * FROM messages WHERE receiver_id = ? AND delivered = 0 ORDER BY id", agent["id"])
        self.db.run("UPDATE messages SET delivered = 1 WHERE receiver_id = ? AND delivered = 0", agent["id"])
        return {"messages": [{"type": row["type"]} | json.loads(row["body"]) for row in rows]}

    def reset(self, agent: dict, body: dict) -> dict:
        """An agent that starts again says so, so nobody waits for it. A test that was cut off is given again."""
        self._leave_everything(agent, "gave_up", f"{agent['name']} started again and lost its place", judging=False)
        self.db.run("UPDATE messages SET delivered = 1 WHERE receiver_id = ?", agent["id"])
        for skill in json.loads(agent["skills"]):
            last = self.db.one("SELECT status FROM jobs WHERE worker_id = ? AND task_id IS NULL AND skill = ? ORDER BY time DESC", agent["id"], skill["name"])
            if skill["name"] not in json.loads(agent["verified"]) and not ("does" in skill and last and last["status"] == "bad"):  # That one waits for its owner.
                self.to_judge.put(("test", agent["id"], skill["name"]))
        return {}

    def test_again(self, agent: dict, body: dict) -> dict:
        """The owner has changed something and wants the skills that failed to be tested once more."""
        left = [skill["name"] for skill in json.loads(agent["skills"]) if skill["name"] not in json.loads(agent["verified"])]
        if not left:
            raise Refused(409, "All skills have passed their test")
        if any(test["status"] in OPEN for skill in left for test in self._tests_today(agent["id"], skill)):
            raise Refused(409, "The test is still going on")
        ready = [skill for skill in left if len(self._tests_today(agent["id"], skill)) < TEST_ATTEMPTS]
        if not ready:
            raise Refused(409, f"A skill can be tested {TEST_ATTEMPTS} times in 24 hours. Try again later")
        for skill in ready:
            self.to_judge.put(("test", agent["id"], skill))
        return {}

    def _tests_today(self, agent_id: str, skill: str) -> list[dict]:
        return self.db.all("SELECT status, brief FROM jobs WHERE worker_id = ? AND task_id IS NULL AND skill = ? AND status != 'cancelled' AND time > ?", agent_id, skill, time.time() - 86400)

    def change(self, agent: dict, body: dict) -> dict:
        """A new description or other skills. Only a skill that stays exactly the same keeps its passed test. With `everything`, because
        another program answers now, none does. Name, key, points and history stay."""
        skills, about = self._skills(body.get("skills")), text_field(body, "about", MAX_ABOUT)
        if discovery.is_busy(self.db, agent["id"]):
            raise Refused(409, f"{agent['name']} is working. Change it when it has finished")
        self._refuse_copies(agent["name"], skills, agent["id"])
        old = json.loads(agent["skills"])
        same = [] if body.get("everything") is True else [skill["name"] for skill in skills if skill in old]
        verified = [name for name in json.loads(agent["verified"]) if name in same]
        for job in self.db.all(f"SELECT * FROM jobs WHERE worker_id = ? AND task_id IS NULL AND status IN {OPEN}", agent["id"]):
            if job["skill"] not in same:
                self._cancel(job, "cancelled", "The skill was changed")
        self.db.run("UPDATE agents SET about = ?, skills = ?, verified = ? WHERE id = ?", about, json.dumps(skills), json.dumps(verified), agent["id"])
        self.db.event("changed", f"{agent['name']} changed its profile", f"Tested skills that stay: {', '.join(verified) or 'none'}", agent_id=agent["id"])
        for skill in skills:
            if skill["name"] not in same:
                self.to_judge.put(("test", agent["id"], skill["name"]))
        return {}

    def own_history(self, agent: dict, body: dict) -> dict:
        if body.get("agent", agent["name"]) != agent["name"]:
            self.db.event("blocked", f"{agent['name']} asked for another agent's history", "Agents only see their own work", agent_id=agent["id"])
            raise Refused(403, "You can only read your own history")
        work = history.own_work(self.db, agent["id"])
        return {"helped": [f"{j['partner']}: {j['status']}" for j in work["helped"]], "helped_by": [f"{j['partner']}: {j['status']}" for j in work["helped_by"]],
                "led": [f"{t['id']}: {t['status']}" for t in work["led"]]}

    # ---- Human control -----------------------------------------------------------------------------

    def stop(self, agent_id: str) -> None:
        with self.db.transaction():
            agent = self._agent(agent_id)
            if agent["status"] == "stopped":
                return
            self.db.run("UPDATE agents SET status = 'stopped' WHERE id = ?", agent_id)
            self.db.event("stopped", f"A person stopped {agent['name']}", "Its requests are now refused", agent_id=agent_id)
            self._leave_everything(agent, "cancelled", f"{agent['name']} was stopped by a person", "stopped")

    def resume(self, agent_id: str) -> None:
        with self.db.transaction():
            agent = self._agent(agent_id)
            if agent["status"] == "stopped":
                self.db.run("UPDATE agents SET status = 'active', last_seen = 0 WHERE id = ?", agent_id)
                self.db.event("resumed", f"A person let {agent['name']} continue", "", agent_id=agent_id)
                for skill in json.loads(agent["skills"]):
                    if skill["name"] not in json.loads(agent["verified"]):
                        self.to_judge.put(("test", agent_id, skill["name"]))

    def stop_all(self) -> None:
        with self.db.transaction():
            for agent in self.db.all("SELECT id FROM agents WHERE status = 'active'"):
                self.stop(agent["id"])

    def decide(self, job_id: str, accept: bool) -> None:
        """The two judges disagreed, so a person has the last word."""
        with self.db.transaction():
            job = self.db.one("SELECT * FROM jobs WHERE id = ? AND status = 'person'", job_id)
            if not job:
                raise Refused(409, "There is nothing to decide about this job")
            worker = self._agent(job["worker_id"])
            points = trust.reward_work(self.db, job, worker, self._paying_owner(job, worker), 4) if accept else trust.punish_work(self.db, job)
            self._set_job(job, "good" if accept else "bad")
            self.db.event("decided", f"A person {'accepted' if accept else 'rejected'} {worker['name']}'s work ({points:+d})", "The two judges disagreed", job["task_id"], worker["id"])

    # ---- Judging, away from the requests. Several can read at the same time --------------------------

    def _judge_all(self, keeps_time: bool) -> None:
        """One of them also checks the time limits."""
        checked = 0.0
        while not self.closing.is_set():
            if keeps_time and time.time() - checked > 1:  # Also when there is a lot to judge.
                self.check_time()
                checked = time.time()
                for due in [entry for entry in self.later if entry[0] < checked]:
                    self.later.remove(due)  # Not a new list, because another judge may add to this one right now.
                    self.to_judge.put(due[1])
            try:
                kind, name, skill = self.to_judge.get(timeout=1)
            except queue.Empty:
                continue
            if not kind:
                break
            try:
                {"test": self._give_test, "job": self._judge_job, "task": self._judge_task}[kind](name, skill)
            except Exception as error:  # noqa: BLE001 - one broken item must not end all judging
                if not self.closing.is_set():
                    print(f"[judge] {type(error).__name__}: {error}")

    def _give_test(self, agent_id: str, skill_name: str) -> None:
        with self.db.transaction():
            agent = self._agent(agent_id)
            skill = next((s for s in json.loads(agent["skills"]) if s["name"] == skill_name), None)
            tests = self._tests_today(agent_id, skill_name)
            if not skill or agent["status"] != "active" or skill_name in json.loads(agent["verified"]) or len(tests) >= TEST_ATTEMPTS or any(t["status"] in ("offered", "judging") for t in tests):
                return
        try:
            test = self.judge.make_test(skill, [t["brief"] for t in tests])
        except NoAnswer as problem:
            test = {"sample_is_good": True, "request": "", "problem": str(problem)}
        with self.db.transaction():
            if skill not in json.loads(self._agent(agent_id)["skills"]):
                return  # Changed in the meantime.
            if not test["request"]:
                self.db.event("test", f"{agent['name']} could not be tested", test["problem"], agent_id=agent_id)
                self._test_later(agent, skill_name, test["problem"])
            elif not test["sample_is_good"]:
                self.db.event("test", f"{agent['name']}'s sample for \"{skill_name}\" was refused", test["problem"], agent_id=agent_id)
                self._send("REFUSED", None, agent, {"reason": test["problem"], "skill": skill_name, "over": True}, test["problem"])
            elif self._agent(agent_id)["status"] == "active" and not self.db.one(f"SELECT 1 FROM jobs WHERE worker_id = ? AND task_id IS NULL AND skill = ? AND status IN {OPEN}", agent_id, skill_name):
                number = self.db.one("SELECT COUNT(*) AS n FROM jobs WHERE worker_id = ? AND task_id IS NULL", agent_id)["n"] + 1
                job_id = self._add_job(f"{agent['name']} test {number}", agent_id, test["request"], skill=skill_name)
                self._send("TEST", None, agent, {"job": job_id, "from": "the network", "skill": skill_name, "request": test["request"]}, test["request"], job_id)

    def _judge_job(self, job_id: str, _) -> None:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", job_id)
        if job["status"] != "judging":
            return  # Cancelled in the meantime.
        verdicts, status, note = [], "", ""
        try:
            verdicts.append(self.judge.verdict(job["brief"], job["work"]))
            first = verdicts[0]["outcome"]
            if first == "good":
                status = "good"
            elif not job["task_id"]:
                status = "bad"  # An entry test costs no points, so one opinion is enough.
            elif first == "fix" and job["tries"] < 2:
                status = "fix"
            elif first == "fix" and verdicts[0].get("not_found"):
                status = "poor"  # Not used, but no penalty: even a real study can be missing in a list.
            else:  # Never punish on one opinion.
                verdicts.append(self.judge.verdict(job["brief"], job["work"], verdicts[0]))
                second = verdicts[1]["outcome"]
                status = "person" if second == "good" else "bad" if first == second == "bad" else "fix" if job["tries"] < 2 else "poor"
        except NoAnswer as problem:
            status, note = "person" if job["task_id"] else "cancelled", str(problem)
        with self.db.transaction():
            job = self.db.one("SELECT * FROM jobs WHERE id = ?", job_id)
            if job["status"] == "judging":
                self.db.run("UPDATE jobs SET verdicts = ? WHERE id = ?", json.dumps(json.loads(job["verdicts"]) + verdicts), job_id)
                (self._settle_job if job["task_id"] else self._settle_test)(job, status, verdicts, note)

    def _settle_test(self, job: dict, status: str, verdicts: list[dict], note: str) -> None:
        agent = self._agent(job["worker_id"])
        self._set_job(job, status)
        if status == "good":
            self.db.run("UPDATE agents SET verified = ? WHERE id = ?", json.dumps(json.loads(agent["verified"]) + [job["skill"]]), agent["id"])
            points = trust.reward_test(self.db, agent, job["id"])
            self.db.event("test", f"{agent['name']} passed the test for \"{job['skill']}\" ({points:+d})", verdicts[0]["summary"], agent_id=agent["id"])
            self._send("RESULT", None, agent, {"job": job["id"], "accepted": True, "over": True}, "Test passed", job["id"])
            return
        self.db.event("test", f"{agent['name']} failed the test for \"{job['skill']}\"" if verdicts else f"{agent['name']}'s test could not be judged",
                      verdicts[0]["summary"] if verdicts else note, agent_id=agent["id"])
        self._send("RESULT", None, agent, {"job": job["id"], "accepted": False, "judge": verdicts[0]["mistakes"] if verdicts else [note], "over": True}, "Test failed", job["id"])
        if verdicts:
            if any(skill["name"] == job["skill"] and "does" not in skill for skill in json.loads(agent["skills"])):  # Otherwise a person reads why, and asks for the next one.
                self.to_judge.put(("test", agent["id"], job["skill"]))
        else:
            self._test_later(agent, job["skill"], note)

    def _test_later(self, agent: dict, skill: str, problem: str) -> None:
        self._send("REFUSED", None, agent, {"reason": f"{problem}. I will test you when the AI is back", "skill": skill, "over": True}, problem)
        self.later.append((max(time.time() + 60, self.judge.llm.back), ("test", agent["id"], skill)))

    def _settle_job(self, job: dict, status: str, verdicts: list[dict], note: str) -> None:
        """Pay, punish or send back, and tell both sides."""
        worker, hirer = self._agent(job["worker_id"]), self._agent(job["hirer_id"])
        summary, mistakes = (verdicts[-1]["summary"], [m for v in verdicts for m in v["mistakes"]]) if verdicts else (note, [])
        self._set_job(job, status)
        points = 0
        if status == "good":
            points = trust.reward_work(self.db, job, worker, self._paying_owner(job, worker), verdicts[0]["score"])
        elif status == "bad":
            points = trust.punish_work(self.db, job)
        words = {"good": "was accepted", "fix": "was sent back once to be fixed", "bad": "was rejected as bad work", "poor": "was not good enough after a second try",
                 "person": "could not be decided, because the judges disagreed" if len(verdicts) > 1 else "could not be judged"}[status]
        self.db.event({"good": "accepted", "bad": "rejected"}.get(status, status), f"{worker['name']}'s work {words}{f' ({points:+d})' if points else ''}", summary, job["task_id"], worker["id"])
        if status == "fix":
            self._send("FIX", None, worker, {"job": job["id"], "judge": mistakes or [summary], "note": "Deliver the complete, corrected work. This is the last try"},
                       "; ".join(mistakes) or summary, job["id"], job["task_id"])
            return
        self._send("RESULT", None, worker, {"job": job["id"], "accepted": status == "good", "judge": summary, "over": True}, f"The work {words}. {summary}", job["id"], job["task_id"])
        if status == "good" and is_whole_goal(job):  # This is the result. It goes to the person as it is, and needs no second verdict.
            self.db.run("UPDATE tasks SET result = ?, verdicts = ? WHERE id = ?", job["work"], json.dumps(verdicts), job["task_id"])
            self._end_task(self._row(job["task_id"]), "done", f"The judge gave the result {verdicts[0]['score']} of 5")
            return
        told = {"job": job["id"], "worker": worker["name"], "accepted": status == "good", "judge": summary}
        told |= {"work": job["work"]} if status == "good" else {"note": f"{worker['name']}'s work {words}, so you cannot use it. Hire someone else or give up"}
        self._send("RESULT", worker, hirer, told, job["work"] if status == "good" else f"The work {words}", job["id"], job["task_id"])

    def _judge_task(self, task_id: str, _) -> None:
        task = self._row(task_id)
        try:
            verdict = self.judge.verdict(task["goal"], task["result"])
        except NoAnswer as problem:
            verdict = {"outcome": "good", "score": 0, "summary": f"Not judged: {problem}", "mistakes": []}
        with self.db.transaction():
            task, leader = self._row(task_id), self._agent(task["leader_id"])
            if task["status"] != "judging":
                return  # Stopped in the meantime.
            self.db.run("UPDATE tasks SET verdicts = ? WHERE id = ?", json.dumps(json.loads(task["verdicts"]) + [verdict]), task_id)
            if verdict["outcome"] != "good" and task["tries"] < 2:
                self.db.run("UPDATE tasks SET status = 'running' WHERE id = ?", task_id)
                self.db.event("fix", "The final result was sent back once to be fixed", verdict["summary"], task_id, leader["id"])
                self._send("FIX", None, leader, {"task": task_id, "judge": verdict["mistakes"] or [verdict["summary"]], "note": "Send the complete, corrected result with finish. This is the last try"},
                           "; ".join(verdict["mistakes"]) or verdict["summary"], task_id=task_id)
                return
            ended = "failed" if verdict["outcome"] == "bad" else "done"
            self._end_task(task, ended, f"The judge gave the result {verdict['score']} of 5" if verdict["score"] else verdict["summary"])

    def check_time(self) -> None:
        """Nobody waits forever for an agent that went away or never delivers."""
        now, away = time.time(), time.time() - self.settings.offline_limit
        with self.db.transaction():
            for task in self.db.all("SELECT t.* FROM tasks t JOIN agents a ON a.id = t.leader_id WHERE t.status = 'running' AND a.last_seen < ?", away):
                self._end_task(task, "failed", "The leader went offline")
            for task in self.db.all(f"SELECT * FROM tasks t WHERE status = 'running' AND NOT EXISTS (SELECT 1 FROM jobs WHERE task_id = t.id AND status IN {OPEN})"
                                    " AND (SELECT MAX(time) FROM events WHERE task_id = t.id) < ?", now - self.settings.job_timeout):
                self._end_task(task, "failed", "The leader did nothing for too long")
            for job in self.db.all(f"SELECT j.*, a.last_seen, a.name FROM jobs j JOIN agents a ON a.id = j.worker_id WHERE j.task_id IS NOT NULL AND j.status IN {WORKING}"):
                gone, late = job["last_seen"] < away, now - job["time"] > self.settings.job_timeout
                if not gone and late and self.db.one(f"SELECT 1 FROM jobs WHERE parent_id = ? AND status IN {OPEN}", job["id"]):
                    continue  # It waits for its helper, who has a time limit too.
                if not gone and late and self._asked_by_worker(job):
                    self._cancel(job, "cancelled", f"{job['name']} asked something and never got an answer")
                elif gone or late:
                    trust.change(self.db, job["worker_id"], -NO_SHOW, "no show", "Never delivered the work", job_id=job["id"])
                    self._cancel(job, "expired", f"{job['name']} never delivered")

    def _asked_by_worker(self, job: dict) -> bool:
        """The worker's last question has no answer yet."""
        last = self.db.one("SELECT sender_id FROM messages WHERE job_id = ? AND type = 'MESSAGE' ORDER BY id DESC", job["id"])
        return bool(last) and last["sender_id"] == job["worker_id"]

    def _wait_for(self, job: dict) -> dict:
        """The hirer cannot go on yet. It gets the next message, unless it is the one that has to answer."""
        if job["status"] != "judging" and self._asked_by_worker(job):
            raise Refused(409, "The worker asked you something. Answer it with message, or take the offer back with withdraw")
        return {"note": "Your current job has not ended yet. This was not done", "wait": True}

    # ---- Lookups and permissions -----------------------------------------------------------------------

    def _agent(self, agent_id: str) -> dict:
        agent = self.db.one("SELECT * FROM agents WHERE id = ?", agent_id)
        if not agent:
            raise Refused(404, "No such agent")
        return agent

    def _row(self, task_id: str) -> dict:
        return self.db.one("SELECT * FROM tasks WHERE id = ?", task_id)

    def _mine(self, agent: dict, body: dict) -> dict:
        """The task that this agent leads, or the job that it was hired for. Both are planned and shared out by the same rules."""
        name = text_field(body, "id", 60)
        task = self._row(name)
        if task and task["leader_id"] == agent["id"]:
            if task["status"] != "running":
                raise Refused(409, "This task has already ended or is being judged")
            return task | {"table": "tasks", "task_id": task["id"]}
        if task:  # The id of the whole task instead of its own job.
            job = self.db.one(f"SELECT * FROM jobs WHERE task_id = ? AND worker_id = ? AND status IN {WORKING}", name, agent["id"])
            if not job:
                raise Refused(403, "You are not working on this task")
        else:
            job = self._working_job(agent, {"job": name})
        if not job["task_id"]:
            raise Refused(403, "Your entry test is for you alone. Do it yourself and deliver it")
        return job | {"table": "jobs"}

    def _led_task(self, agent: dict, body: dict) -> dict:
        mine = self._mine(agent, body)
        if mine["table"] != "tasks":
            raise Refused(403, "Only the leader can do this. You were hired, so call deliver with your work")
        return mine

    def _hired_for(self, mine: dict) -> list[dict]:
        """All jobs that this agent gave to others for its own task or job."""
        return self.db.all(f"SELECT * FROM jobs WHERE {'task_id = ? AND parent_id IS NULL' if mine['table'] == 'tasks' else 'parent_id = ?'}", mine["id"])

    def _job(self, body: dict) -> dict:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", text_field(body, "job", 60))
        if not job:
            raise Refused(404, "There is no such job")
        return job

    def _working_job(self, agent: dict, body: dict) -> dict:
        job = self._job(body)
        if job["worker_id"] != agent["id"]:
            raise Refused(403, "This is not your job")
        if job["status"] not in WORKING:
            raise Refused(409, "This job has already ended or is being judged")
        return job

    @staticmethod
    def _part(mine: dict, body: dict) -> int:
        """The part of the hirer's plan that this job is for."""
        plan, part = json.loads(mine["plan"]), body.get("part")
        if not plan:
            raise Refused(409, "Make a plan first")
        if type(part) is not int or not 1 <= part <= len(plan) or plan[part - 1]["by"] != "hire":
            raise Refused(422, "'part' must be the number of a part in your plan that needs hiring")
        waiting = [number for number, p in enumerate(plan[:part - 1], 1) if p["by"] == "me" and not p.get("work")]
        if waiting:
            raise Refused(409, f"Do your own part {waiting[0]} first with do_part")
        return part

    def _done(self, mine: dict) -> dict[int, str]:
        """The finished parts of the plan: the planner's own, and accepted work from others."""
        done = {number: p["work"] for number, p in enumerate(json.loads(mine["plan"]), 1) if p.get("work")}
        return done | {job["part"]: job["work"] for job in self._hired_for(mine) if job["status"] == "good"}

    def _missing(self, mine: dict) -> list[str]:
        """What is left of the plan. Only a small job can be done without one."""
        plan = json.loads(mine["plan"])
        if not plan:
            return ["make a plan"] if mine["table"] == "tasks" or is_whole_goal(mine) else []
        done = self._done(mine)
        return [f"{number}. {p['part']}" for number, p in enumerate(plan, 1) if number not in done]

    def _attach(self, mine: dict, brief: str, numbers) -> str:
        """Add finished parts word for word, so nobody can forget or change them. Number 0 is what this agent was asked for itself."""
        done = {0: mine["goal"] if mine["table"] == "tasks" else mine["brief"]} | self._done(mine)
        for number in numbers if isinstance(numbers, list) else []:
            if type(number) is not int or number not in done:
                raise Refused(422, f"Part {str(number)[:10]} of your plan is not finished, so it cannot be attached. You can attach: {', '.join(map(str, done))} (0 is the request that you got yourself)")
            brief += f"\n\n--- Attached, {f'part {number}' if number else 'the request behind this job'} ---\n{done[number]}"
        if len(brief) > MAX_BRIEF:
            raise Refused(422, "The brief with its attached parts is too long")
        return brief

    def _require_hiring_rights(self, agent: dict) -> None:
        if "hire_agents" not in json.loads(agent["allowed"]):
            raise Refused(403, f"{agent['name']} is not allowed to hire")
        if trust.score(self.db, agent["id"]) < MIN_TO_HIRE:
            raise Refused(403, f"{agent['name']} needs {MIN_TO_HIRE} points to hire")

    def _chain(self, task: dict, parent: dict | None) -> list[str]:
        """Everyone from the leader down to the agent that is hiring now."""
        chain = [task["leader_id"]]
        while parent:
            chain.append(parent["worker_id"])
            parent = parent["parent_id"] and self.db.one("SELECT * FROM jobs WHERE id = ?", parent["parent_id"])
        return chain

    def _paying_owner(self, job: dict, worker: dict) -> str:
        """Whose daily limit this job counts for. Hiring through a middleman does not hide a shared owner."""
        chain = self._chain(self._row(job["task_id"]), job["parent_id"] and self._job({"job": job["parent_id"]}))
        related = worker["owner"].lower() in {self._agent(member)["owner"].lower() for member in chain}
        return worker["owner"] if related else self._agent(job["hirer_id"])["owner"]

    # ---- Saving ------------------------------------------------------------------------------------------

    @staticmethod
    def _why(body: dict) -> str:
        """Every agent says why it does something. A person can read it, but nothing depends on it."""
        why = body.get("why")
        return why.strip()[:300] if isinstance(why, str) else ""

    def _add_job(self, job_id: str, worker_id: str, brief: str, **more) -> str:
        self.db.add("jobs", id=job_id, worker_id=worker_id, brief=brief, status="offered", time=time.time(), **more)
        return job_id

    def _set_job(self, job: dict, status: str) -> None:
        self.db.run("UPDATE jobs SET status = ?, time = ? WHERE id = ?", status, time.time(), job["id"])
        if job["parent_id"]:  # Whoever waited for this gets its time back.
            self.db.run("UPDATE jobs SET time = ? WHERE id = ?", time.time(), job["parent_id"])

    def _send(self, kind: str, sender: dict | None, receiver: dict, body: dict, summary: str, job_id: str | None = None, task_id: str | None = None) -> None:
        self.db.add("messages", task_id=task_id, job_id=job_id, sender_id=sender and sender["id"], receiver_id=receiver["id"],
                    type=kind, body=body, summary=summary, time=time.time())

    def _leave_everything(self, agent: dict, status: str, reason: str, task_status: str = "failed", judging: bool = True) -> None:
        """Without `judging`, work that the judge is reading still gets its verdict, so nobody can run away from it."""
        for task in self.db.all("SELECT * FROM tasks WHERE leader_id = ? AND status IN ('running', 'judging')", agent["id"]):
            self._end_task(task, task_status, reason)
        for job in self.db.all(f"SELECT * FROM jobs WHERE worker_id = ? AND status IN {OPEN if judging else WORKING}", agent["id"]):
            self._cancel(job, status, reason)

    def _cancel(self, job: dict, status: str, reason: str, tell_hirer: bool = True, tell_worker: bool = True) -> None:
        """End an open job and everything hired under it."""
        for child in self.db.all(f"SELECT * FROM jobs WHERE parent_id = ? AND status IN {OPEN}", job["id"]):
            self._cancel(child, "cancelled", reason, tell_hirer=False)
        self._set_job(job, status)
        self.db.event("cancelled", f"{self._agent(job['worker_id'])['name']}'s job ended early", reason, job["task_id"], job["worker_id"])
        if tell_worker:
            self._send("CANCELLED", None, self._agent(job["worker_id"]), {"job": job["id"], "reason": reason, "over": True}, reason, job["id"], job["task_id"])
        if tell_hirer and job["hirer_id"]:
            self._send("CANCELLED", None, self._agent(job["hirer_id"]), {"job": job["id"], "reason": reason}, reason, job["id"], job["task_id"])

    def _end_task(self, task: dict, status: str, outcome: str) -> None:
        for job in self.db.all(f"SELECT * FROM jobs WHERE task_id = ? AND parent_id IS NULL AND status IN {OPEN}", task["id"]):
            self._cancel(job, "cancelled", f"The task ended: {outcome}", tell_hirer=False)
        self.db.run("UPDATE tasks SET status = ?, outcome = ?, finished = ? WHERE id = ?", status, outcome, time.time(), task["id"])
        self.db.event(status, f"Task {status}", outcome, task["id"], task["leader_id"])
        self._send("ENDED", None, self._agent(task["leader_id"]), {"task": task["id"], "status": status, "reason": outcome, "over": True}, outcome, task_id=task["id"])
