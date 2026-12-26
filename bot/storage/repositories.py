"""Repositorios: la única capa que conoce SQL fuera de database.py."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass

from .database import Database, utc_day


class GuildSettings:
    def __init__(self, db: Database):
        self.db = db

    def get(self, guild_id: int, schemas: dict, key: str, default=None):
        row = self.db.query_one(
            "SELECT value_json FROM guild_settings WHERE guild_id=? AND key=?",
            (guild_id, key))
        if row is None:
            return default
        try:
            return json.loads(row["value_json"])
        except (json.JSONDecodeError, TypeError):
            return default

    def set(self, guild_id: int, key: str, value, actor_id: int) -> None:
        self.db.execute(
            "INSERT INTO guild_settings(guild_id,key,value_json,updated_by,updated_at) "
            "VALUES(?,?,?,?,?) ON CONFLICT(guild_id,key) DO UPDATE SET "
            "value_json=excluded.value_json, updated_by=excluded.updated_by, "
            "updated_at=excluded.updated_at",
            (guild_id, key, json.dumps(value, ensure_ascii=False), actor_id, time.time()))

    def unset(self, guild_id: int, key: str) -> bool:
        return self.db.execute(
            "DELETE FROM guild_settings WHERE guild_id=? AND key=?",
            (guild_id, key)) > 0

    def all_for_guild(self, guild_id: int) -> dict:
        rows = self.db.query(
            "SELECT key, value_json FROM guild_settings WHERE guild_id=?", (guild_id,))
        out = {}
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value_json"])
            except json.JSONDecodeError:
                out[r["key"]] = r["value_json"]
        return out


@dataclass(frozen=True)
class Warning:
    id: int
    user_id: int
    moderator_id: int
    reason: str
    created_at: float


class Warnings:
    def __init__(self, db: Database):
        self.db = db

    def add(self, guild_id: int, user_id: int, moderator_id: int, reason: str) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO warnings(guild_id,user_id,moderator_id,reason,created_at) "
                "VALUES(?,?,?,?,?)",
                (guild_id, user_id, moderator_id, reason, time.time()))
            return int(cur.lastrowid)

    def list_for(self, guild_id: int, user_id: int, limit: int = 20) -> list[Warning]:
        rows = self.db.query(
            "SELECT * FROM warnings WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT ?",
            (guild_id, user_id, limit))
        return [Warning(r["id"], r["user_id"], r["moderator_id"], r["reason"], r["created_at"])
                for r in rows]

    def count(self, guild_id: int, user_id: int) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM warnings WHERE guild_id=? AND user_id=?",
            (guild_id, user_id))
        return int(row["n"]) if row else 0

    def clear(self, guild_id: int, user_id: int) -> int:
        return self.db.execute(
            "DELETE FROM warnings WHERE guild_id=? AND user_id=?", (guild_id, user_id))

    def remove(self, guild_id: int, warning_id: int) -> bool:
        return self.db.execute(
            "DELETE FROM warnings WHERE guild_id=? AND id=?", (guild_id, warning_id)) > 0


@dataclass(frozen=True)
class Reminder:
    id: int
    guild_id: int
    channel_id: int
    user_id: int
    fire_at: float
    message: str


class Reminders:
    def __init__(self, db: Database):
        self.db = db

    def add(self, guild_id: int, channel_id: int, user_id: int,
            fire_at: float, message: str) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO reminders(guild_id,channel_id,user_id,fire_at,message) "
                "VALUES(?,?,?,?,?)", (guild_id, channel_id, user_id, fire_at, message))
            return int(cur.lastrowid)

    def due(self, now: float, limit: int = 20) -> list[Reminder]:
        rows = self.db.query(
            "SELECT * FROM reminders WHERE status='pending' AND fire_at<=? "
            "ORDER BY fire_at LIMIT ?", (now, limit))
        return [Reminder(r["id"], r["guild_id"], r["channel_id"], r["user_id"],
                         r["fire_at"], r["message"]) for r in rows]

    def mark_sent(self, reminder_id: int) -> None:
        self.db.execute("UPDATE reminders SET status='sent' WHERE id=?", (reminder_id,))

    def list_for_user(self, guild_id: int, user_id: int, limit: int = 10) -> list[Reminder]:
        rows = self.db.query(
            "SELECT * FROM reminders WHERE guild_id=? AND user_id=? AND status='pending' "
            "ORDER BY fire_at LIMIT ?", (guild_id, user_id, limit))
        return [Reminder(r["id"], r["guild_id"], r["channel_id"], r["user_id"],
                         r["fire_at"], r["message"]) for r in rows]


class AiUsage:
    def __init__(self, db: Database):
        self.db = db

    def record(self, guild_id: int | None, user_id: int, input_tokens: int,
               output_tokens: int, provider: str = "") -> None:
        self.db.execute(
            "INSERT INTO ai_usage(guild_id,user_id,day,input_tokens,output_tokens,provider,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (guild_id, user_id, utc_day(), int(input_tokens), int(output_tokens),
             provider, time.time()))

    def _sum(self, where: str, param: int) -> int:
        row = self.db.query_one(
            f"SELECT COALESCE(SUM(input_tokens+output_tokens),0) AS n FROM ai_usage "
            f"WHERE day=? AND {where}", (utc_day(), param))
        return int(row["n"]) if row else 0

    def user_today(self, user_id: int) -> int:
        return self._sum("user_id=?", user_id)

    def guild_today(self, guild_id: int) -> int:
        return self._sum("guild_id=?", guild_id)


class AuditLog:
    def __init__(self, db: Database):
        self.db = db

    def add(self, guild_id: int | None, actor_id: int | None, action: str,
            target_id: int | None = None, details: str = "") -> None:
        self.db.execute(
            "INSERT INTO audit_log(guild_id,actor_id,action,target_id,details,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (guild_id, actor_id, action, target_id, str(details)[:1000], time.time()))

    def recent(self, guild_id: int, limit: int = 20) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM audit_log WHERE guild_id=? ORDER BY id DESC LIMIT ?",
            (guild_id, limit))
        return [dict(r) for r in rows]


@dataclass(frozen=True)
class ReactionRole:
    id: int
    channel_id: int
    message_id: int
    emoji_key: str
    emoji_raw: str
    role_id: int


class ReactionRoles:
    """emoji_key: forma normalizada ('custom:<id>' o el carácter unicode)."""
    def __init__(self, db: Database):
        self.db = db

    def add(self, guild_id: int, channel_id: int, message_id: int, emoji_key: str,
            emoji_raw: str, role_id: int, actor_id: int | None) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO reaction_roles(guild_id,channel_id,message_id,emoji_key,"
                "emoji_raw,role_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(guild_id,channel_id,message_id,emoji_key) DO UPDATE SET "
                "emoji_raw=excluded.emoji_raw, role_id=excluded.role_id",
                (guild_id, channel_id, message_id, emoji_key, emoji_raw,
                 role_id, actor_id, time.time()))
            return int(cur.lastrowid)

    def remove(self, guild_id: int, channel_id: int, message_id: int,
               emoji_key: str) -> bool:
        return self.db.execute(
            "DELETE FROM reaction_roles WHERE guild_id=? AND channel_id=? "
            "AND message_id=? AND emoji_key=?",
            (guild_id, channel_id, message_id, emoji_key)) > 0

    def find(self, guild_id: int, channel_id: int, message_id: int,
             emoji_key: str) -> ReactionRole | None:
        row = self.db.query_one(
            "SELECT * FROM reaction_roles WHERE guild_id=? AND channel_id=? "
            "AND message_id=? AND emoji_key=?",
            (guild_id, channel_id, message_id, emoji_key))
        return self._to(row) if row else None

    def list_for_message(self, guild_id: int, channel_id: int,
                         message_id: int) -> list[ReactionRole]:
        rows = self.db.query(
            "SELECT * FROM reaction_roles WHERE guild_id=? AND channel_id=? "
            "AND message_id=? ORDER BY emoji_key",
            (guild_id, channel_id, message_id))
        return [self._to(r) for r in rows]

    def list_for_guild(self, guild_id: int, limit: int = 50) -> list[ReactionRole]:
        rows = self.db.query(
            "SELECT * FROM reaction_roles WHERE guild_id=? ORDER BY id DESC LIMIT ?",
            (guild_id, limit))
        return [self._to(r) for r in rows]

    @staticmethod
    def _to(row) -> ReactionRole:
        return ReactionRole(row["id"], row["channel_id"], row["message_id"],
                            row["emoji_key"], row["emoji_raw"], row["role_id"])


@dataclass(frozen=True)
class Ticket:
    id: int
    guild_id: int
    channel_id: int
    owner_id: int
    topic: str
    status: str
    created_at: float


class Tickets:
    def __init__(self, db: Database):
        self.db = db

    def add(self, guild_id: int, channel_id: int, owner_id: int, topic: str) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO tickets(guild_id,channel_id,owner_id,topic,created_at) "
                "VALUES(?,?,?,?,?)",
                (guild_id, channel_id, owner_id, topic[:200], time.time()))
            return int(cur.lastrowid)

    def open_for_owner(self, guild_id: int, owner_id: int) -> Ticket | None:
        row = self.db.query_one(
            "SELECT * FROM tickets WHERE guild_id=? AND owner_id=? AND status='open' "
            "ORDER BY id DESC LIMIT 1", (guild_id, owner_id))
        return self._to(row) if row else None

    def by_channel(self, guild_id: int, channel_id: int) -> Ticket | None:
        row = self.db.query_one(
            "SELECT * FROM tickets WHERE guild_id=? AND channel_id=? "
            "ORDER BY id DESC LIMIT 1", (guild_id, channel_id))
        return self._to(row) if row else None

    def list_open(self, guild_id: int, limit: int = 25) -> list[Ticket]:
        rows = self.db.query(
            "SELECT * FROM tickets WHERE guild_id=? AND status='open' "
            "ORDER BY id DESC LIMIT ?", (guild_id, limit))
        return [self._to(r) for r in rows]

    def close(self, ticket_id: int, closed_by: int) -> bool:
        return self.db.execute(
            "UPDATE tickets SET status='closed', closed_at=?, closed_by=? "
            "WHERE id=? AND status='open'",
            (time.time(), closed_by, ticket_id)) > 0

    @staticmethod
    def _to(row) -> Ticket:
        return Ticket(row["id"], row["guild_id"], row["channel_id"], row["owner_id"],
                      row["topic"], row["status"], row["created_at"])


@dataclass(frozen=True)
class Poll:
    id: int
    guild_id: int
    channel_id: int
    question: str
    options: tuple[str, ...]
    author_id: int
    status: str


class Polls:
    def __init__(self, db: Database):
        self.db = db

    def create(self, guild_id: int, channel_id: int, question: str,
               options: list[str], author_id: int) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO polls(guild_id,channel_id,question,options_json,"
                "author_id,created_at) VALUES(?,?,?,?,?,?)",
                (guild_id, channel_id, question, json.dumps(options, ensure_ascii=False),
                 author_id, time.time()))
            return int(cur.lastrowid)

    def active_for_channel(self, guild_id: int, channel_id: int) -> Poll | None:
        row = self.db.query_one(
            "SELECT * FROM polls WHERE guild_id=? AND channel_id=? AND status='open' "
            "ORDER BY id DESC LIMIT 1", (guild_id, channel_id))
        return self._to(row) if row else None

    def record_vote(self, poll_id: int, user_id: int, choice: int) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO poll_votes(poll_id,user_id,choice,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(poll_id,user_id) DO UPDATE SET choice=excluded.choice, "
                "updated_at=excluded.updated_at",
                (poll_id, user_id, choice, time.time()))

    def results(self, poll: Poll) -> list[int]:
        counts = [0] * len(poll.options)
        rows = self.db.query(
            "SELECT choice, COUNT(*) AS n FROM poll_votes WHERE poll_id=? GROUP BY choice",
            (poll.id,))
        for r in rows:
            idx = int(r["choice"]) - 1
            if 0 <= idx < len(counts):
                counts[idx] = int(r["n"])
        return counts

    def close(self, poll_id: int) -> bool:
        return self.db.execute(
            "UPDATE polls SET status='closed' WHERE id=? AND status='open'",
            (poll_id,)) > 0

    @staticmethod
    def _to(row) -> Poll:
        try:
            options = tuple(json.loads(row["options_json"] or "[]"))
        except json.JSONDecodeError:
            options = ()
        return Poll(row["id"], row["guild_id"], row["channel_id"], row["question"],
                    options, row["author_id"], row["status"])
