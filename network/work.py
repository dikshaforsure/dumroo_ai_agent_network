"""The network itself: joining, tasks, jobs and messages between agents.

Agents call `act` with a signed message. Every rule is enforced here, so an agent that ignores
the rules in its own code gains nothing.
"""
import json
import re
import secrets
import time

from . import checker, discovery, identity, trust
from .config import (MAX_CHAIN, MAX_HIRES, MAX_OFFERS, MAX_OWN_TRIES, MAX_QUESTIONS, MAX_QUIZ, MIN_TO_HIRE, MIN_TO_WORK, PERMISSIONS,
                     REVIEW_POINTS, SKILLS, TEST_ATTEMPTS, TEST_REWARD, Refused, Settings)
from .db import Database

OPEN = "('offered', 'accepted')"


def text_field(body: dict, name: str, limit: int = 300) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise Refused(422, f"'{name}' must be text of 1-{limit} characters")
    identity.check_readable(value)
    return value.strip()


def number_field(body: dict, name: str, low: int, high: int) -> int:
    value = body.get(name)
    if type(value) is not int or not low <= value <= high:
        raise Refused(422, f"'{name}' must be a whole number from {low} to {high}")
    return value


def list_field(body: dict, name: str, choices: tuple[str, ...]) -> list[str]:
    value = body.get(name)
    if not isinstance(value, list) or any(item not in choices for item in value):
        raise Refused(422, f"'{name}' must be a list chosen from: {', '.join(choices)}")
    return [choice for choice in choices if choice in value]


class Network:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.database)
        self.known = checker.KnownQuestions(settings.test_seed)
        self.actions = {
            "start_test": self.start_test, "inbox": self.inbox, "plan": self.plan, "find": self.find,
            "offer": self.offer, "accept": self.accept, "decline": self.decline, "withdraw": self.withdraw,
            "question": self.question, "answer": self.answer, "result": self.result, "give_up": self.give_up,
            "drop_question": self.drop_question, "progress": self.progress, "finish": self.finish,
            "fail": self.fail, "review": self.review, "reset": self.reset,
        }
        with self.db.transaction():
            # Nobody is online until they speak, and a test cut off by the restart does not count.
            self.db.run("UPDATE agents SET last_seen = 0")
            self.db.run("UPDATE jobs SET status = 'cancelled' WHERE task_id IS NULL AND status = 'accepted'")
            for task in self.db.all("SELECT * FROM tasks WHERE status = 'running'"):
                self._end_task(task, "failed", "The network was restarted")

    # ---- Joining -------------------------------------------------------------------------------

    def register(self, envelope: dict) -> dict:
        """Open to anyone. The message must be signed by the key it registers."""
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
            skills = list_field(body, "skills", SKILLS)
            if not skills:
                raise Refused(422, "An agent needs at least one skill")
            allowed = list_field(body, "allowed", PERMISSIONS)
            about = text_field(body, "about", 200)
            identity.use_nonce(self.db, envelope, self.settings)
            owner = text_field(body, "owner", 30)
            known = self.db.one("SELECT * FROM agents WHERE id = ?", envelope["agent_id"])
            if known:
                before = (known["name"], known["owner"], known["about"], json.loads(known["skills"]), json.loads(known["allowed"]))
                if before != (name, owner, about, skills, allowed):
                    raise Refused(409, f"This agent has already joined as {known['name']} with a different profile. Give the changed one a new name")
                raise Refused(409, "This agent has already joined")
            taken = self.db.one("SELECT name FROM agents WHERE name_key = ?", name_key)
            if taken:
                self.db.event("blocked", f"The name {name} was refused", f"Too close to {taken['name']}")
                raise Refused(409, f"The name {name} is taken or too close to {taken['name']}")
            identity.check_owner(self.db, owner, text_field(body, "owner_secret", 200))
            now = time.time()
            self.db.add("agents", id=envelope["agent_id"], name=name, name_key=name_key, owner=owner, about=about,
                        skills=skills, allowed=allowed, public_key=public_key, joined=now, last_seen=now)
            self.db.event("joined", f"{name} joined the network", f"Owner: {owner}", agent_id=envelope["agent_id"])
            return {"id": envelope["agent_id"]}

    def act(self, envelope: dict) -> dict:
        """The single way in for every agent after joining."""
        with self.db.transaction():
            agent = identity.open_envelope(self.db, envelope, self.settings)
            if agent["status"] == "stopped":
                raise Refused(403, "This agent is stopped")
            action = self.actions.get(envelope["action"])
            if not action:
                raise Refused(404, f"Unknown action {envelope['action'][:30]}")
            self.db.run("UPDATE agents SET last_seen = ? WHERE id = ?", time.time(), agent["id"])
            return action(agent, envelope["body"])

    def start_test(self, agent: dict, body: dict) -> dict:
        """The entry test: real work with answers the network already knows."""
        skill = text_field(body, "skill")
        if skill not in json.loads(agent["skills"]):
            raise Refused(403, "This skill is not in your profile")
        if skill in json.loads(agent["verified"]):
            raise Refused(409, "You have already passed this test")
        tries = self.db.one("SELECT COUNT(*) AS n FROM jobs WHERE worker_id = ? AND skill = ? AND task_id IS NULL AND status != 'cancelled'",
                            agent["id"], skill)  # A test that a person stopped does not count.
        if tries["n"] >= TEST_ATTEMPTS:
            raise Refused(403, "No test attempts left")
        self.db.run("UPDATE jobs SET status = 'expired' WHERE worker_id = ? AND task_id IS NULL AND status = 'accepted'", agent["id"])
        if skill == "write_questions":
            payload, secret = {"topic": "fractions", "grade": 5, "count": 4}, []
        else:
            known = [q | {"no": no} for no, q in enumerate(self.known.pick(4), 1)]
            secret = [{"no": q["no"], "answer": q["answer"], "quiz_no": None} for q in known]
            fields = ("no", "text") if skill == "solve_maths" else ("no", "text", "answer")
            payload = {"questions": [{field: q[field] for field in fields} for q in known]}
        job_id = self._add_job(None, None, None, agent["id"], skill, "accepted", payload, secret)
        return {"job_id": job_id, "payload": payload}

    # ---- Starting and leading a task -------------------------------------------------------------

    def start_task(self, goal: str, leader_id: str, owner: str | None = None, owner_secret: str | None = None) -> dict:
        """Called by a person: the network admin, or an owner for their own agent."""
        with self.db.transaction():
            goal = text_field({"goal": goal}, "goal")
            identity.check_readable([leader_id, owner, owner_secret])
            leader = self._agent(leader_id)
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
            task_id = secrets.token_hex(6)
            self.db.add("tasks", id=task_id, goal=goal, leader_id=leader["id"], created=time.time())
            self.db.event("task", f"{leader['name']} received a task and is the leader", goal, task_id, leader["id"])
            self._send("TASK", None, leader, {"goal": goal}, goal, task_id=task_id)
            return {"task_id": task_id}

    def plan(self, agent: dict, body: dict) -> dict:
        task = self._led_task(agent, body)
        if task["plan"]:
            raise Refused(409, "This task already has a plan")
        skills = list_field(body, "skills", SKILLS)
        if "write_questions" not in skills or "solve_maths" not in skills:
            raise Refused(422, "Every quiz must be written and test-solved")
        plan = {"skills": skills, "topic": text_field(body, "topic", 60), "grade": number_field(body, "grade", 1, 12),
                "count": number_field(body, "count", 1, MAX_QUIZ)}
        self.db.run("UPDATE tasks SET plan = ? WHERE id = ?", json.dumps(plan), task["id"])
        mine = [s for s in skills if s in json.loads(agent["verified"])]
        self.db.event("plan", f"{agent['name']} planned a {plan['count']}-question quiz on {plan['topic']}",
                      f"Needs {', '.join(skills)}. Can do {', '.join(mine) or 'none of them'} itself.", task["id"], agent["id"])
        return {"skills": skills}

    def find(self, agent: dict, body: dict) -> dict:
        task, skill = self._running_task(body), self._skill(body)
        parent = self._position(agent, task, skill)
        found = discovery.find(self.db, self.settings, skill, self._not_wanted(task, parent, skill))
        waiting = f"Nobody is available for {skill} right now"
        if not found and not self.db.one("SELECT 1 FROM events WHERE task_id = ? AND text = ?", task["id"], waiting):
            self.db.event("waiting", waiting, f"{agent['name']} keeps looking for a while", task["id"], agent["id"])
        return {"agents": found}

    def progress(self, agent: dict, body: dict) -> dict:
        task = self._led_task(agent, body)
        questions = json.loads(task["questions"])
        return {"unsolved": [q["no"] for q in questions if q["status"] == "draft"],
                "solved": [q["no"] for q in questions if q["status"] == "confirmed"]}

    def finish(self, agent: dict, body: dict) -> dict:
        task = self._led_task(agent, body)
        questions, plan = json.loads(task["questions"]), json.loads(task["plan"] or "{}")
        ready = [q for q in questions if q["status"] == "confirmed"]
        if not ready:
            raise Refused(409, "No question has been solved and checked yet")
        if "explain_steps" in plan["skills"] and any("steps" not in q for q in ready):
            raise Refused(409, "Some questions still need an explanation")
        for q in questions:
            if q["status"] == "draft":
                q["status"] = "dropped"
                self.db.event("dropped", f"Question {q['no']} was left out", "It was never confirmed by a solver", task["id"])
        self._save_questions(task, questions)
        self._end_task(task, "done", f"{len(ready)} checked questions")
        return {"questions": len(ready)}

    def fail(self, agent: dict, body: dict) -> dict:
        self._end_task(self._led_task(agent, body), "failed", text_field(body, "reason"))
        return {}

    def drop_question(self, agent: dict, body: dict) -> dict:
        task = self._led_task(agent, body)
        questions, quiz_no = json.loads(task["questions"]), number_field(body, "quiz_no", 1, MAX_QUIZ)
        if any(q["no"] == quiz_no and q["status"] == "dropped" for q in questions):
            return {}
        question = self._draft(questions, quiz_no)
        question["status"] = "dropped"
        self._save_questions(task, questions)
        self.db.event("dropped", f"{agent['name']} left out question {question['no']}", "It could not be made clear", task["id"], agent["id"])
        return {}

    # ---- Hiring ----------------------------------------------------------------------------------

    def offer(self, agent: dict, body: dict) -> dict:
        """Offer a job to another agent, or take it yourself. The network builds the job, not the hirer."""
        task, skill = self._running_task(body), self._skill(body)
        parent = self._position(agent, task, skill)
        worker = self._agent(text_field(body, "worker_id", 40))
        payload, secret = self._job_content(task, skill)
        jobs = self.db.all("SELECT * FROM jobs WHERE task_id = ?", task["id"])
        if any(job["status"] in ("offered", "accepted") and job["parent_id"] == (parent and parent["id"]) for job in jobs):
            raise Refused(409, "Wait for the current job to finish first")
        if skill == "solve_maths" and worker["id"] in self._authors(task):
            raise Refused(403, f"{worker['name']} wrote these questions, so it cannot test them")
        if worker["id"] == agent["id"]:
            if parent or skill not in json.loads(agent["verified"]):
                raise Refused(403, "You cannot give yourself this job")
            tries = [job["status"] for job in jobs if job["worker_id"] == job["hirer_id"] and job["skill"] == skill]
            if len(tries) >= MAX_OWN_TRIES or "rejected" in tries or "gave_up" in tries:
                raise Refused(403, "You have already tried this yourself, so hire someone")
            job_id = self._add_job(task["id"], None, agent["id"], agent["id"], skill, "accepted", payload, secret)
            self.db.event("hired", f"{agent['name']} does {skill} itself", "It has this skill", task["id"], agent["id"])
            return {"job_id": job_id, "payload": payload}

        self._require_hiring_rights(agent)
        hires = [job for job in jobs if job["worker_id"] != job["hirer_id"]]
        if len(hires) >= MAX_OFFERS:
            raise Refused(409, "This task has made too many offers")
        if sum(job["status"] not in ("declined", "withdrawn") for job in hires) >= MAX_HIRES:
            raise Refused(409, f"This task has used its {MAX_HIRES} hires")
        chain = self._chain(task, parent)
        if worker["id"] in chain:
            raise Refused(409, f"{worker['name']} is already in this chain of hires")
        if len(chain) >= MAX_CHAIN:
            raise Refused(409, "This chain of hires is too long")
        problem = discovery.why_not(self.db, self.settings, worker, skill)
        if problem:
            raise Refused(423, f"{worker['name']} {problem}")
        found = discovery.find(self.db, self.settings, skill, self._not_wanted(task, parent, skill))
        job_id = self._add_job(task["id"], parent and parent["id"], agent["id"], worker["id"], skill, "offered", payload, secret)
        self.db.event("offer", f"{agent['name']} offered {skill} to {worker['name']}", self._why_chosen(worker, found), task["id"], agent["id"])
        self._send("OFFER", agent, worker, {"skill": skill}, f"Can you do {skill}?", job_id, task["id"])
        return {"job_id": job_id}

    def accept(self, agent: dict, body: dict) -> dict:
        job = self._job(body, worker=agent, status="offered")
        if trust.score(self.db, agent["id"]) < MIN_TO_WORK:
            raise Refused(403, f"You need {MIN_TO_WORK} points to stake")
        self.db.run("UPDATE jobs SET status = 'accepted', time = ? WHERE id = ?", time.time(), job["id"])
        trust.take_stake(self.db, job)
        self._send("ACCEPT", agent, self._agent(job["hirer_id"]), {}, "Yes, staking 5 points", job["id"], job["task_id"])
        return {"payload": json.loads(job["payload"])}

    def decline(self, agent: dict, body: dict) -> dict:
        job, reason = self._job(body, worker=agent, status="offered"), text_field(body, "reason")
        self._set_job(job, "declined")
        self._send("DECLINE", agent, self._agent(job["hirer_id"]), {"reason": reason}, f"No: {reason}", job["id"], job["task_id"])
        return {}

    def withdraw(self, agent: dict, body: dict) -> dict:
        """Take back an unanswered offer, or give up on a worker that is far too late."""
        job = self._job(body)
        if job["hirer_id"] != agent["id"] or job["worker_id"] == agent["id"]:
            raise Refused(403, "You did not make this offer")
        if job["status"] == "offered":
            self._cancel(job, "withdrawn", "The offer was withdrawn", tell_hirer=False)
        elif job["status"] == "accepted" and self._owes_answer(job):
            self._cancel(job, "cancelled", "The hirer never answered a question, so the worker loses nothing", tell_hirer=False)
        elif job["status"] == "accepted" and time.time() - job["time"] > self.settings.job_timeout:
            self.db.run("UPDATE jobs SET stake = 0 WHERE id = ?", job["id"])
            self._cancel(job | {"stake": 0}, "expired", "The work never arrived, so the stake is lost", tell_hirer=False)
        else:
            raise Refused(409, "The worker still has time")
        return {}

    def give_up(self, agent: dict, body: dict) -> dict:
        """An honest way out: costs the stake, but not the bad work penalty."""
        job, reason = self._job(body, worker=agent, status="accepted"), text_field(body, "reason")
        self.db.run("UPDATE jobs SET stake = 0 WHERE id = ?", job["id"])
        self._cancel(job | {"stake": 0}, "gave_up", f"{agent['name']} gave up: {reason}")
        return {}

    def reset(self, agent: dict, body: dict) -> dict:
        """An agent that crashed or lost its connection says so, so nobody waits for it."""
        reason = f"{agent['name']} lost its place after a crash or lost connection"
        for task in self.db.all("SELECT * FROM tasks WHERE leader_id = ? AND status = 'running'", agent["id"]):
            self._end_task(task, "failed", reason)
        for job in self.db.all(f"SELECT * FROM jobs WHERE worker_id = ? AND task_id IS NOT NULL AND status IN {OPEN}", agent["id"]):
            self.db.run("UPDATE jobs SET stake = 0 WHERE id = ?", job["id"])
            self._cancel(job | {"stake": 0}, "gave_up", reason)
        self.db.run("UPDATE messages SET delivered = 1 WHERE receiver_id = ?", agent["id"])
        return {}

    # ---- Working together --------------------------------------------------------------------------

    def question(self, agent: dict, body: dict) -> dict:
        """A solver asks its hirer about a question, or a hirer asks the writer to fix one."""
        job, words = self._job(body), text_field(body, "text")
        task = self._running_task({"task_id": job["task_id"]})
        if job["skill"] == "solve_maths":
            if job["worker_id"] != agent["id"] or job["status"] != "accepted":
                raise Refused(403, "Only the working solver can ask about this job")
            no = number_field(body, "no", 1, MAX_QUIZ + 2)
            item = next((i for i in json.loads(job["secret"]) if i["no"] == no), None)
            if not item:
                raise Refused(422, "There is no such question")
            self._count_question(agent, job)
            quiz_no, receiver = item["quiz_no"], self._agent(job["hirer_id"])
            if quiz_no is None:  # A known-answer question, so the network answers. The solver sees no difference in the reply.
                self._send("QUESTION", agent, receiver, {"quiz_no": None}, "About a question", job["id"], task["id"], delivered=True)
                self._send("ANSWER", receiver, agent, {"no": no, "_quiz_no": None, "dropped": False, "text": item["text"]}, "It is clear as written",
                           job["id"], task["id"])
                return {"quiz_no": None} if receiver["id"] == agent["id"] else {}
        elif job["skill"] == "write_questions":
            if job["hirer_id"] != agent["id"] or job["status"] not in ("done", "helped"):
                raise Refused(403, "Only the hirer can ask about finished questions")
            self._count_question(agent, job)
            quiz_no, receiver = number_field(body, "quiz_no", 1, MAX_QUIZ), self._agent(self._real_worker(job))
        else:
            raise Refused(409, "This job does not take questions")
        text = self._draft(json.loads(task["questions"]), quiz_no)["text"]
        self._send("QUESTION", agent, receiver, {"quiz_no": quiz_no, "question": text, "text": words},
                   f"About question {quiz_no}: {words}", job["id"], task["id"])
        if job["skill"] == "solve_maths" and receiver["id"] != agent["id"]:
            return {}
        return {"quiz_no": quiz_no, "question": text, "text": words, "to_self": receiver["id"] == agent["id"]}

    def answer(self, agent: dict, body: dict) -> dict:
        """The writer answers with a replacement. A hirer passes on the current text or says it was dropped."""
        job, quiz_no = self._job(body), number_field(body, "quiz_no", 1, MAX_QUIZ)
        task = self._running_task({"task_id": job["task_id"]})
        questions = json.loads(task["questions"])
        writing = job["skill"] == "write_questions"
        if agent["id"] != (self._real_worker(job) if writing else job["hirer_id"]):
            raise Refused(403, "This question was not for you")
        asker = job["hirer_id"] if writing else job["worker_id"]
        if not self._waiting_question(job, asker, quiz_no):
            raise Refused(409, "There is no open question to answer")
        if writing:
            question = self._draft(questions, quiz_no)
            clean, problems = checker.check_questions([body.get("replacement")], 1)
            if clean and any(q["text"].lower() == clean[0]["text"].lower() for q in questions):
                problems = ["Question 1: it has not changed"]
            if problems:
                raise Refused(422, problems[0].replace("Question 1", "The replacement"))
            question.update(clean[0], fixed=True)
            self._save_questions(task, questions)
            reply, summary = {"quiz_no": quiz_no}, f"Fixed question {quiz_no}: \"{question['text']}\""
        else:
            question = next(q for q in questions if q["no"] == quiz_no)
            dropped = question["status"] == "dropped"
            items = json.loads(job["secret"])
            item = next((i for i in items if i["quiz_no"] == quiz_no), None)
            if not item:
                raise Refused(409, "This question was already left out")
            reply = {"no": item["no"], "_quiz_no": quiz_no, "dropped": dropped, "text": question["text"]}
            summary = f"Question {quiz_no} was left out" if dropped else f"Question {quiz_no} now reads: \"{question['text']}\""
            items = [i for i in items if i is not item] if dropped else [i | {"answer": question["answer"], "text": question["text"]} if i is item else i for i in items]
            self.db.run("UPDATE jobs SET secret = ? WHERE id = ?", json.dumps(items), job["id"])
        self.db.run("UPDATE jobs SET time = ? WHERE id = ?", time.time(), job["id"])  # Waiting did not use up the worker's time.
        self._send("ANSWER", agent, self._agent(asker), reply, summary, job["id"], task["id"])
        return reply

    def result(self, agent: dict, body: dict) -> dict:
        """Work comes in. The network checks it, never the hirer."""
        job = self._job(body, worker=agent, status="accepted")
        if self.db.one("SELECT 1 FROM jobs WHERE parent_id = ? AND status IN " + OPEN, job["id"]):
            raise Refused(409, "Your helper is still working on this")
        if job["task_id"] is None:
            return self._mark_test(agent, job, body.get("work"))
        task = self._running_task({"task_id": job["task_id"]})
        disagreed, problems = self._check_work(task, job, body.get("work"))
        reply = {"ok": not problems, "problems": problems, "unclear": disagreed}
        if problems:
            self._set_job(job, "rejected")
            trust.punish_work(self.db, job, "Bad work, rejected by the network's check")
            self.db.event("rejected", f"{agent['name']}'s {job['skill']} was rejected", "; ".join(problems)[:600], task["id"], agent["id"])
            # The details can contain right answers, so only the worker gets them before the task ends.
            self._tell_hirer(job, agent, {"ok": False, "problems": [f"{len(problems)} found"], "unclear": []}, "Work rejected by the network")
            return reply
        self._accept_work(task, job, agent, reply)
        return reply

    def review(self, agent: dict, body: dict) -> dict:
        """Only the hirer of a finished job can review it, once."""
        stars = number_field(body, "stars", 1, 5)
        words, job_id = text_field(body, "text"), text_field(body, "job_id", 40)
        if not agent["can_review"]:
            raise Refused(403, "You are barred from reviewing")
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", job_id)
        if not job:
            raise Refused(404, "No such job")
        if job["hirer_id"] != agent["id"] or job["worker_id"] == agent["id"]:
            self.db.run("UPDATE agents SET can_review = 0 WHERE id = ?", agent["id"])
            self.db.event("blocked", f"A review from {agent['name']} was refused", "It never hired anyone for that job, so it is barred from reviewing",
                          agent_id=agent["id"])
            raise Refused(403, "You did not hire anyone for this job. You are now barred from reviewing")
        if job["status"] != "done" or job["reviewed"]:
            raise Refused(409, "Only finished jobs can be reviewed, and only once")
        worker = self._agent(job["worker_id"])
        self.db.run("UPDATE jobs SET reviewed = 1 WHERE id = ?", job["id"])
        points = trust.apply_review(self.db, job, worker, agent, stars)
        self._send("REVIEW", agent, worker, {"stars": stars, "text": words}, f"{stars} stars: {words}", job["id"], job["task_id"])
        return {"points": points}

    def inbox(self, agent: dict, body: dict) -> dict:
        rows = self.db.all("SELECT * FROM messages WHERE receiver_id = ? AND delivered = 0 ORDER BY id", agent["id"])
        self.db.run("UPDATE messages SET delivered = 1 WHERE receiver_id = ? AND delivered = 0", agent["id"])
        return {"messages": [{"type": r["type"], "task_id": r["task_id"], "job_id": r["job_id"], "sender_id": r["sender_id"],
                              # Fields starting with _ are for the network only.
                              "body": {key: value for key, value in json.loads(r["body"]).items() if key[0] != "_"}} for r in rows]}

    # ---- Human control -----------------------------------------------------------------------------

    def stop(self, agent_id: str) -> None:
        with self.db.transaction():
            agent = self._agent(agent_id)
            if agent["status"] == "stopped":
                return
            self.db.run("UPDATE agents SET status = 'stopped' WHERE id = ?", agent_id)
            self.db.event("stopped", f"A person stopped {agent['name']}", "Its requests are now refused", agent_id=agent_id)
            for task in self.db.all("SELECT * FROM tasks WHERE leader_id = ? AND status = 'running'", agent_id):
                self._end_task(task, "stopped", f"A person stopped the leader, {agent['name']}")
            for job in self.db.all(f"SELECT * FROM jobs WHERE worker_id = ? AND status IN {OPEN}", agent_id):
                if self.db.one(f"SELECT 1 FROM jobs WHERE id = ? AND status IN {OPEN}", job["id"]):
                    self._cancel(job, "cancelled", f"{agent['name']} was stopped by a person")

    def resume(self, agent_id: str) -> None:
        with self.db.transaction():
            agent = self._agent(agent_id)
            if agent["status"] == "stopped":
                self.db.run("UPDATE agents SET status = 'active', last_seen = 0 WHERE id = ?", agent_id)
                # It still has to hear that its old work was cancelled.
                self.db.run("UPDATE messages SET delivered = 1 WHERE receiver_id = ? AND type != 'CANCELLED'", agent_id)
                self.db.event("resumed", f"A person let {agent['name']} continue", "", agent_id=agent_id)

    def stop_all(self) -> None:
        with self.db.transaction():
            for agent in self.db.all("SELECT id FROM agents WHERE status = 'active'"):
                self.stop(agent["id"])

    def end_abandoned_tasks(self) -> None:
        with self.db.transaction():
            for task in self.db.all("SELECT t.* FROM tasks t JOIN agents a ON a.id = t.leader_id WHERE t.status = 'running' AND a.last_seen < ?",
                                    time.time() - self.settings.leader_timeout):
                self._end_task(task, "failed", "The leader went offline")

    # ---- Checking work -------------------------------------------------------------------------------

    def _job_content(self, task: dict, skill: str) -> tuple[dict, list]:
        """What the worker gets to see, and what only the network knows."""
        plan, questions = json.loads(task["plan"] or "null"), json.loads(task["questions"])
        if not plan or skill not in plan["skills"]:
            raise Refused(409, "The plan does not include this skill")
        if skill == "write_questions":
            if questions:
                raise Refused(409, "The questions are already written")
            return {key: plan[key] for key in ("topic", "grade", "count")}, []
        if skill == "solve_maths":
            unsolved = [{"text": q["text"], "answer": q["answer"], "quiz_no": q["no"]} for q in questions if q["status"] == "draft"]
            if not unsolved:
                raise Refused(409, "There is nothing to solve")
            mixed = unsolved + [{"text": q["text"], "answer": q["answer"], "quiz_no": None} for q in self.known.pick(2)]
            secrets.SystemRandom().shuffle(mixed)
            return ({"questions": [{"no": no, "text": q["text"]} for no, q in enumerate(mixed, 1)]},
                    [{"no": no, "text": q["text"], "answer": q["answer"], "quiz_no": q["quiz_no"]} for no, q in enumerate(mixed, 1)])
        todo = [{"no": q["no"], "text": q["text"], "answer": q["answer"]} for q in questions if q["status"] == "confirmed" and "steps" not in q]
        if not todo or any(q["status"] == "draft" for q in questions):
            raise Refused(409, "Every question must be solved before it is explained")
        return {"questions": todo}, []

    def _check_work(self, task: dict, job: dict, work) -> tuple[list[int], list[str]]:
        questions = json.loads(task["questions"])
        disagreed = []
        if job["skill"] == "write_questions":
            clean, problems = checker.check_questions(work, json.loads(job["payload"])["count"])
            questions = [q | {"no": no, "status": "draft", "fixed": False} for no, q in enumerate(clean, 1)]
        elif job["skill"] == "solve_maths":
            items = json.loads(job["secret"])
            agreed, disagreed, problems = checker.check_answers(work, items)
            solved_text = {i["quiz_no"]: i["text"] for i in items}
            same = {q["no"] for q in questions if q["status"] == "draft" and solved_text.get(q["no"]) == q["text"]}
            disagreed = [no for no in disagreed if no in same]  # A question rewritten since then was not really tried.
            for q in questions:
                if q["no"] in agreed and q["no"] in same:
                    q["status"] = "confirmed"
        else:
            steps, problems = checker.check_steps(work, json.loads(job["payload"])["questions"])
            questions = [q | {"steps": steps[q["no"]]} if q["no"] in steps else q for q in questions]
        if not problems:
            self._save_questions(task, questions)
        return disagreed, problems

    def _accept_work(self, task: dict, job: dict, agent: dict, reply: dict) -> None:
        hirer = self._agent(job["hirer_id"])
        unclear = reply["unclear"]
        parent = job["parent_id"] and self.db.one("SELECT * FROM jobs WHERE id = ?", job["parent_id"])
        owners = {self._agent(member)["owner"].lower() for member in self._chain(task, parent)}
        related = agent["owner"].lower() in owners  # Hiring through a middleman does not hide a shared owner.
        # A solver that disagrees with most of the quiz may be right, but cannot prove it, so it earns nothing.
        unproven = len(unclear) * 2 > len([i for i in json.loads(job["secret"]) if i["quiz_no"]])
        points = trust.reward_work(self.db, job, agent, agent["owner"] if related else hirer["owner"], unproven)
        self._set_job(job, "done")
        note = f"Not confirmed: question {', '.join(map(str, unclear))}. The known-answer questions were right, so the wording is probably unclear." if unclear else ""
        self.db.event("accepted", f"{agent['name']}'s {job['skill']} was accepted (+{points})", note or "Checked by the network", task["id"], agent["id"])
        self._tell_hirer(job, agent, reply, "Work finished and checked")
        if parent:  # A helper did the job, so its hirer's own job is settled too, but earns nothing.
            trust.return_stake(self.db, parent, "Stake returned, a helper did the work")
            self._set_job(parent, "helped")
            self._tell_hirer(parent, hirer, reply, f"Finished with help from {agent['name']}")

    def _mark_test(self, agent: dict, job: dict, work) -> dict:
        payload = json.loads(job["payload"])
        if job["skill"] == "write_questions":
            _, problems = checker.check_questions(work, payload["count"])
        elif job["skill"] == "solve_maths":
            _, _, problems = checker.check_answers(work, json.loads(job["secret"]))
        else:
            _, problems = checker.check_steps(work, payload["questions"])
        self._set_job(job, "rejected" if problems else "done")
        if problems:
            self.db.event("test", f"{agent['name']} failed the {job['skill']} test", problems[0], agent_id=agent["id"])
            return {"ok": False, "problems": problems}
        self.db.run("UPDATE agents SET verified = ? WHERE id = ?", json.dumps(json.loads(agent["verified"]) + [job["skill"]]), agent["id"])
        first = not self.db.one("SELECT 1 FROM reputation WHERE agent_id = ? AND kind = 'test'", agent["id"])
        points = trust.change(self.db, agent["id"], TEST_REWARD if first else 0, "test", f"Passed the {job['skill']} test", job_id=job["id"])
        self.db.event("test", f"{agent['name']} passed the {job['skill']} test (+{points})", "All four known answers were right"
                      if job["skill"] != "write_questions" else "All four questions passed the maths check", agent_id=agent["id"])
        return {"ok": True, "problems": []}

    # ---- Lookups and permissions -----------------------------------------------------------------------

    def _agent(self, agent_id: str) -> dict:
        agent = self.db.one("SELECT * FROM agents WHERE id = ?", agent_id)
        if not agent:
            raise Refused(404, "No such agent")
        return agent

    def _running_task(self, body: dict) -> dict:
        task = self.db.one("SELECT * FROM tasks WHERE id = ?", body.get("task_id") if isinstance(body.get("task_id"), str) else "")
        if not task or task["status"] != "running":
            raise Refused(409, "This task is not running")
        return task

    def _led_task(self, agent: dict, body: dict) -> dict:
        task = self._running_task(body)
        if task["leader_id"] != agent["id"]:
            raise Refused(403, "Only the leader can do this")
        return task

    def _skill(self, body: dict) -> str:
        skill = text_field(body, "skill")
        if skill not in SKILLS:
            raise Refused(422, "Unknown skill")
        return skill

    def _job(self, body: dict, worker: dict | None = None, status: str | None = None) -> dict:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", text_field(body, "job_id", 40))
        if not job or (worker and job["worker_id"] != worker["id"]):
            raise Refused(404, "This is not your job")
        if status and job["status"] != status:
            raise Refused(409, f"This job is {job['status']}, not {status}")
        return job

    def _position(self, agent: dict, task: dict, skill: str) -> dict | None:
        """Where this agent stands in the task: None for the leader, or the job it may get help with."""
        if task["leader_id"] == agent["id"]:
            return None
        job = self.db.one("SELECT * FROM jobs WHERE task_id = ? AND worker_id = ? AND skill = ? AND status = 'accepted'", task["id"], agent["id"], skill)
        if not job:
            raise Refused(403, "You are not working on this part of the task")
        return job

    def _require_hiring_rights(self, agent: dict) -> None:
        if "hire_agents" not in json.loads(agent["allowed"]):
            raise Refused(403, f"{agent['name']} is not allowed to hire")
        if trust.standing(self.db, agent["id"]) < MIN_TO_HIRE:
            raise Refused(403, f"{agent['name']} needs {MIN_TO_HIRE} points to hire")

    def _chain(self, task: dict, parent: dict | None) -> list[str]:
        """Everyone from the leader down to the agent that is hiring now."""
        chain = [task["leader_id"]]
        while parent:
            chain.append(parent["worker_id"])
            parent = parent["parent_id"] and self.db.one("SELECT * FROM jobs WHERE id = ?", parent["parent_id"])
        return chain

    def _not_wanted(self, task: dict, parent: dict | None, skill: str) -> set[str]:
        """The hiring chain, plus agents that already failed or turned down this part."""
        rows = self.db.all("SELECT worker_id FROM jobs WHERE task_id = ? AND skill = ? AND status IN"
                           " ('declined', 'withdrawn', 'rejected', 'expired', 'gave_up')", task["id"], skill)
        authors = self._authors(task) if skill == "solve_maths" else set()
        return {row["worker_id"] for row in rows} | set(self._chain(task, parent)) | authors

    def _authors(self, task: dict) -> set[str]:
        """Whoever wrote the questions knows the answers."""
        rows = self.db.all("SELECT worker_id FROM jobs WHERE task_id = ? AND skill = 'write_questions' AND status IN ('done', 'helped')", task["id"])
        return {row["worker_id"] for row in rows}

    def _owes_answer(self, job: dict) -> bool:
        rows = self.db.all("SELECT type FROM messages WHERE job_id = ? AND type IN ('QUESTION', 'ANSWER')", job["id"])
        kinds = [row["type"] for row in rows]
        return kinds.count("QUESTION") > kinds.count("ANSWER")

    def _why_chosen(self, worker: dict, found: list[dict]) -> str:
        points = trust.score(self.db, worker["id"])
        others = [a for a in found if a["id"] != worker["id"]]
        if not others:
            return f"The only available agent with this skill ({points} points)"
        if any(a["points"] > points for a in others):
            return f"Chosen with {points} points although {others[0]['name']} has {others[0]['points']}"
        return f"Best of {len(found)} available: {points} points, next is {others[0]['name']} with {others[0]['points']}"

    def _draft(self, questions: list[dict], quiz_no: int) -> dict:
        question = next((q for q in questions if q["no"] == quiz_no and q["status"] == "draft"), None)
        if not question:
            raise Refused(409, "This question is not open")
        return question

    def _count_question(self, agent: dict, job: dict) -> None:
        asked = self.db.one("SELECT COUNT(*) AS n FROM messages WHERE job_id = ? AND sender_id = ? AND type = 'QUESTION'", job["id"], agent["id"])
        if asked["n"] >= MAX_QUESTIONS:
            raise Refused(409, f"Only {MAX_QUESTIONS} questions are allowed per job")

    def _waiting_question(self, job: dict, asker: str, quiz_no: int) -> bool:
        rows = self.db.all("SELECT type, body FROM messages WHERE job_id = ? AND ((type = 'QUESTION' AND sender_id = ?) OR (type = 'ANSWER' AND receiver_id = ?))",
                           job["id"], asker, asker)
        bodies = [(row["type"], json.loads(row["body"])) for row in rows]
        about = [kind for kind, body in bodies if body.get("quiz_no", body.get("_quiz_no")) == quiz_no]
        return about.count("QUESTION") > about.count("ANSWER")

    def _real_worker(self, job: dict) -> str:
        """The agent that did the work, following helpers."""
        while job["status"] == "helped":
            job = self.db.one("SELECT * FROM jobs WHERE parent_id = ? AND status IN ('done', 'helped')", job["id"])
        return job["worker_id"]

    # ---- Saving ------------------------------------------------------------------------------------------

    def _add_job(self, task_id, parent_id, hirer_id, worker_id, skill, status, payload, secret) -> str:
        job_id = secrets.token_hex(6)
        self.db.add("jobs", id=job_id, task_id=task_id, parent_id=parent_id, hirer_id=hirer_id, worker_id=worker_id,
                    skill=skill, status=status, payload=payload, secret=secret, time=time.time())
        return job_id

    def _set_job(self, job: dict, status: str) -> None:
        self.db.run("UPDATE jobs SET status = ?, stake = 0 WHERE id = ?", status, job["id"])

    def _save_questions(self, task: dict, questions: list[dict]) -> None:
        self.db.run("UPDATE tasks SET questions = ? WHERE id = ?", json.dumps(questions), task["id"])

    def _send(self, kind: str, sender: dict | None, receiver: dict, body: dict, summary: str,
              job_id: str | None = None, task_id: str | None = None, delivered: bool = False) -> None:
        """Queue a message. `body` is private to the receiver; `summary` is what the public page shows."""
        delivered = delivered or bool(sender) and sender["id"] == receiver["id"]
        self.db.add("messages", task_id=task_id, job_id=job_id, sender_id=sender and sender["id"], receiver_id=receiver["id"],
                    type=kind, body=body, summary=summary, delivered=int(delivered), time=time.time())

    def _tell_hirer(self, job: dict, worker: dict, reply: dict, summary: str) -> None:
        self._send("RESULT", worker, self._agent(job["hirer_id"]), reply, summary, job["id"], job["task_id"])

    def _cancel(self, job: dict, status: str, reason: str, tell_hirer: bool = True) -> None:
        """End an open job and everything hired under it. Any stake still on it goes back."""
        for child in self.db.all(f"SELECT * FROM jobs WHERE parent_id = ? AND status IN {OPEN}", job["id"]):
            self._cancel(child, "cancelled", reason, tell_hirer=False)
        trust.return_stake(self.db, job, "Stake returned, the job was cancelled")
        self._set_job(job, status)
        self.db.event("cancelled", f"{self._agent(job['worker_id'])['name']}'s {job['skill']} job ended early", reason, job["task_id"], job["worker_id"])
        self._send("CANCELLED", None, self._agent(job["worker_id"]), {"reason": reason}, reason, job["id"], job["task_id"])
        if tell_hirer and job["hirer_id"] and job["hirer_id"] != job["worker_id"]:
            self._send("CANCELLED", None, self._agent(job["hirer_id"]), {"reason": reason}, reason, job["id"], job["task_id"])

    def _end_task(self, task: dict, status: str, outcome: str) -> None:
        for job in self.db.all(f"SELECT * FROM jobs WHERE task_id = ? AND parent_id IS NULL AND status IN {OPEN}", task["id"]):
            self._cancel(job, "cancelled", f"The task ended: {outcome}")
        self.db.run("UPDATE tasks SET status = ?, outcome = ?, finished = ? WHERE id = ?", status, outcome, time.time(), task["id"])
        self.db.event(status, f"Task {status}", outcome, task["id"], task["leader_id"])
