"""Contextos que reciben los handlers/hooks. Sin discord.py.

CommandContext expone: mensaje, argumentos, config del servidor,
repos, acciones, auditoría y `reply()` (el adaptador trocea a 2000 si
hace falta). Los handlers nunca ven objetos de discord.py.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..errors import PermissionDenied
from . import formatting
from .models import IncomingMessage, MemberSnapshot
from .permissions import require as _require

if TYPE_CHECKING:  # evita ciclo: BotContext importa módulos → core
    from ..context import BotContext


class CommandContext:
    def __init__(self, app: "BotContext", message: IncomingMessage,
                 command_name: str = "", args: list[str] | None = None,
                 raw_args: str = "", reply_fn=None):
        self.app = app
        self.message = message
        self.command_name = command_name
        self.args = args or []
        self.raw_args = raw_args
        # Slash commands: el adaptador captura las respuestas en vez de
        # enviarlas al canal (ver Engine.invoke_command).
        self._reply_fn = reply_fn

    # -- atajos ------------------------------------------------------------
    @property
    def guild_id(self) -> int | None:
        return self.message.guild_id

    @property
    def channel_id(self) -> int:
        return self.message.channel_id

    @property
    def author(self) -> MemberSnapshot:
        return self.message.author

    @property
    def actions(self):
        return self.app.actions

    @property
    def db(self):
        return self.app.db

    def setting(self, key: str, default=None):
        return self.app.setting(self.guild_id, key, default)

    def t(self, key: str, **kw) -> str:
        return self.app.t(key, **kw)

    def require(self, permission: str | None) -> None:
        _require(self.author, permission,
                 owner_ids=frozenset(self.app.config.owner_ids))

    def arg(self, index: int, default: str = "") -> str:
        return self.args[index] if 0 <= index < len(self.args) else default

    def remaining(self, start: int = 0) -> str:
        return " ".join(self.args[start:])

    def audit(self, action: str, target_id: int | None = None, details: str = "") -> None:
        self.app.audit(self.guild_id, self.author.user_id, action, target_id, details)

    async def reply(self, text: str) -> None:
        if not text:
            return
        if self._reply_fn is not None:
            await self._reply_fn(text)
        elif self.actions is not None:
            await self.actions.send_message(self.channel_id, text)

    # -- objetivos ----------------------------------------------------------
    def mentioned_member(self) -> MemberSnapshot | None:
        for uid, member in self.message.mentions.items():
            if uid != self.author.user_id:
                return member
        return None

    async def target_member(self) -> MemberSnapshot | None:
        """Mención primero; después un ID suelto resuelto vía acciones."""
        m = self.mentioned_member()
        if m is not None:
            return m
        for tok in self.args:
            tok = tok.strip()
            if tok.isdigit():
                uid = int(tok)
                if uid in self.message.mentions:
                    return self.message.mentions[uid]
                if self.actions is not None and self.guild_id is not None:
                    return await self.actions.get_member(self.guild_id, uid)
                return MemberSnapshot(user_id=uid, name=str(uid))
        return None

    def reason_after_target(self, default: str = "") -> str:
        parts = list(self.args)
        if parts and parts[0].strip().lstrip("<@!>").isdigit():
            parts = parts[1:]
        elif self.message.mentions and parts and parts[0].startswith("<@"):
            parts = parts[1:]
        reason = " ".join(parts).strip()
        return reason or default

    def escape(self, text: str, limit: int = 500) -> str:
        return formatting.escape_user_text(text, limit)


class MessageContext(CommandContext):
    """Para hooks de mensaje (automod, IA): sin comando en curso."""
    pass
