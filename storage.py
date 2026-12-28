"""Keeps the app's data in PostgreSQL, for servers that delete their files when they sleep or restart.

The app works with its fast local files, as on any computer. This saves them to PostgreSQL every few seconds if something has changed,
and brings them back at the next start: accounts, chats, points, attack reports and the agents' keys.
It is only used if STORAGE_URL holds the address of a PostgreSQL database.
"""
import hashlib
import sqlite3
import threading
import time
from pathlib import Path

import psycopg

SAVE_EVERY = 15  # seconds. A crash loses at most this much
PATIENCE = 45    # seconds to wait for the database at the start
KEYS = (".key", ".secret")
SCHEMA = """
CREATE SCHEMA IF NOT EXISTS agent_network;
CREATE TABLE IF NOT EXISTS agent_network.files (path TEXT PRIMARY KEY, content BYTEA NOT NULL, saved TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS agent_network.starts (id BIGSERIAL PRIMARY KEY, time TIMESTAMPTZ NOT NULL DEFAULT now());
"""
# Changes every few seconds without anything having happened. Alone it is no reason to save.
NOISE = {"network.db": ("UPDATE agents SET last_seen = 0", "DELETE FROM nonces")}


class Storage:
    def __init__(self, url: str, folder: Path):
        self.url, self.folder = url, folder
        self.start_number = 0  # 0 means that nothing may be saved
        self.databases, self.marks = {}, {}
        self.lock, self.closing, self.thread = threading.Lock(), threading.Event(), None

    def restore(self) -> None:
        """Bring everything back. If the database can't be read, this start saves nothing, so it can't replace good data with an empty app."""
        end = time.time() + PATIENCE
        while True:
            try:
                with self._open() as database:
                    database.execute(SCHEMA)
                    files = database.execute("SELECT path, content FROM agent_network.files").fetchall()
                    number = database.execute("INSERT INTO agent_network.starts DEFAULT VALUES RETURNING id").fetchone()[0]
                break
            except psycopg.Error as problem:
                if time.time() > end:
                    print(f"THE STORAGE IS NOT AVAILABLE, so nothing is kept from this start: {type(problem).__name__}", flush=True)
                    return
                time.sleep(3)
        for path, content in files:
            place = (self.folder / path).resolve()
            if not place.is_relative_to(self.folder.resolve()):
                raise ValueError("A stored file has a wrong path")
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(content)
        self.start_number = number
        print(f"Storage: {len(files)} files restored." if files else "Storage: connected, and still empty.", flush=True)

    def forget(self) -> None:
        with self._open() as database:
            database.execute(SCHEMA)
            database.execute("DELETE FROM agent_network.files")

    def keep(self, **databases) -> None:
        """Save again and again in the background. The databases are named after their files."""
        self.databases = {f"{name}.db": database for name, database in databases.items()}
        if self.start_number:
            self.thread = threading.Thread(target=self._keep, daemon=True)
            self.thread.start()

    def _keep(self) -> None:
        while not self.closing.wait(SAVE_EVERY):
            self.save()

    def close(self) -> None:
        """The last save. Call it before the databases are closed."""
        self.closing.set()
        if self.thread:
            self.save()

    def save(self) -> bool:
        """Everything that has changed, all or nothing. Returns whether it is stored now."""
        with self.lock:
            if not self.start_number:
                return False
            try:
                files = self._files()
                marks = {path: _mark(path, content) for path, content in files.items()}
                changed = [path for path in files if marks[path] != self.marks.get(path)]
                if not changed and marks.keys() == self.marks.keys():
                    return True
                with self._open() as database:
                    # The lock makes a server that is just being replaced wait. It must not save over its successor.
                    database.execute("LOCK TABLE agent_network.files IN EXCLUSIVE MODE")
                    if database.execute("SELECT MAX(id) FROM agent_network.starts").fetchone()[0] != self.start_number:
                        self.start_number = 0
                        print("Storage: a newer start has taken over, so this one saves nothing more.", flush=True)
                        return False
                    for path in changed:
                        database.execute("INSERT INTO agent_network.files (path, content) VALUES (%s, %s) "
                                         "ON CONFLICT (path) DO UPDATE SET content = excluded.content, saved = now()", (path, files[path]))
                    database.execute("DELETE FROM agent_network.files WHERE NOT path = ANY(%s)", (list(files),))
            except (psycopg.Error, sqlite3.Error, OSError) as problem:
                print(f"Storage: could not save, and will try again: {type(problem).__name__}", flush=True)
                return False
            self.marks = marks
            return True

    def _files(self) -> dict[str, bytes]:
        keys = {file.relative_to(self.folder).as_posix(): file.read_bytes() for file in self.folder.rglob("*") if file.suffix in KEYS}
        return keys | {name: database.copy() for name, database in self.databases.items()}

    def _open(self):
        return psycopg.connect(self.url, connect_timeout=10)


def _mark(path: str, content: bytes) -> str:
    """Two contents have the same mark if nothing important differs."""
    if path in NOISE:
        copy = sqlite3.connect(":memory:")
        try:
            copy.deserialize(content)
            for sql in NOISE[path]:
                copy.execute(sql)
            copy.commit()
            copy.execute("VACUUM")
            content = copy.serialize()[100:]  # The first 100 bytes count the changes.
        finally:
            copy.close()
    return hashlib.sha256(content).hexdigest()
