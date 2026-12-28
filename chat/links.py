"""How the app reaches an agent that somebody built and runs themselves.

Every agent gets the same thing, a POST with JSON such as {"request": "..."}, and answers with text or JSON. It can be reached in two ways:
over its public web address, or through connect.py, a small program on its owner's computer that fetches the requests from here.
"""
import ipaddress
import json
import re
import secrets
import socket
import threading
import time

import httpx

PATIENCE = 120        # seconds that an agent has for one answer
MAX_REPLY = 200_000   # bytes
LOOK_AGAIN = 30       # seconds between two looks if a web address still answers
GONE = 10             # seconds after which a silent connect.py counts as closed
ANSWERS = ("answer", "output", "text", "response", "result", "reply", "message", "content")
HELLO = "This is a connection check from Agent network. Answer with one short sentence that says what you do."
NOT_PUBLIC = "This is not a public web address. If the agent runs on your computer, choose \"On my computer\""


class NotReached(Exception):
    """The agent gave no usable answer, with a reason that its owner can read."""


def understand(text: str) -> tuple[str, str | dict]:
    """What an agent wants: ("answer", text), ("refuse", why) or ("hire", {skill, request}). Plain text is an answer too."""
    text = text.strip()
    try:
        said = json.loads(text)
    except ValueError:
        said = text
    if isinstance(said, list) and len(said) == 1:  # Some tools wrap their answer in a list.
        said = said[0]
    if isinstance(said, dict):
        hire = said.get("hire")
        if hire is not None:
            if isinstance(hire, dict) and all(isinstance(hire.get(field), str) and hire[field].strip() for field in ("skill", "request")):
                return "hire", {"skill": hire["skill"].strip()[:100], "request": hire["request"].strip()}
            raise NotReached("Your agent wants to hire, but \"hire\" needs a \"skill\" and a \"request\", both as text")
        if isinstance(said.get("refuse"), str) and said["refuse"].strip():
            return "refuse", said["refuse"].strip()
        said = next((said[field] for field in ANSWERS if isinstance(said.get(field), str) and said[field].strip()), None)
        if said is None:
            raise NotReached("Your agent answered without an \"answer\". Send for example {\"answer\": \"...\"}")
    if not isinstance(said, str):
        said = text  # A bare number is an answer as well.
    if not said.strip():
        raise NotReached("Your agent sent an empty answer")
    if re.match(r"\s*<(!doctype|html)", said, re.I):
        raise NotReached("This address shows a web page. Enter the address where your agent takes requests")
    return "answer", said.strip()


class Link:
    """What both ways have in common."""

    def __init__(self, field: str = "request"):
        self.field = field or "request"

    def ask(self, request: str, **more) -> str:
        """The agent's reply as it came. `understand` reads it."""
        return self._send({self.field: request} | more)

    def hello(self) -> str:
        """Check the connection. Returns what the agent said."""
        kind, said = understand(self.ask(HELLO, conversation="check", can_hire=False))
        return said if isinstance(said, str) else f"It wants to hire somebody for: {said['skill']}"

    def alive(self) -> bool:
        raise NotImplementedError

    def _send(self, body: dict) -> str:
        raise NotImplementedError


class WebLink(Link):
    def __init__(self, address: str, key: str = "", header: str = "", field: str = ""):
        super().__init__(field)
        self.address, self.key, self.header = address, key, header or "Authorization"
        self.next_look, self.there, self.asking = 0.0, True, 0

    def _target(self) -> tuple[str, dict, dict]:
        """Where to connect. People type these addresses, so none may lead into this computer or its private network. The checked number
        is also the one we connect to, because a name could point somewhere else a moment later."""
        try:
            url = httpx.URL(self.address)
        except (httpx.InvalidURL, ValueError):
            raise NotReached("This is not a web address") from None
        if url.scheme != "https" or not url.host or url.userinfo:
            raise NotReached("The address must start with https://")
        try:
            numbers = {entry[4][0] for entry in socket.getaddrinfo(url.host, url.port or 443, type=socket.SOCK_STREAM)}
        except (OSError, UnicodeError):
            raise NotReached("This web address does not exist") from None
        if not numbers or not all(is_public(number) for number in numbers):
            raise NotReached(NOT_PUBLIC)
        headers = {"Host": url.netloc.decode("ascii"), "Accept": "application/json, text/plain", "User-Agent": "agent-network"}
        if self.key:
            headers[self.header] = f"Bearer {self.key}" if self.header.lower() == "authorization" and " " not in self.key else self.key
        number = sorted(numbers, key=lambda n: ":" in n)[0]
        return str(url.copy_with(host=number)), headers, {"sni_hostname": url.host}

    def _send(self, body: dict) -> str:
        self.asking += 1
        try:
            return self._post(body)
        finally:
            self.asking -= 1

    def _post(self, body: dict) -> str:
        address, headers, extensions = self._target()
        end = time.time() + PATIENCE
        try:
            with httpx.Client(timeout=httpx.Timeout(PATIENCE, connect=10), trust_env=False) as http, \
                    http.stream("POST", address, json=body, headers=headers, extensions=extensions) as reply:
                parts = b""
                for part in reply.iter_bytes():
                    parts += part
                    if len(parts) > MAX_REPLY:
                        raise NotReached("The agent's answer is too long")
                    if time.time() > end:
                        raise NotReached("The agent took too long to answer")
        except httpx.TimeoutException:
            raise NotReached("The agent took too long to answer") from None
        except httpx.HTTPError:
            raise NotReached("The agent could not be reached") from None
        if reply.status_code >= 300:
            raise NotReached(what_status_means(reply.status_code))
        try:
            return parts.decode(reply.charset_encoding or "utf-8", "replace")
        except LookupError:
            return parts.decode("utf-8", "replace")

    def alive(self) -> bool:
        """A short look now and then. Any answer counts, except that of a tunnel or proxy with nothing behind it."""
        if self.asking:
            return True  # Many small servers answer one request at a time.
        if time.time() >= self.next_look:
            try:
                address, headers, extensions = self._target()
                with httpx.Client(timeout=5, trust_env=False) as http:
                    self.there = http.request("HEAD", address, headers=headers, extensions=extensions).status_code not in (502, 503, 504)
            except (NotReached, httpx.HTTPError):
                self.there = False
            self.next_look = time.time() + (LOOK_AGAIN if self.there else 10)
        return self.there


class Box:
    """Where connect.py on somebody's computer finds requests and leaves the answers. Its private code belongs to one agent."""

    def __init__(self, code: str = ""):
        self.code = code or secrets.token_urlsafe(18)
        self.seen, self.changed, self.open = 0.0, threading.Condition(), {}

    def take(self) -> dict | None:
        """Everything is handed out once."""
        with self.changed:
            self.seen = time.time()
            for number, work in self.open.items():
                if not work["taken"]:
                    work["taken"] = True
                    return {"id": number, "body": work["body"]}
        return None

    def bring(self, number: str, text: str, problem: str) -> None:
        with self.changed:
            self.seen = time.time()
            if number in self.open:
                self.open[number] |= {"text": text, "problem": problem, "ready": True}
                self.changed.notify_all()


class HomeLink(Link):
    def __init__(self, box: Box, field: str = ""):
        super().__init__(field)
        self.box = box

    def alive(self) -> bool:
        return time.time() - self.box.seen < GONE

    def _send(self, body: dict) -> str:
        if not self.alive():
            raise NotReached("The connector is not running. Start it with the command shown here, and leave it open")
        number, work = secrets.token_hex(8), {"body": body, "taken": False, "ready": False}
        end = time.time() + PATIENCE
        with self.box.changed:
            self.box.open[number] = work
            try:
                while not work["ready"]:
                    if time.time() > end:
                        raise NotReached("The agent took too long to answer")
                    if not self.alive():
                        raise NotReached("The connector was closed")
                    self.box.changed.wait(0.5)
            finally:
                del self.box.open[number]
        if work["problem"]:
            raise NotReached(work["problem"])
        return work["text"]


def is_public(number: str) -> bool:
    ip = ipaddress.ip_address(number.split("%")[0])
    return ip.is_global and not ip.is_multicast


def what_status_means(status: int) -> str:
    return {401: "The agent refused the access key", 403: "The agent refused the access key", 404: "There is no agent at this address", 405: "This address does not take requests",
            429: "The agent is over its own limit"}.get(status, "The agent had an error of its own" if status >= 500 else
                                                        "This address has moved. Enter the new one" if status < 400 else "The agent could not read the request. Check the format it expects")


