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
