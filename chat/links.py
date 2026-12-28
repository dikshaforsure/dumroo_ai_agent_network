"""How the app reaches an agent that somebody built and runs themselves.

It can be reached in two ways: over its public web address, or through connect.py, a small program on its owner's computer that fetches the
requests from here. Which format it uses does not matter. The link finds out what the agent takes (formats.py) and remembers it.
"""
import ipaddress
import secrets
import socket
import threading
import time

import httpx

from . import formats

PATIENCE = 120        # seconds that an agent has for one answer
MAX_REPLY = 200_000   # bytes
LOOK_AGAIN = 30       # seconds between two looks if a web address still answers
IDEAS = 3             # formats that an AI may suggest if no known one works
GONE = 10             # seconds after which a silent connect.py counts as closed
HELLO = "This is a connection check from Agent network. Answer with one short sentence that says what you do."
CERTIFICATES = httpx.create_ssl_context()  # Making it takes a moment, so all connections share it.
TRY_ANOTHER = (400, 415, 422)  # The agent did not understand the request.
KEY_HEADERS = ("Authorization", "X-API-Key")  # where agents usually look for their access key
NOT_PUBLIC = "This is not a public web address. If the agent runs on your computer, choose \"On my computer\""


class NotReached(Exception):
    """The agent gave no usable answer, with a reason that its owner can read."""


class Link:
    """What both ways have in common."""

    def __init__(self, shape: dict | None = None, llm=None):
        self.shape, self.llm = shape, llm  # The shape is None until the first request has shown what the agent takes.

    def ask(self, request: str, conversation: str, can_hire: bool) -> tuple[str, str | dict]:
        """What the agent wants to do, see `formats.read`. If it does not understand the request, it gets it in another format."""
        shapes = [self.shape] if self.shape else formats.first_shapes(self.address)
        known, tried, errors, first, ideas, end = bool(self.shape), [], [], None, 0, time.time() + PATIENCE
        while shapes and time.time() < end:
            shape = shapes.pop(0)
            if shape in tried:
                continue
            tried.append(shape)
            status, text = self._send(shape["type"], formats.fill(shape["body"], request, conversation, can_hire), end)
            unclear = status in TRY_ANOTHER or status == 500 and not known  # Many small servers stop with an error 500 if a field is missing.
            if status >= 300 and not unclear:
                raise NotReached(what_status_means(status))
            if not unclear:
                try:
                    kind, said = formats.read(text, request, self.llm)
                    if kind != "no_text":
                        self.shape = shape
                        return kind, said
                    problem = f"The agent says that it got no text: {said[:200]}"
                except formats.Unreadable as unreadable:
                    if known:
                        raise NotReached(str(unreadable)) from None
                    problem = str(unreadable)
            else:
                problem = what_status_means(status)
            first = first or problem
            errors.append(text)
            if known:  # It has changed since then.
                shapes, known = formats.first_shapes(self.address), False
            if named := formats.shape_from_error(text):
                shapes.insert(0, named)
            if not shapes and ideas < IDEAS and self.llm and (idea := formats.shape_from_ai(self.llm, errors[:1] + errors[-3:])):
                ideas += 1
                shapes.append(idea)
        raise NotReached(first or "The agent took too long to answer")

    def hello(self) -> str:
        """Check the connection, and find out which format the agent takes. Returns what it said."""
        kind, said = self.ask(HELLO, "check", False)
        return said if isinstance(said, str) else f"It wants to hire somebody for: {said['skill']}"

    def alive(self) -> bool:
        raise NotImplementedError

    def _send(self, kind: str, body, end: float) -> tuple[int, str]:
        """The status and the text that came back. The kind is json, form or text."""
        raise NotImplementedError


class WebLink(Link):
    def __init__(self, address: str, key: str = "", header: str = "", shape: dict | None = None, llm=None):
        super().__init__(shape, llm)
        self.address, self.key, self.header = address, key, header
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
        headers = {"Host": url.netloc.decode("ascii"), "Accept": "application/json, text/plain, */*;q=0.1", "User-Agent": "agent-network"}
        if self.key:
            for name in [self.header] if self.header else KEY_HEADERS:
                headers[name] = f"Bearer {self.key}" if name.lower() == "authorization" and " " not in self.key else self.key
        number = sorted(numbers, key=lambda n: ":" in n)[0]
        return str(url.copy_with(host=number)), headers, {"sni_hostname": url.host}

    def _send(self, kind: str, body, end: float) -> tuple[int, str]:
        self.asking += 1
        try:
            return self._post({"json": {"json": body}, "form": {"data": body}, "text": {"content": str(body).encode(), "headers": {"Content-Type": "text/plain; charset=utf-8"}}}[kind], end)
        finally:
            self.asking -= 1

    def _post(self, body: dict, end: float) -> tuple[int, str]:
        address, headers, extensions = self._target()
        try:
            with httpx.Client(timeout=httpx.Timeout(max(1, end - time.time()), connect=10), verify=CERTIFICATES, trust_env=False) as http, \
                    http.stream("POST", address, **body | {"headers": headers | body.get("headers", {})}, extensions=extensions) as reply:
                parts = b""
                for part in reply.iter_bytes():
                    parts += part
                    if len(parts) > MAX_REPLY:
                        raise NotReached("The agent's answer is too long")
                    if time.time() > end:
                        raise NotReached("The agent took too long to answer")
        except httpx.TimeoutException:
            raise NotReached("The agent took too long to answer") from None
        except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError):
            return 500, ""  # It hung up without a word. Small programs do that when a request surprises them.
        except httpx.HTTPError:
            raise NotReached("The agent could not be reached") from None
        try:
            return reply.status_code, parts.decode(reply.charset_encoding or "utf-8", "replace")
        except LookupError:
            return reply.status_code, parts.decode("utf-8", "replace")

    def alive(self) -> bool:
        """A short look now and then. Any answer counts, except that of a tunnel or proxy with nothing behind it."""
        if self.asking:
            return True  # Many small servers answer one request at a time.
        if time.time() >= self.next_look:
            try:
                address, headers, extensions = self._target()
                with httpx.Client(timeout=5, verify=CERTIFICATES, trust_env=False) as http:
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
                    return {"id": number, "type": work["type"], "body": work["body"]}
        return None

    def bring(self, number: str, text: str, problem: str, status: int = 200) -> None:
        with self.changed:
            self.seen = time.time()
            if number in self.open:
                self.open[number] |= {"text": text, "problem": problem, "status": status, "ready": True}
                self.changed.notify_all()


class HomeLink(Link):
    address = ""  # Only its owner's computer knows it.

    def __init__(self, box: Box, shape: dict | None = None, llm=None):
        super().__init__(shape, llm)
        self.box = box

    def alive(self) -> bool:
        return time.time() - self.box.seen < GONE

    def _send(self, kind: str, body, end: float) -> tuple[int, str]:
        if not self.alive():
            raise NotReached("The connector is not running. Start it with the command shown here, and leave it open")
        number, work = secrets.token_hex(8), {"type": kind, "body": body, "taken": False, "ready": False}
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
        return work["status"], work["text"]


def is_public(number: str) -> bool:
    ip = ipaddress.ip_address(number.split("%")[0])
    return ip.is_global and not ip.is_multicast


def what_status_means(status: int) -> str:
    return {401: "The agent refused the access key", 403: "The agent refused the access key", 404: "There is no agent at this address", 405: "This address does not take requests",
            429: "The agent is over its own limit"}.get(status, "The agent had an error of its own" if status >= 500 else
                                                        "This address has moved. Enter the new one" if status < 400 else "The agent refused the request in every format we know")


