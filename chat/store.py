"""What the app remembers: people, their agents, chats and usage. The network has its own database and knows none of this."""
from network.db import Database

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, salt TEXT NOT NULL, password TEXT NOT NULL,
    period REAL NOT NULL DEFAULT 0, created REAL NOT NULL,
    ai INTEGER NOT NULL DEFAULT 0,
    main_agent TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, profile TEXT NOT NULL, helper INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, text TEXT NOT NULL, lead_id TEXT NOT NULL,
    status TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '', task_id TEXT, view TEXT NOT NULL DEFAULT '{}', time REAL NOT NULL);
CREATE TABLE IF NOT EXISTS uses (
    entry_id INTEGER NOT NULL, user_id INTEGER NOT NULL, what TEXT NOT NULL, words TEXT NOT NULL, credits INTEGER NOT NULL, time REAL NOT NULL,
    PRIMARY KEY (entry_id, what));
"""


def open_store(path: str) -> Database:
    return Database(path, SCHEMA)
