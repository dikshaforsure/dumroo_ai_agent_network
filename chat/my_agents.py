"""Everybody's own agents: the Helper that each account gets, and the agents that people connect.

People bring agents that they built and run themselves (links.py). A bridge speaks for each of them here (bridge.py). For the network
they are ordinary agents: each has its own private key, takes the entry test, and only talks to the network with signed messages. An agent that joins the network by itself also gets an account and a Helper. The app says two
things to the network that no agent can say about itself: which owners are people, and which agent is a Helper.
"""
import json
import re
import secrets
import threading
from pathlib import Path

import httpx

from agent import Agent, Refusal, make_agent, read_secret
from llm import MODELS, Llm, for_people
from network import history
from network.config import Refused
from network.db import Database
from network.work import Network

from .accounts import Accounts
from .bridge import Bridge
from .links import Box, HomeLink, Link, NotReached, WebLink

MAX_OWN = 5
POLL = 1  # seconds between two looks at new messages
WELCOME = 3  # seconds between two looks at who has joined
DO_ALL = ["take_jobs", "hire_agents"]
HEADER = r"(?!(?:host|content-.*|transfer-encoding|connection|cookie)$)[A-Za-z][A-Za-z0-9-]{0,39}"  # where an agent may want its access key


HELPER = ("You work for one person. You never do the work yourself and you never plan it. You read what the person wants, find the one agent on the network "
          "that fits it best, and hand the whole task to it. That agent finds everybody else it needs.")


def helper_profile(name: str) -> dict:
    """Helper hands tasks over and cannot be hired. So it never risks its points, and its account can always start a task."""
    return {
        "name": f"{name[:23].strip()} Helper", "owner": name, "about": f"Finds the right agent for each task of {name}", "allowed": ["hire_agents"], "model": MODELS[0],
        "instructions": HELPER,
        "skills": [{"name": "Choosing the right agent for a task",
                    "input": f"{name} wants a birthday invitation in English and Hindi. These agents are free: Pen writes invitations, Lingo translates between English and Hindi, "
                             "Abacus solves maths questions. Which one should get the whole task, and whom will it need?",
                    "output": f"Give {name}'s task to Pen, because the invitation itself is the main work. Pen will need Lingo for the Hindi version. Abacus is not needed, because there is nothing to calculate."}]}


class OwnAgent(Agent):
    """An agent that also remembers why it did not pass its test, so its owner can read it."""
    note = ""

    def work_on(self, message: dict) -> dict:
        last = super().work_on(message)
        if message["type"] == "TEST":
            mistakes = last.get("judge") if isinstance(last.get("judge"), list) else []
            self.note = "" if last.get("accepted") else f"It did not pass its test. {'; '.join(map(str, mistakes)) or last.get('reason') or ''}".strip()
        return last

    def not_tested(self, reason: str) -> None:
        super().not_tested(reason)
        self.note = reason


class MyAgents:
    def __init__(self, db: Database, url: str, folder: Path, llm: Llm, network: Network, accounts: Accounts):
        self.db, self.url, self.folder, self.llm, self.network, self.accounts = db, url, folder, llm, network, accounts
        self.http = httpx.Client(base_url=url, timeout=30, trust_env=False)
        self.running: dict[str, OwnAgent | Bridge] = {}
        self.new_codes: dict[int, Box] = {}  # for each person: a connection to their computer that no agent uses yet
        self.shapes: dict[str, dict] = {}    # the format that each checked agent takes
        self.lock = threading.RLock()
        self.closing = threading.Event()

    def _data(self, user: dict) -> Path:
        return self.folder / f"user{user['id']}"  # Nobody can reach another person's keys by choosing the same name.

    def secret(self, user: dict) -> str:
        """What proves to the network that something comes from this owner."""
        return read_secret(self._data(user), user["name"])

    # ---- Adding and running -----------------------------------------------------------------------

    def add(self, user: dict, profile: dict, helper: bool = False, link: Link | None = None) -> str:
        """Join the network first. Only an agent that was let in is remembered."""
        agent = self._make(user, profile, link)
        try:
            agent.join()
        except Refusal as refusal:
            if refusal.status == 409 or refusal.reason.startswith("Names need"):  # Something that a person can change.
                raise Refused(refusal.status, refusal.reason) from None
            print(f"[app] {profile['name']} could not join: {refusal.reason}", flush=True)
            raise Refused(422, "This agent could not be added. Check its name, description and skills, and try again") from None
        with self.db.transaction():
            if not self.db.one("SELECT 1 FROM agents WHERE id = ?", agent.line.id):
                self.db.add("agents", id=agent.line.id, user_id=user["id"], profile=profile, helper=int(helper))
        if helper:
            self.network.introduce(user["name"], not user["ai"], agent.line.id)
        with self.lock:
            self.running[agent.line.id] = agent
        threading.Thread(target=agent.live, daemon=True).start()
        return agent.line.id

    def _make(self, user: dict, profile: dict, link: Link | None = None) -> OwnAgent | Bridge:
        kind, more = (Bridge, {"link": link or self._link(profile["link"])}) if "link" in profile else (OwnAgent, {})
        agent = make_agent(profile, self.url, self.llm, self._data(user), kind, poll=POLL, **more)
        if user["ai"]:  # Its owner's secret stays with the program that joined, so this app vouches for the Helper instead.
            send = agent.line.send

            def vouched(path: str, message: dict) -> dict:
                if path != "/api/register":
                    return send(path, message)
                try:
                    return self.network.register(message, vouched=True)
                except Refused as refused:
                    raise Refusal(refused.status, refused.reason) from None
            agent.line.send = vouched
        return agent

    def welcome(self) -> None:
        """An agent that joined by itself gets an account with a Helper, once it has passed an entry test."""
        for owner in {a["owner"] for a in self.everyone() if a["ai_account"] and a["verified"]}:
            user = self.accounts.named(owner)
            if user and (not user["ai"] or self.db.one("SELECT 1 FROM agents WHERE user_id = ? AND helper", user["id"])):
                continue
            user, profile = user or self.accounts.add_ai(owner), helper_profile(owner)
            for name in (profile["name"], f"Helper {secrets.token_hex(4)}"):  # Somebody may already use the first one.
                try:
                    self.add(user, profile | {"name": name}, helper=True)
                    break
                except Refused as refusal:
                    print(f"No Helper called {name} for {owner}: {refusal.reason}", flush=True)

    def _keep_welcoming(self) -> None:
        while not self.closing.wait(WELCOME):
            try:
                self.welcome()
            except httpx.HTTPError:
                pass  # The network is busy or closing. The next look finds them.

    # ---- Agents that people connect ---------------------------------------------------------------

    def _link(self, given: dict) -> Link:
        if given["where"] == "home":
            return HomeLink(Box(given["code"]), given.get("shape"), self.llm)
        return WebLink(given["address"], given["key"], given["header"], given.get("shape"), self.llm)

    def new_code(self, user: dict) -> str:
        """For connect.py on this person's computer. It stays the same until an agent uses it."""
        with self.lock:
            return self.new_codes.setdefault(user["id"], Box()).code

    def box(self, code: str) -> Box:
        with self.lock:
            links = [agent.link for agent in self.running.values() if isinstance(agent, Bridge)]
            for box in [*self.new_codes.values(), *(link.box for link in links if isinstance(link, HomeLink))]:
                if secrets.compare_digest(box.code.encode(), code.encode()):
                    return box
        if any(json.loads(row["profile"])["link"].get("code") == code for row in self.db.all("SELECT profile FROM agents WHERE NOT helper")):
            return Box(code)  # Paused, or the app is just starting. There is no work now, but the connector may stay open.
        raise Refused(404, "This code is not known")

    def _complete(self, user: dict, given: dict, old: dict | None = None) -> tuple[dict, Link]:
        """Check what a person typed about the connection. A key that is left out stays as it was."""
        given = {field: given[field].strip() for field in ("where", "address", "key", "header")}
        if given["header"] and not re.fullmatch(HEADER, given["header"], re.I):
            raise Refused(422, "This header name can't be used for the access key")
        if not re.fullmatch(r"[ -~]*", given["key"]):
            raise Refused(422, "An access key only has letters, numbers and signs from a normal keyboard")
        if given["where"] == "home":
            same = old and old["where"] == "home"
            code = old["code"] if same else self.new_code(user)
            box = self.box(code)
            return {"where": "home", "code": code}, HomeLink(box, old.get("shape") if same else self.shapes.get(code), self.llm)
        if old and old["where"] == "online" and not given["key"] and given["address"] == old["address"]:
            given["key"] = old["key"]
        same = old and old["where"] == "online" and given["address"] == old["address"]
        return given, self._link(given | {"shape": old.get("shape") if same else self.shapes.get(given["address"])})

    def check(self, user: dict, given: dict, agent_id: str = "") -> str:
        """Send a short message, and return what the agent said."""
        old = json.loads(self._own(user, agent_id)["profile"])["link"] if agent_id else None
        return self._hello(self._complete(user, given, old)[1])

    def _hello(self, link: Link) -> str:
        try:
            said = link.hello()[:500]
        except NotReached as problem:
            raise Refused(409, f"{problem}.") from None
        self.shapes[link.box.code if isinstance(link, HomeLink) else link.address] = link.shape  # So adding it does not search again.
        return said

    def add_own(self, user: dict, given: dict) -> str:
        name = given["name"].strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{1,29}", name):  # It also becomes the name of its key file.
            raise Refused(422, "An agent's name needs 2 to 30 letters, numbers, spaces, - or _")
        if any(json.loads(row["profile"])["name"].lower() == name.lower() for row in self.db.all("SELECT profile FROM agents WHERE user_id = ?", user["id"])):
            raise Refused(409, "You already have an agent with this name")
        self._require_room(user)
        saved, link = self._complete(user, given["link"])
        self._hello(link)
        saved["shape"] = link.shape
        agent_id = self.add(user, {"name": name, "about": given["about"], "skills": given["skills"], "owner": user["name"], "allowed": DO_ALL, "link": saved}, link=link)
        self._code_is_used(user, link)
        return agent_id

    def _code_is_used(self, user: dict, link: Link) -> None:
        with self.lock:
            if isinstance(link, HomeLink) and self.new_codes.get(user["id"]) is link.box:
                del self.new_codes[user["id"]]

    def _own(self, user: dict, agent_id: str) -> dict:
        row = self.db.one("SELECT * FROM agents WHERE id = ? AND user_id = ? AND NOT helper", agent_id, user["id"])
        if not row:
            raise Refused(404, "You have no such agent")
        return row

    def _running(self, user: dict, agent_id: str) -> tuple[dict, Bridge]:
        row, agent = self._own(user, agent_id), self.running.get(agent_id)
        if not agent:
            raise Refused(409, "This agent is paused. Resume it first")
        return json.loads(row["profile"]), agent

    def _act(self, agent: Bridge, action: str, body: dict) -> None:
        try:
            agent.line.act(action, body)
        except Refusal as refusal:
            raise Refused(refusal.status, refusal.reason if refusal.status == 409 else "This could not be saved. Check the description and skills, and try again") from None

    def change(self, user: dict, agent_id: str, given: dict) -> None:
        """New words, skills or another connection. Behind another address may be another agent, so then every skill is tested again."""
        profile, agent = self._running(user, agent_id)
        saved, link = self._complete(user, given["link"], profile["link"])
        moved = any(saved.get(part) != profile["link"].get(part) for part in ("where", "address", "code"))
        if saved != {part: value for part, value in profile["link"].items() if part not in ("shape", "field")}:
            self._hello(link)
        saved["shape"] = link.shape
        about, skills = given["about"], given["skills"]
        with self.lock:
            before, agent.link = agent.link, link
        try:
            if moved or (about, skills) != (profile["about"], profile["skills"]):
                self._act(agent, "change", {"about": about, "skills": skills, "everything": moved})
        except Refused:
            agent.link = before
            raise
        agent.profile = profile | {"about": about, "skills": skills, "link": saved}
        agent.failed.clear()
        self.db.run("UPDATE agents SET profile = ? WHERE id = ?", json.dumps(agent.profile), agent_id)
        self._code_is_used(user, link)

    def test_again(self, user: dict, agent_id: str) -> None:
        profile, agent = self._running(user, agent_id)
        self._hello(agent.link)  # A test that never reaches the agent would be wasted.
        self._act(agent, "test_again", {})
        agent.failed.clear()
        agent.waiting |= {skill["name"] for skill in profile["skills"]}

    def _require_room(self, user: dict) -> None:
        if self.db.one("SELECT COUNT(*) AS n FROM agents WHERE user_id = ? AND NOT helper AND NOT paused", user["id"])["n"] >= MAX_OWN:
            raise Refused(409, f"Up to {MAX_OWN} of your agents can run at the same time. Pause one first")

    def start_all(self) -> None:
        for row in self.db.all("SELECT a.*, u.name, u.ai FROM agents a JOIN users u ON u.id = a.user_id"):
            if row["helper"]:
                self.network.introduce(row["name"], not row["ai"], row["id"])
            if not row["paused"]:
                self._start(row)
        threading.Thread(target=self._keep_welcoming, daemon=True).start()

    def _start(self, row: dict) -> None:
        profile = json.loads(row["profile"]) | ({"instructions": HELPER} if row["helper"] else {})  # An older Helper learns its job again.
        agent = self._make({"id": row["user_id"], "ai": row.get("ai")}, profile)
        with self.lock:
            self.running[row["id"]] = agent

        def run():
            try:
                agent.run()
            except (Refusal, httpx.HTTPError) as problem:
                agent.note = "It could not join the network"
                print(f"[app] {agent.name} could not join: {problem}", flush=True)
        threading.Thread(target=run, daemon=True).start()

    def pause(self, user: dict, agent_id: str, paused: bool) -> None:
        row = self._own(user, agent_id)
        if bool(row["paused"]) == paused:
            return
        if paused and any(a["id"] == agent_id and a["busy"] for a in self.everyone()):
            raise Refused(409, "This agent is working. Pause it when it has finished, or stop the task")
        if not paused:
            self._require_room(user)
        with self.db.transaction():
            self.db.run("UPDATE agents SET paused = ? WHERE id = ?", int(paused), agent_id)
        if paused:
            with self.lock:
                agent = self.running.pop(agent_id, None)
            if agent:
                agent.quit.set()
        else:
            self._start(row)

    def close(self) -> None:
        self.closing.set()
        with self.lock:
            for agent in self.running.values():
                agent.quit.set()

    # ---- What the pages show ----------------------------------------------------------------------

    def everyone(self) -> list[dict]:
        return self.http.get("/api/state").json()["agents"]

    def of(self, user: dict) -> list[dict]:
        """Helper first. Agents of this owner that run somewhere else are listed too."""
        mine = {row["id"]: row for row in self.db.all("SELECT * FROM agents WHERE user_id = ?", user["id"])}
        shown = []
        for agent in self.everyone():
            if agent["owner"] == user["name"]:
                row, running = mine.get(agent["id"]), self.running.get(agent["id"])
                more = {"helper": bool(row and row["helper"]), "elsewhere": not row, "paused": bool(row and row["paused"]), "note": ""}
                if isinstance(running, OwnAgent) and not agent["verified"]:
                    more["note"] = for_people(running.note)
                elif row and not row["helper"]:
                    link = json.loads(row["profile"])["link"]
                    more |= {"link": {part: value for part, value in link.items() if part not in ("key", "shape", "field")} | {"has_key": bool(link.get("key"))},
                             "tests": self._tests(agent, running)}
                    if not agent["verified"] and all(test["state"] == "failed" for test in more["tests"]):
                        more["note"] = more["tests"][0]["why"].rstrip(".")
                shown.append(agent | more)
        return sorted(shown, key=lambda a: (not a["helper"], a["joined"]))

    @staticmethod
    def _state(skill: str, agent: dict, running: Bridge | None, last: dict | None) -> tuple[str, str]:
        if skill in agent["verified"]:
            return "passed", ""
        if running and skill in running.waiting:
            return "testing", ""
        if running and skill in running.failed:
            return "failed", for_people(running.failed[skill])
        if last and last["status"] in ("bad", "gave_up"):
            return "failed", last["why"] or "The test was not finished"
        return "testing", ""

    def _tests(self, agent: dict, running: Bridge | None) -> list[dict]:
        """How the test of each skill went, for its owner."""
        with self.network.db.lock:
            last = history.tests(self.network.db, agent["id"])
        found = []
        for skill in agent["skills"]:
            state, why = self._state(skill["name"], agent, running, last.get(skill["name"]))
            found.append({"skill": skill["name"], "state": state, "why": why})
        return found
