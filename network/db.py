"""A thin layer over SQLite. One connection, one lock, one request at a time."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from .config import Refused

SCHEMA = """
CREATE TABLE IF NOT EXISTS owners (name_key TEXT PRIMARY KEY, name TEXT NOT NULL, secret_hash TEXT NOT NULL,
    person INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, owner TEXT NOT NULL,
    about TEXT NOT NULL, skills TEXT NOT NULL, verified TEXT NOT NULL DEFAULT '[]', allowed TEXT NOT NULL,
    public_key TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', can_review INTEGER NOT NULL DEFAULT 1,
    helper INTEGER NOT NULL DEFAULT 0,
    joined REAL NOT NULL, last_seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS nonces (agent_id TEXT, nonce TEXT, time REAL, PRIMARY KEY (agent_id, nonce));
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, goal TEXT NOT NULL, leader_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'running',
    plan TEXT NOT NULL DEFAULT '[]', plans INTEGER NOT NULL DEFAULT 0, result TEXT NOT NULL DEFAULT '', tries INTEGER NOT NULL DEFAULT 0, verdicts TEXT NOT NULL DEFAULT '[]',
    outcome TEXT, created REAL NOT NULL, finished REAL);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, task_id TEXT, parent_id TEXT, hirer_id TEXT, worker_id TEXT NOT NULL, skill TEXT, part INTEGER,
    brief TEXT NOT NULL, work TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0,
    plan TEXT NOT NULL DEFAULT '[]', plans INTEGER NOT NULL DEFAULT 0,
    verdicts TEXT NOT NULL DEFAULT '[]', reviewed INTEGER NOT NULL DEFAULT 0, time REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, task_id TEXT, job_id TEXT, sender_id TEXT, receiver_id TEXT NOT NULL, type TEXT NOT NULL,
    body TEXT NOT NULL, summary TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, time REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reputation (
    id INTEGER PRIMARY KEY, agent_id TEXT NOT NULL, change INTEGER NOT NULL, kind TEXT NOT NULL,
    reason TEXT NOT NULL, from_owner TEXT, job_id TEXT, time REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, task_id TEXT, agent_id TEXT, kind TEXT NOT NULL,
    text TEXT NOT NULL, reason TEXT NOT NULL, time REAL NOT NULL);
"""

# What was added later. An older database gets these when it is opened. "users" belongs to the app.
ADDED = [("jobs", "plan", "TEXT NOT NULL DEFAULT '[]'"), ("jobs", "plans", "INTEGER NOT NULL DEFAULT 0"), ("owners", "person", "INTEGER NOT NULL DEFAULT 0"),
         ("agents", "helper", "INTEGER NOT NULL DEFAULT 0"), ("users", "ai", "INTEGER NOT NULL DEFAULT 0"),
         ("users", "main_agent", "TEXT NOT NULL DEFAULT ''")]


class Database:
    def __init__(self, path: str, schema: str = SCHEMA):
        self.lock = threading.RLock()
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(schema)
        for table, column, kind in ADDED:
            columns = {row["name"] for row in self.connection.execute(f"PRAGMA table_info({table})")}
            if columns and column not in columns:
                self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    @contextmanager
    def transaction(self):
        """Save everything or nothing. A refusal still saves, so its penalty and log entry are kept."""
        with self.lock:
            try:
                yield
            except Refused:
                self.connection.commit()
                raise
            except BaseException:
                self.connection.rollback()
                raise
            self.connection.commit()

    def one(self, sql: str, *values) -> dict | None:
        with self.lock:
            row = self.connection.execute(sql, values).fetchone()
        return dict(row) if row else None

    def all(self, sql: str, *values) -> list[dict]:
        with self.lock:
            return [dict(row) for row in self.connection.execute(sql, values)]

    def run(self, sql: str, *values) -> None:
        with self.lock:
            self.connection.execute(sql, values)

    def add(self, table: str, **row) -> None:
        """Insert a row. Table and column names always come from our own code, never from a request."""
        values = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in row.values()]
        marks = ",".join("?" * len(row))
        self.run(f"INSERT INTO {table} ({','.join(row)}) VALUES ({marks})", *values)

    def event(self, kind: str, text: str, reason: str = "", task_id: str | None = None, agent_id: str | None = None):
        self.add("events", task_id=task_id, agent_id=agent_id, kind=kind, text=text, reason=reason, time=time.time())

    def copy(self) -> bytes:
        """The whole database as it is between two transactions, for the storage of a server."""
        with self.lock:
            return self.connection.serialize()

    def close(self) -> None:
        with self.lock:
            self.connection.close()
