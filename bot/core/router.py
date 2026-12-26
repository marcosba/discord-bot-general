"""Router determinista de comandos por prefijo (o mención al bot).

Reemplaza a `commands.Bot` de discord.py a propósito: parseo,
permisos y cooldowns quedan en código propio, testeable offline y
reutilizable mañana por slash commands (misma tabla de handlers).
"""
from __future__ import annotations

import logging
import shlex
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from ..errors import CooldownActive, PermissionDenied
from .classifier import normalize, strip_mentions
from .context import CommandContext
from .permissions import has_permission

log = logging.getLogger("bot.router")

Handler = Callable[[CommandContext], Awaitable[None]]


@dataclass(frozen=True)
class Command:
    name: str
    handler: Handler
    aliases: tuple[str, ...] = ()
    permission: str | None = None
    cooldown_seconds: float = 0.0
    description: str = ""
    usage: str = ""
    module: str = ""


class Router:
    def __init__(self):
        self._by_token: dict[str, Command] = {}
        self.commands: dict[str, Command] = {}

    def register(self, name: str, handler: Handler, *, aliases: tuple[str, ...] = (),
                 permission: str | None = None, cooldown_seconds: float = 0.0,
                 description: str = "", usage: str = "", module: str = "") -> Command:
        cmd = Command(name=name.lower(), handler=handler,
                      aliases=tuple(a.lower() for a in aliases),
                      permission=permission, cooldown_seconds=cooldown_seconds,
                      description=description, usage=usage, module=module)
        self.commands[cmd.name] = cmd
        self._by_token[cmd.name] = cmd
        for a in cmd.aliases:
            self._by_token[a] = cmd
        return cmd

    def parse(self, content: str, prefix: str, *, mentions_bot: bool = False):
        """-> (nombre, args, raw_args) o None si no es comando.

        Vía mención solo hay comando si la primera palabra ES un comando
        conocido; texto libre tras la mención sigue hacia la IA.
        Vía prefijo, un token desconocido también llega (para avisar).
        """
        text = content or ""
        body: str | None = None
        via_prefix = bool(prefix and text.startswith(prefix))
        if via_prefix:
            body = text[len(prefix):]
        elif mentions_bot:
            body = strip_mentions(text)
        if body is None or not body.strip():
            return None
        body = body.strip()
        head, _, rest = body.partition(" ")
        name = head.lower().strip()
        if name not in self._by_token:
            if via_prefix:
                return name, [], rest.strip()  # comando desconocido: el engine avisa
            return None  # mención + texto libre → flujo de IA
        try:
            args = shlex.split(rest) if rest.strip() else []
        except ValueError:
            args = rest.split()
        return name, args, rest.strip()

    def get(self, token: str) -> Command | None:
        return self._by_token.get((token or "").lower())

    def visible_commands(self, member, owner_ids: frozenset[int] = frozenset()) -> list[Command]:
        out = []
        for cmd in self.commands.values():
            if has_permission(member, cmd.permission, owner_ids=owner_ids):
                out.append(cmd)
        return sorted(out, key=lambda c: c.name)

    async def dispatch(self, ctx: CommandContext) -> bool:
        """True si había comando (conocido o no). Permiso/cooldown se
        resuelven acá en código, con respuesta amable y auditoría."""
        cmd = self.get(ctx.command_name)
        if cmd is None:
            await ctx.reply(ctx.t("unknown_command"))
            return True
        app = ctx.app
        try:
            ctx.require(cmd.permission)
        except PermissionDenied as exc:
            ctx.audit("permission_denied", details=f"{cmd.name}: {exc.reason}")
            await ctx.reply(ctx.t("no_permission"))
            return True
        if cmd.cooldown_seconds > 0:
            key = f"cmd:{cmd.name}:{ctx.author.user_id}"
            try:
                app.cooldowns.check(key, cmd.cooldown_seconds)
            except CooldownActive as exc:
                await ctx.reply(ctx.t("cooldown", s=exc.retry_after))
                return True
        try:
            await cmd.handler(ctx)
        except PermissionDenied as exc:
            ctx.audit("permission_denied", details=f"{cmd.name}: {exc.reason}")
            await ctx.reply(f"🚫 {exc.reason}")
        except Exception:  # un handler roto no tumba el bot
            log.exception("Error en comando %s (módulo %s)", cmd.name, cmd.module)
            ctx.audit("command_error", details=cmd.name)
            await ctx.reply("⚠️ Ocurrió un error ejecutando ese comando. "
                            "Quedó registrado en el log del bot.")
        return True
