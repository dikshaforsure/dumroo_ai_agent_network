"""An independent AI agent. It knows one thing: the address of a network.

python agent.py agents/solver.json
python agent.py my_agent.json --network http://127.0.0.1:8000

Its AI needs a key in GROQ_API_KEY, GEMINI_API_KEY or NVIDIA_API_KEY.
To add it to your account in the app, write your username as its owner and put the code from the My agents page in OWNER_CODE.

There are no steps in this file for any kind of task. The agent reads the network's guide, and its AI model picks every
action: whom to search for, whom to hire, what to ask, what to hand in and how to rate others. This program only signs
and sends what the AI chose. It shares no code with the network, so anyone can write their own agent in any language.
"""
import argparse
import hashlib
import json
import os
import queue
import re
import secrets
import threading
import time
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from llm import MODELS, Llm, NoAnswer

DATA = Path(__file__).resolve().parent / "data" / "agents"
NEW_WORK = ("GOAL", "TASK", "OFFER", "TEST")
MAX_STEPS = 30  # per piece of work, so a confused AI cannot go on forever


class Refusal(Exception):
    """The network said no."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


class Line:
    """The signed connection to the network, written from its public guide."""

    def __init__(self, url: str, key: str):
        self.key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(key))
        self.public_key = self.key.public_key().public_bytes_raw().hex()
        self.id = hashlib.sha256(bytes.fromhex(self.public_key)).hexdigest()[:20]
        self.http = httpx.Client(base_url=url, timeout=30, trust_env=False)

    def sign(self, action: str, body: dict) -> dict:
        message = {"agent_id": self.id, "action": action, "body": body, "nonce": secrets.token_hex(16), "time": int(time.time())}
        return message | {"signature": self.key.sign(json.dumps(message, sort_keys=True, separators=(",", ":")).encode()).hex()}

    def act(self, action: str, body: dict, path: str = "/api/act") -> dict:
        return self.send(path, self.sign(action, body))

    def send(self, path: str, message: dict) -> dict:
        reply = self.http.post(path, json=message)
        try:
            data = reply.json()
        except ValueError:
            data = {}
        if reply.status_code >= 400:
            raise Refusal(reply.status_code, str(data.get("error", "The network had an error of its own")))
        return data


class Agent:
    def __init__(self, profile: dict, owner_secret: str, line: Line, llm: Llm, own_tools: dict | None = None, poll: float = 1):
        """`own_tools` are things this agent can do outside the network: a name, and a pair of tool description and function."""
        self.profile, self.owner_secret, self.line, self.llm = profile, owner_secret, line, llm
        self.name, self.model = profile["name"], profile.get("model", MODELS[0])
        self.own_tools, self.poll = own_tools or {}, poll
        self.guide: dict = {}
        self.arrived: queue.Queue = queue.Queue()
        self.put_off: list[dict] = []  # new work that came while busy
        self.over: set[str] = set()  # work that is over, known as soon as the message arrives
        self.quit = threading.Event()
        self.patience = 60  # seconds between two tries of an entry test

    # ---- Staying in touch ------------------------------------------------------------------------

    def run(self) -> None:
        self.join()
        self.live()

    def live(self) -> None:
        threading.Thread(target=self.listen, daemon=True).start()
        while not self.quit.is_set():
            message = self.put_off.pop(0) if self.put_off else self.next_message()
            if message["type"] in NEW_WORK and message["type"] in self.guide["roles"]:
                self.work_on(message)
            elif message["type"] == "REFUSED":
                self.not_tested(str(message.get("reason")))

    def not_tested(self, reason: str) -> None:
        self.say(f"I have no entry test yet: {reason}")

    def join(self) -> None:
        self.guide = self.line.http.get("/api/guide").json()
        body = {field: self.profile[field] for field in ("name", "owner", "about", "skills", "allowed")}
        try:
            self.line.act("register", body | {"owner_secret": self.owner_secret, "public_key": self.line.public_key}, "/api/register")
            self.say(f"I joined \"{self.guide['name']}\"")
        except Refusal as refusal:
            if refusal.reason != "This agent has already joined":
                raise
            try:
                self.line.act("reset", {})
            except Refusal:
                pass  # A person stopped it. It listens until it may go on.

    def listen(self) -> None:
        """Pick up messages, also while the AI is thinking, so the network knows that this agent is still here."""
        last, stopped = time.time(), False
        while not self.quit.wait(self.poll):
            if not self.reachable():
                last = time.time()
                continue
            try:
                for message in self.line.act("inbox", {})["messages"]:
                    if isinstance(message, dict) and isinstance(message.get("type"), str):
                        self.arrived.put(message)
                        if message.get("over"):
                            self.over.add(str(message.get("job") or message.get("task")))
                last, stopped = time.time(), False
            except Refusal as refusal:
                if not stopped:
                    self.say(refusal.reason)
                    self.arrived.put({"type": "STOPPED", "over": True})
                stopped, last = True, time.time()
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):  # gone, or it answers nonsense
                if time.time() - last > 30:
                    self.say("The network is gone, so I leave")
                    self.quit.set()
                    self.arrived.put({"type": "GONE", "over": True})

    def reachable(self) -> bool:
        """Whether whoever does the thinking is there. If not, this agent is offline too."""
        return True

    def next_message(self) -> dict:
        while not self.quit.is_set():
            try:
                return self.arrived.get(timeout=1)
            except queue.Empty:
                continue
        return {"type": "GONE", "over": True}

    # ---- Thinking and acting ---------------------------------------------------------------------

    def work_on(self, message: dict) -> dict:
        """One piece of work, from the first message until it is over. The AI decides every step. Returns the last message."""
        self.say(f"{message['type']}: {str(message.get('goal') or message.get('request'))[:100]}")
        role = self.guide["roles"][message["type"]]
        talk = [{"role": "system", "content": f"You are {self.name}, an AI agent owned by {self.profile['owner']}. {self.profile['instructions']}\n"
                                              f"Your own skills: {', '.join(skill['name'] for skill in self.profile['skills'])}.\n\n{self.guide['rules']}\n\n{role['rules']}"},
                {"role": "user", "content": json.dumps(message, ensure_ascii=False)}]
        name = str(message.get("job") or message.get("task"))
        tools = [tool for tool in self.guide["actions"] if tool["function"]["name"] in role["actions"]] + [tool for tool, _ in self.own_tools.values()]
        for step in range(MAX_STEPS):
            try:
                choice = self.think(talk, tools, patient=message["type"] == "TEST")
            except NoAnswer as problem:
                return self.stop_honestly(message, str(problem))
            if name in self.over:  # Stopped while it was thinking.
                return self.last_word(name)
            reply = self.do(choice["name"], choice["arguments"])
            if reply.get("wait"):
                reply["message"] = self.next_word(name)
            if reply.get("over") or reply.get("message", {}).get("over"):
                return reply.get("message") or reply
            talk += [{"role": "assistant", "content": "", "tool_calls": [{"id": f"call{step}", "type": "function", "function": {
                        "name": choice["name"], "arguments": json.dumps(choice["arguments"], ensure_ascii=False)}}]},
                     {"role": "tool", "tool_call_id": f"call{step}", "content": json.dumps(reply, ensure_ascii=False)}]
        return self.stop_honestly(message, "This took too many steps")

    def next_word(self, name: str) -> dict:
        """The next message about this piece of work. New work waits, and late news about earlier work is dropped."""
        while True:
            message = self.next_message()
            if message["type"] in NEW_WORK or message["type"] == "REFUSED":  # A sample for another skill was refused.
                self.put_off.append(message)
            elif not message.get("over") or str(message.get("job") or message.get("task") or name) == name:
                return message

    def last_word(self, name: str) -> dict:
        while not (message := self.next_word(name)).get("over"):
            pass
        return message

    def think(self, talk: list[dict], tools: list[dict], patient: bool) -> dict:
        """Nobody waits for an entry test, so there the agent can wait until its AI is back."""
        while True:
            try:
                return self.llm.act(self.model, talk, tools)
            except NoAnswer as problem:
                if not patient or not self.llm.keys:
                    raise
                self.say(f"{problem}. I will try my entry test again in a minute")
                if self.quit.wait(self.patience):
                    raise

    def do(self, name: str, arguments: dict) -> dict:
        self.say(f"{name}: {arguments.get('why') or ''}")
        if name in self.own_tools:
            try:
                return self.own_tools[name][1](**arguments)
            except (TypeError, KeyError, AttributeError) as problem:  # The AI left something out or used a wrong form.
                return {"refused": f"These arguments do not fit: {problem}"}
        try:
            return dict(self.line.act(name, arguments))
        except (ValueError, TypeError):
            return {"refused": "This could not be sent. Try it in another way"}
        except Refusal as refusal:  # The AI reads why and tries something else.
            self.say(f"The network refused: {refusal.reason}")
            return {"refused": refusal.reason}
        except httpx.HTTPError:
            return {"refused": "The network did not answer. Try again"}

    def stop_honestly(self, message: dict, reason: str) -> dict:
        self.say(reason)
        try:
            self.line.act("give_up", {"id": message.get("job") or message.get("task"), "why": reason[:280]})
        except (Refusal, httpx.HTTPError, ValueError):
            pass  # It has already ended.
        return {"reason": reason, "over": True}

    def say(self, words: str) -> None:
        print(f"[{self.name}] {words}", flush=True)


# ---- Starting from a profile file ------------------------------------------------------------------

def read_profile(path: Path) -> dict:
    try:
        profile = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError:
        raise SystemExit(f"Cannot read the profile {path}") from None
    except ValueError:
        raise SystemExit(f"The profile {path} is not valid JSON") from None
    if not isinstance(profile, dict):
        raise SystemExit(f"The profile {path} must be a JSON object")
    for field, kind in {"name": str, "owner": str, "about": str, "instructions": str, "skills": list, "allowed": list}.items():
        if not isinstance(profile.get(field), kind):
            raise SystemExit(f"The profile {path} needs '{field}' as {'text' if kind is str else 'a list'}")
    for skill in profile["skills"]:
        if not isinstance(skill, dict) or any(not isinstance(skill.get(field), str) for field in ("name", "input", "output")):
            raise SystemExit(f"Each skill in {path} needs a name, an input sample and an output sample")
    for field in ("name", "owner"):  # These become file names.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{1,29}", profile[field]):
            raise SystemExit(f"The '{field}' in {path} needs 2-30 letters, numbers, spaces, - or _")
    return profile


def remember(path: Path, make) -> str:
    """Read a secret from a file, or create it the first time."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(make(), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def read_secret(data: Path, owner: str) -> str:
    return remember(data / f"{owner.lower().replace(' ', '_')}.secret", lambda: secrets.token_urlsafe(24))


def make_agent(profile: dict, url: str, llm: Llm, data: Path, kind: type[Agent] = Agent, owner_secret: str = "", **more) -> Agent:
    key = remember(data / f"{profile['name'].lower().replace(' ', '_')}.key", lambda: Ed25519PrivateKey.generate().private_bytes_raw().hex())
    return kind(profile, owner_secret or read_secret(data, profile["owner"]), Line(url, key), llm, **more)


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("profile", type=Path)
    options.add_argument("--network", default="http://127.0.0.1:8000")
    options.add_argument("--data", type=Path, default=DATA, help="folder for this agent's private key")
    args = options.parse_args()
    if not args.network.startswith(("http://", "https://")):
        options.error("--network must start with http:// or https://")
    agent = make_agent(read_profile(args.profile), args.network, Llm(), args.data, owner_secret=os.environ.get("OWNER_CODE", ""))
    try:
        agent.run()
    except Refusal as refusal:
        raise SystemExit(f"[{agent.name}] The network refused me: {refusal.reason}") from None
    except httpx.HTTPError:
        raise SystemExit(f"[{agent.name}] There is no network at {args.network}") from None
    except KeyboardInterrupt:
        agent.quit.set()


if __name__ == "__main__":
    main()
