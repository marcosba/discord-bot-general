"""BotContext: cableado de una instancia (config, BD, IA, router, hooks).

El adaptador de Discord crea esto una vez y le inyecta `actions`.
Los tests crean uno con BD en memoria y acciones fake.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .config import AppConfig
from .core.cooldowns import Cooldowns
from .core.router import Router
from .core.settings_schema import GUILD_SETTING_SCHEMA
from .core.templates import t as template
from .storage.database import Database
from .storage.repositories import (AiUsage, AuditLog, GuildSettings, Polls,
                                   ReactionRoles, Reminders, Tickets, Warnings)

log = logging.getLogger("bot.context")


@dataclass
class BotContext:
    config: AppConfig
    db: Database
    settings: GuildSettings
    warnings: Warnings
    reminders: Reminders
    usage: AiUsage
    audit_repo: AuditLog
    # Etapa 2 (defaults seguros para contextos armados a mano en tests)
    reaction_roles: ReactionRoles | None = None
    tickets: Tickets | None = None
    polls: Polls | None = None
    router: Router = field(default_factory=Router)
    cooldowns: Cooldowns = field(default_factory=Cooldowns)
    hooks: dict[str, list[Callable]] = field(default_factory=dict)
    ai: object | None = None          # AIService (tipado laxo anti-ciclo)
    actions: object | None = None     # BotActions del adaptador
    modules: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time.monotonic)
    # Posición del rol del bot por guild (la fija el adaptador)
    _bot_positions: dict[int, int] = field(default_factory=dict)
    guild_names: dict[int, str] = field(default_factory=dict)

    # -- helpers ------------------------------------------------------------
    def t(self, key: str, **kw) -> str:
        return template(key, self.config.language, **kw)

    def setting(self, guild_id: int | None, key: str, default=None):
        spec = GUILD_SETTING_SCHEMA.get(key)
        fallback = spec.default if spec else default
        if guild_id is None:
            return fallback
        value = self.settings.get(guild_id, GUILD_SETTING_SCHEMA, key, fallback)
        # prefix vacío en BD = usar el global
        if key == "prefix" and not value:
            return self.config.discord.prefix
        return value

    def prefix_for(self, guild_id: int | None) -> str:
        return str(self.setting(guild_id, "prefix") or self.config.discord.prefix)

    def audit(self, guild_id: int | None, actor_id: int | None, action: str,
              target_id: int | None = None, details: str = "") -> None:
        try:
            self.audit_repo.add(guild_id, actor_id, action, target_id, details)
        except Exception:  # auditar nunca debe romper el flujo
            log.exception("Fallo al auditar %s", action)

    def register_hook(self, event: str, fn: Callable) -> None:
        self.hooks.setdefault(event, []).append(fn)

    def set_bot_position(self, guild_id: int, position: int) -> None:
        self._bot_positions[guild_id] = position

    def bot_position(self, guild_id: int | None) -> int:
        if guild_id is None:
            return 0
        return self._bot_positions.get(int(guild_id), 0)

    def uptime_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.started_at)


def build_repositories(db: Database):
    return (GuildSettings(db), Warnings(db), Reminders(db), AiUsage(db),
            AuditLog(db), ReactionRoles(db), Tickets(db), Polls(db))
