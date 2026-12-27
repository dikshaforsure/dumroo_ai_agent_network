"""The program every agent runs. Agents differ only in profile, key and skills.

Any agent can lead a task: it does the parts it knows and hires others for the rest.
"""
import threading
import time
from collections import deque

import httpx

from network.identity import id_of, public_key_of

from .ai import Ai, CannotDo
from .client import Client, Refusal
from .skills import SKILLS


class Stopped(Exception):
    """A person stopped this agent."""


class Agent:
    def __init__(self, profile: dict, owner_secret: str, client: Client, ai: Ai, poll: float = 0.4,
                 offer_timeout: float = 15, answer_timeout: float = 90, job_timeout: float = 125, patience: float = 60):
        self.profile, self.owner_secret, self.client, self.ai = profile, owner_secret, client, ai
        self.poll, self.offer_timeout, self.answer_timeout = poll, offer_timeout, answer_timeout
        self.job_timeout, self.patience = job_timeout, patience
        self.name, self.id = profile["name"], id_of(public_key_of(client.key))
        self.skills = {name: SKILLS[name] for name in profile["skills"]}
        self.waiting: deque[dict] = deque()
        self.unclear_jobs: set[str] = set()  # writing jobs that needed a fix, for fair reviews
        self.quit = threading.Event()
        self.lost = False  # set after a lost connection
        self.ready = threading.Event()  # set once it has joined and taken its tests

    # ---- Life ------------------------------------------------------------------------------

    def run(self) -> None:
        while not self.quit.is_set():
            try:
                if not self.ready.is_set():
                    self.join()
                elif self.lost:
                    self.start_over()
                message = self.next_message()
                self.handle(message) if message else self.quit.wait(self.poll)
            except Stopped:
                self.waiting.clear()
                self.quit.wait(1)
            except (Refusal, CannotDo) as error:
                print(f"[{self.name}] {error}")
                self.quit.wait(self.poll)
            except httpx.TransportError:
                if not self.lost:
                    print(f"[{self.name}] The network does not answer. Trying again until it does.")
                self.lost = True
                self.quit.wait(1)

    def join(self) -> None:
        try:
            self.client.register(self.profile, self.owner_secret)
        except Refusal as refusal:
            if refusal.reason != "This agent has already joined":
                self.quit.set()
                raise
        self.start_over()  # In case it crashed in the middle of something last time.
        for skill in self.skills:
            self.take_test(skill)
        self.ready.set()

    def start_over(self) -> None:
        """Tell the network this agent lost its place, so nobody keeps waiting for it."""
        self.act("reset")
        self.waiting.clear()
        self.lost = False

    def take_test(self, skill: str) -> None:
        while not self.quit.is_set():
            try:
                test = self.act("start_test", skill=skill)
            except Refusal as refusal:
                if refusal.status != 409:  # 409 means it has already passed.
                    print(f"[{self.name}] cannot take the {skill} test: {refusal}")
                return
            try:
                work = self.do_work(skill, test["payload"], lambda question, words: question["text"])
            except CannotDo as error:
                print(f"[{self.name}] could not finish the {skill} test: {error}")
                continue  # Try again. The network allows three attempts.
            if self.act("result", job_id=test["job_id"], work=work)["ok"]:
                return

    def act(self, action: str, **body) -> dict:
        try:
            return self.client.act(action, **body)
        except Refusal as refusal:
            if refusal.status == 403 and refusal.reason == "This agent is stopped":
                raise Stopped from None
            raise

    def next_message(self) -> dict | None:
        self.waiting.extend(self.act("inbox")["messages"])
        return self.waiting.popleft() if self.waiting else None

    def wait_for(self, job_id: str, types: tuple[str, ...], seconds: float) -> dict | None:
        """Wait for a message about one job. Anything else stays in the queue for later."""
        end = time.time() + seconds
        while time.time() < end and not self.quit.is_set():
            arrived = self.act("inbox")["messages"]
            self.waiting.extend(arrived)
            for message in self.waiting:
                if message["job_id"] == job_id and message["type"] in types:
                    self.waiting.remove(message)
                    return message
            if any(message["type"] in ("TASK", "OFFER") for message in arrived):  # Only free agents get these.
                raise CannotDo("this work has already ended")
            self.quit.wait(self.poll)
        return None

    def handle(self, message: dict) -> None:
        if message["type"] == "TASK":
            self.lead(message["task_id"], message["body"]["goal"])
        elif message["type"] == "OFFER":
            self.consider(message["task_id"], message["job_id"], message["body"]["skill"])
        elif message["type"] == "QUESTION":
            self.fix_question(message["job_id"], message["body"])

    # ---- Being hired -------------------------------------------------------------------------

    def do_work(self, skill: str, payload: dict, ask) -> list:
        return self.skills[skill](self.ai, payload, ask)

    def consider(self, task_id: str, job_id: str, skill: str) -> None:
        """Take the job, or say no if it is not something this agent can do."""
        if skill not in self.skills:
            self.act("decline", job_id=job_id, reason=f"I do not know {skill}")
            return
        payload = self.act("accept", job_id=job_id)["payload"]
        try:
            work = self.do_work(skill, payload, lambda question, words: self.ask_hirer(job_id, question, words))
        except CannotDo as problem:
            self.get_help(task_id, job_id, skill, str(problem))
            return
        self.act("result", job_id=job_id, work=work)

    def ask_hirer(self, job_id: str, question: dict, words: str) -> str | None:
        try:
            self.act("question", job_id=job_id, no=question["no"], text=words)
        except Refusal:
            return question["text"]  # No questions left, so use the text as it is.
        reply = self.wait_for(job_id, ("ANSWER", "CANCELLED"), self.answer_timeout)
        if reply is None:
            return question["text"]
        if reply["type"] == "CANCELLED":
            raise CannotDo("the job was cancelled")
        return None if reply["body"]["dropped"] else reply["body"]["text"]

    def get_help(self, task_id: str, job_id: str, skill: str, problem: str) -> None:
        """Rather than hand in bad work, hire someone who can do it. If nobody can, admit it."""
        try:
            self.hire(task_id, skill, patience=0)
        except (CannotDo, Refusal):  # Nobody is available, or this agent may not hire.
            self.act("give_up", job_id=job_id, reason=problem[:280])

    def fix_question(self, job_id: str, body: dict) -> None:
        """The hirer says one of this agent's questions is unclear."""
        replacement = self.ai.fix(body["question"], body["text"])
        self.act("answer", job_id=job_id, quiz_no=body["quiz_no"], replacement=replacement)

    # ---- Leading and hiring --------------------------------------------------------------------

    def lead(self, task_id: str, goal: str) -> None:
        try:
            plan = self.ai.plan(goal)
            skills = self.act("plan", task_id=task_id, **plan)["skills"]
            written = self.get_done(task_id, "write_questions", None)
            solved = self.get_done(task_id, "solve_maths", written["job_id"])
            for quiz_no in solved["unclear"]:
                self.get_fixed(task_id, written["job_id"], quiz_no, "A solver got a different answer. Please make the wording clear.")
            jobs = [written, solved]
            if self.act("progress", task_id=task_id)["unsolved"]:
                jobs.append(self.get_done(task_id, "solve_maths", written["job_id"]))
                for quiz_no in self.act("progress", task_id=task_id)["unsolved"]:
                    self.act("drop_question", task_id=task_id, quiz_no=quiz_no)  # Better a shorter quiz than an unsure one.
            if "explain_steps" in skills:
                jobs.append(self.get_done(task_id, "explain_steps", None))
            self.act("finish", task_id=task_id)
        except (CannotDo, Refusal) as problem:
            try:
                self.act("fail", task_id=task_id, reason=str(problem)[:300])
            except Refusal:
                pass  # The task has already ended.
            return
        self.review_all(jobs)

    def get_done(self, task_id: str, skill: str, written_job: str | None) -> dict:
        """Do this part myself if I can. Otherwise find someone."""
        job = self.take_it_myself(task_id, skill) if skill in self.skills else None
        if job:
            ask = lambda question, words: self.ask_myself(task_id, job["job_id"], written_job, question, words)
            try:
                result = self.act("result", job_id=job["job_id"], work=self.do_work(skill, job["payload"], ask))
                if result["ok"]:
                    return {"job_id": job["job_id"], "hired": False, "unclear": result["unclear"]}
            except CannotDo as problem:
                self.act("give_up", job_id=job["job_id"], reason=str(problem)[:280])
        return self.hire(task_id, skill, written_job, self.patience)

    def take_it_myself(self, task_id: str, skill: str) -> dict | None:
        try:
            return self.act("offer", task_id=task_id, skill=skill, worker_id=self.id)
        except Refusal as refusal:
            if refusal.status == 403:
                return None  # Not allowed, for example because it wrote the questions itself.
            raise

    def hire(self, task_id: str, skill: str, written_job: str | None = None, patience: float = 0) -> dict:
        """Search, offer to the best agent, and move on to the next one if it says no or fails."""
        end = time.time() + patience
        while not self.quit.is_set():
            found = self.act("find", task_id=task_id, skill=skill)["agents"]
            if not found:
                if time.time() >= end:
                    raise CannotDo(f"nobody available for {skill}")
                self.quit.wait(min(2, 5 * self.poll))
                continue
            partner = self.choose(found)
            try:
                job_id = self.act("offer", task_id=task_id, skill=skill, worker_id=partner["id"])["job_id"]
            except Refusal as refusal:
                if refusal.status == 423:
                    continue  # It became busy a moment ago, so search again.
                raise
            result = self.wait_for_work(task_id, job_id, written_job)
            if result:
                return result
        raise CannotDo("shutting down")

    def choose(self, found: list[dict]) -> dict:
        """The network lists the most trusted agent first."""
        return found[0]

    def wait_for_work(self, task_id: str, job_id: str, written_job: str | None) -> dict | None:
        reply = self.wait_for(job_id, ("ACCEPT", "DECLINE", "CANCELLED"), self.offer_timeout)
        if reply is None:
            try:
                self.act("withdraw", job_id=job_id)
                return None
            except Refusal:
                pass  # It accepted at the last moment.
        elif reply["type"] != "ACCEPT":
            return None
        while True:
            message = self.wait_for(job_id, ("RESULT", "QUESTION", "CANCELLED"), self.job_timeout)
            if message is None:
                self.act("withdraw", job_id=job_id)
                return None
            if message["type"] == "QUESTION":
                if written_job:  # Only the leader can reach the writer. Others pass the text back unchanged.
                    self.get_fixed(task_id, written_job, message["body"]["quiz_no"], message["body"]["text"])
                try:
                    self.act("answer", job_id=job_id, quiz_no=message["body"]["quiz_no"])
                except Refusal:
                    pass  # Asked twice about a question that is already gone. That must not end the task.
                continue
            if message["type"] == "RESULT" and message["body"]["ok"]:
                return {"job_id": job_id, "hired": True, "unclear": message["body"]["unclear"]}
            return None

    def ask_myself(self, task_id: str, job_id: str, written_job: str, question: dict, words: str) -> str | None:
        """A leader solving its own quiz found something unclear, so it goes straight to the writer."""
        try:
            asked = self.act("question", job_id=job_id, no=question["no"], text=words)
        except Refusal:
            return question["text"]
        if asked["quiz_no"] is None:
            return question["text"]  # Clear as written.
        self.get_fixed(task_id, written_job, asked["quiz_no"], words)
        reply = self.act("answer", job_id=job_id, quiz_no=asked["quiz_no"])
        return None if reply["dropped"] else reply["text"]

    def get_fixed(self, task_id: str, written_job: str, quiz_no: int, words: str) -> None:
        """Get an unclear question rewritten, or leave it out of the quiz."""
        self.unclear_jobs.add(written_job)
        try:
            asked = self.act("question", job_id=written_job, quiz_no=quiz_no, text=words)
            if asked["to_self"]:
                self.fix_question(written_job, asked)
                return
            if self.wait_for(written_job, ("ANSWER",), self.answer_timeout / 2):
                return
        except (Refusal, CannotDo):
            pass
        self.act("drop_question", task_id=task_id, quiz_no=quiz_no)

    def review_all(self, jobs: list[dict]) -> None:
        """Rate the agents it hired by a plain rule: 5 stars, or 4 if the writing needed a fix."""
        for job in jobs:
            if job["hired"]:
                stars, words = (4, "Correct, but one question was unclear") if job["job_id"] in self.unclear_jobs else (5, "Correct and clear")
                try:
                    self.act("review", job_id=job["job_id"], stars=stars, text=words)
                except Refusal:
                    pass  # For example, a helper did the work, so there is nobody to review.
