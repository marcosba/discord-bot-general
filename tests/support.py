"""Utilidades de test: *fakes* en memoria y fábrica de BotContext.

El núcleo se prueba sin discord.py, sin token y sin red: por eso
`-m unittest` pasa en cualquier máquina con Python ≥3.11.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.ai.chain import ChainConfig, ProviderChain
from bot.ai.providers import build_provider
from bot.ai.service import AIService
from bot.app import build_context
from bot.config import (AIConfig, AppConfig, DiscordConfig, ProviderConfig)
from bot.core.models import MemberSnapshot


class FakeActions:
    """BotActions falso: registra todo, no toca red."""
    bot_user_id = 999

    def __init__(self, bot_position: int = 20):
        self.bot_position = bot_position
        self.sent: list[tuple[int, str]] = []
        self.deleted: list[tuple[int, int]] = []
        self.kicked: list[tuple[int, int, str]] = []
        self.banned: list[tuple[int, int, str]] = []
        self.unbanned: list[tuple[int, int]] = []
        self.timeouts: list[tuple[int, int, int, str]] = []
        self.purged: list[tuple[int, int]] = []
        self.roles_added: list[tuple[int, int, int]] = []
        self.roles_removed: list[tuple[int, int, int]] = []
        self.members: dict[tuple[int, int], MemberSnapshot] = {}
        self.roles: dict[tuple[int, int], str] = {}
        self.reactions_added: list[tuple[int, int, str]] = []
        self.channels_created: list[tuple] = []
        self.channels_closed: list[tuple[int, int]] = []
        self._next_channel_id = 5000

    def bot_role_position(self, guild_id):
        return self.bot_position

    async def send_message(self, channel_id, text):
        self.sent.append((int(channel_id), text))

    async def delete_message(self, channel_id, message_id):
        self.deleted.append((int(channel_id), int(message_id)))
        return True

    async def get_member(self, guild_id, user_id):
        return self.members.get((int(guild_id), int(user_id)))

    async def kick(self, guild_id, user_id, reason):
        self.kicked.append((guild_id, user_id, reason))

    async def ban(self, guild_id, user_id, reason, delete_days=0):
        self.banned.append((guild_id, user_id, reason))

    async def unban(self, guild_id, user_id, reason):
        self.unbanned.append((guild_id, user_id))

    async def timeout(self, guild_id, user_id, seconds, reason):
        self.timeouts.append((guild_id, user_id, seconds, reason))

    async def purge(self, channel_id, limit):
        self.purged.append((channel_id, limit))
        return limit

    async def add_role(self, guild_id, user_id, role_id):
        self.roles_added.append((guild_id, user_id, role_id))

    async def remove_role(self, guild_id, user_id, role_id):
        self.roles_removed.append((guild_id, user_id, role_id))

    async def role_name(self, guild_id, role_id):
        return self.roles.get((int(guild_id), int(role_id)))

    async def list_roles(self, guild_id):
        return [(rid, name, 1) for (g, rid), name in self.roles.items() if g == guild_id]

    async def add_reaction(self, channel_id, message_id, emoji):
        self.reactions_added.append((int(channel_id), int(message_id), emoji))
        return True

    async def create_channel(self, guild_id, name, category_id, owner_id, topic):
        self._next_channel_id += 1
        cid = self._next_channel_id
        self.channels_created.append((guild_id, name, category_id, owner_id, topic, cid))
        return cid

    async def close_channel(self, channel_id, owner_id):
        self.channels_closed.append((int(channel_id), int(owner_id)))
        return True

    def texts(self) -> str:
        return "\n".join(t for _, t in self.sent)


def member(user_id: int = 42, name: str = "Tester", *, perms=(),
           position: int = 1, is_bot: bool = False) -> MemberSnapshot:
    return MemberSnapshot(user_id=user_id, name=name,
                          permissions=frozenset(perms),
                          highest_role_position=position, is_bot=is_bot)


def admin(user_id: int = 7, *, position: int = 10) -> MemberSnapshot:
    return member(user_id, "Admin", perms=("administrator",), position=position)


def make_app(*, ai_enabled: bool = False, providers: tuple = (),
             modules: tuple | None = None, actions=None,
             ai_overrides: dict | None = None):
    ai = AIConfig(enabled=ai_enabled, providers=providers,
                 user_cooldown_seconds=0,
                 overall_timeout_seconds=10.0,
                 max_retries_per_provider=1)
    if ai_overrides:
        ai = replace(ai, **ai_overrides)
    cfg = AppConfig(
        discord=DiscordConfig(token="test-token-not-real"),
        ai=ai,
        database_path=":memory:",
        modules=modules or ("core_admin", "moderation", "roles", "utility",
                            "welcome", "audit", "ai_chat", "tickets"),
    )
    app = build_context(cfg)
    app.actions = actions or FakeActions()
    # El tiempo de los cooldowns de test no debe depender del reloj real
    return app


def mock_chain(*providers) -> ProviderChain:
    return ProviderChain(list(providers), ChainConfig(
        overall_timeout_seconds=10.0, max_retries_per_provider=1,
        backoff_base_seconds=0.01))


def ai_service_with(providers, *, enabled=True, usage=None, **kw) -> AIService:
    cfg = AIConfig(enabled=enabled, providers=(), user_cooldown_seconds=0,
                   **{k: v for k, v in kw.items()
                      if k in AIConfig.__dataclass_fields__})
    return AIService(cfg, mock_chain(*providers), usage=usage)


MOCK_PROVIDER_CFG = ProviderConfig(name="mock", type="mock", model="mock-1",
                                   tier="small")


def mock_provider():
    return build_provider(MOCK_PROVIDER_CFG)
