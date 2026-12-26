"""SQLite stdlib: WAL, FK, migraciones por user_version.

Una conexión con lock: el bot es de un proceso y las consultas son
locales y rápidas. Todo SQL parametrizado (nunca f-strings con datos).
"""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_by INTEGER,
    updated_at REAL NOT NULL,
    PRIMARY KEY (guild_id, key)
);
CREATE TABLE IF NOT EXISTS warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_warnings_user
    ON warnings(guild_id, user_id);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    fire_at REAL NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'  -- pending|sent|cancelled
);
CREATE INDEX IF NOT EXISTS idx_reminders_due
    ON reminders(status, fire_at);
CREATE TABLE IF NOT EXISTS ai_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER,
    user_id INTEGER NOT NULL,
    day TEXT NOT NULL,             -- YYYY-MM-DD (UTC)
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_day ON ai_usage(day, user_id, guild_id);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER,
    actor_id INTEGER,
    action TEXT NOT NULL,
    target_id INTEGER,
    details TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reaction_roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    emoji_key TEXT NOT NULL,
    emoji_raw TEXT NOT NULL DEFAULT '',
    role_id INTEGER NOT NULL,
    created_by INTEGER,
    created_at REAL NOT NULL,
    UNIQUE(guild_id, channel_id, message_id, emoji_key)
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',   -- open|closed
    created_at REAL NOT NULL,
    closed_at REAL,
    closed_by INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tickets_open
    ON tickets(guild_id, owner_id, status);
CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL DEFAULT 0,
    channel_id INTEGER NOT NULL,
    question TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    author_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',   -- open|closed
    created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_polls_one_open
    ON polls(guild_id, channel_id) WHERE status='open';
CREATE TABLE IF NOT EXISTS poll_votes (
    poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    choice INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (poll_id, user_id)
);
"""

# Paso v1 -> v2 (solo las tablas nuevas; IF NOT EXISTS hace idempotente)
_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS reaction_roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    emoji_key TEXT NOT NULL,
    emoji_raw TEXT NOT NULL DEFAULT '',
    role_id INTEGER NOT NULL,
    created_by INTEGER,
    created_at REAL NOT NULL,
    UNIQUE(guild_id, channel_id, message_id, emoji_key)
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    created_at REAL NOT NULL,
    closed_at REAL,
    closed_by INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tickets_open
    ON tickets(guild_id, owner_id, status);
CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL DEFAULT 0,
    channel_id INTEGER NOT NULL,
    question TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    author_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_polls_one_open
    ON polls(guild_id, channel_id) WHERE status='open';
CREATE TABLE IF NOT EXISTS poll_votes (
    poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    choice INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (poll_id, user_id)
);
"""


def utc_day(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts if ts is not None else time.time()))


class Database:
    def __init__(self, path: str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            version = self._conn.execute("PRAGMA user_version").fetchone()[0]
            if version < 1:
                self._conn.executescript(_SCHEMA)
                self._conn.execute("PRAGMA user_version = 1")
                version = 1
            if version < 2:
                self._conn.executescript(_SCHEMA_V2)
                self._conn.execute("PRAGMA user_version = 2")
                version = 2
            self._conn.commit()
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.commit()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self.transaction() as conn:
            return conn.execute(sql, params).rowcount

    def health(self) -> dict:
        try:
            row = self.query_one("SELECT COUNT(*) AS n FROM guild_settings")
            return {"ok": True, "settings_rows": row["n"] if row else 0,
                    "path": str(self.path), "schema": SCHEMA_VERSION}
        except Exception as exc:  # doctor debe reportar, no explotar
            return {"ok": False, "error": str(exc), "path": str(self.path)}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
