"""Sign up, log in, log out. Passwords and session tokens are only kept as hashes."""
import hashlib
import hmac
import re
import secrets
import time

from network.config import Refused
from network.db import Database
from network.identity import looks_like

SESSION_TIME = 7 * 86400
MAX_WRONG, WRONG_TIME = 5, 900  # wrong passwords for one name, and the seconds until they are forgotten


def _hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, db: Database):
        self.db = db
        self.wrong: dict[str, list[float]] = {}
        self.shared = ""  # the account that visitors share, see demo.py

    @staticmethod
    def check(name: str, password: str) -> None:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{2,19}", name):
            raise Refused(422, "A username needs 3 to 20 letters, numbers, - or _, and starts with a letter")
        if not 8 <= len(password) <= 200:
            raise Refused(422, "A password needs at least 8 characters")

    def sign_up(self, name: str, password: str) -> dict:
        self.check(name, password)
        salt = secrets.token_hex(16)
        hashed = _hash(password, salt)
        with self.db.transaction():
            if self.db.one("SELECT 1 FROM users WHERE name_key = ?", looks_like(name)):
                raise Refused(409, "This username is taken, or too close to another one. Choose a different one")
            self.db.add("users", name=name, name_key=looks_like(name), salt=salt, password=hashed, created=time.time())
            return self.db.one("SELECT * FROM users WHERE name_key = ?", looks_like(name))

    def add_ai(self, name: str) -> dict:
        """The account of an agent that joined the network by itself. It has no password, so nobody can log in to it."""
        with self.db.transaction():
            self.db.add("users", name=name, name_key=looks_like(name), salt="", password="", created=time.time(), ai=1)
            return self.db.one("SELECT * FROM users WHERE name_key = ?", looks_like(name))

    def named(self, name: str) -> dict | None:
        return self.db.one("SELECT * FROM users WHERE name_key = ?", looks_like(name))

    def remove(self, user: dict) -> None:
        """Only for a sign up that could not be finished."""
        with self.db.transaction():
            self.db.run("DELETE FROM users WHERE id = ?", user["id"])

    def log_in(self, name: str, password: str) -> dict:
        """A wrong name and a wrong password get the same answer after the same work, so nobody can find out who has an account."""
        key = looks_like(name)
        recent = [at for at in self.wrong.get(key, []) if at > time.time() - WRONG_TIME]
        if len(recent) >= MAX_WRONG and key != looks_like(self.shared):  # Everybody knows that password, so the limit would only lock visitors out.
            raise Refused(429, "Too many wrong passwords. Try again in 15 minutes")
        user = self.db.one("SELECT * FROM users WHERE name_key = ? AND NOT ai", key)
        found = _hash(password[:200], user["salt"] if user else "00" * 16)
        if not user or user["name"].lower() != name.lower() or not hmac.compare_digest(found, user["password"]):
            self.wrong[key] = [*recent, time.time()]
            raise Refused(401, "The username or password is wrong")
        self.wrong.pop(key, None)
        return user

    def start_session(self, user: dict) -> str:
        token = secrets.token_urlsafe(32)
        with self.db.transaction():
            self.db.run("DELETE FROM sessions WHERE expires < ?", time.time())
            self.db.add("sessions", token=_token_hash(token), user_id=user["id"], expires=time.time() + SESSION_TIME)
        return token

    def user_of(self, token: str | None) -> dict:
        user = token and self.db.one("SELECT u.* FROM users u JOIN sessions s ON s.user_id = u.id WHERE s.token = ? AND s.expires > ?", _token_hash(token), time.time())
        if not user:
            raise Refused(401, "Log in first")
        return user

    def end_session(self, token: str | None) -> None:
        with self.db.transaction():
            self.db.run("DELETE FROM sessions WHERE token = ?", _token_hash(token or ""))
