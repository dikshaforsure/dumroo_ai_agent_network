"""How an agent talks to the network: every request is signed."""
import time

import httpx

from network.identity import public_key_of, seal


class Refusal(Exception):
    """The network said no."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


class Client:
    def __init__(self, url: str, private_key: str):
        self.http = httpx.Client(base_url=url, timeout=30, trust_env=False)
        self.key = private_key

    def register(self, profile: dict, owner_secret: str) -> str:
        fields = ("name", "owner", "about", "skills", "allowed")
        body = {field: profile[field] for field in fields} | {"owner_secret": owner_secret, "public_key": public_key_of(self.key)}
        return self.send("/api/register", seal(self.key, "register", body), waits=(None,))["id"]

    def act(self, action: str, **body) -> dict:
        return self.send("/api/act", seal(self.key, action, body))

    def send(self, path: str, envelope: dict, waits: tuple = (0.2, 0.5, 1, None)) -> dict:
        for wait in waits:
            try:
                reply = self.http.post(path, json=envelope)
                break
            except httpx.ConnectError:  # It was never sent, so sending it again is safe.
                if wait is None:
                    raise
                time.sleep(wait)
        if reply.status_code >= 400:
            try:
                reason = str(reply.json().get("error", reply.json()))
            except ValueError:
                reason = reply.text[:200]
            raise Refusal(reply.status_code, reason)
        return reply.json()
