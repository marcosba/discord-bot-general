"""Engine: flujo determinista por mensaje, independiente de Discord.

Orden: hooks previos (automod) → comando por prefijo/mención →
hooks de IA. Cada paso aislado: si un módulo falla, se registra y el
resto continúa. La IA jamás está en el camino de un comando.
"""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from .context import CommandContext, MessageContext
from .models import IncomingMessage, MemberSnapshot

if TYPE_CHECKING:
    from ..context import BotContext

log = logging.getLogger("bot.engine")


class Engine:
    def __init__(self, app: "BotContext"):
        self.app = app

    # -- mensajes -------------------------------------------------------------
    async def handle_message(self, msg: IncomingMessage) -> None:
        app = self.app
        actions = app.actions
        if actions is not None and getattr(actions, "bot_user_id", 0) \
                and msg.author.user_id == actions.bot_user_id:
            return
        if msg.author.is_bot and app.config.discord.ignore_other_bots:
            return

        mctx = MessageContext(app, msg)

        # 1) Hooks previos (automod determinista). True = detener flujo.
        for hook in list(app.hooks.get("message", [])):
            try:
                stop = await hook(mctx)
            except Exception:
                log.exception("Error en hook de mensaje")
                stop = False
            if stop:
                return

        # 2) Comandos (deterministas, sin IA)
        prefix = app.prefix_for(msg.guild_id)
        parsed = app.router.parse(msg.content, prefix,
                                  mentions_bot=msg.mentions_bot)
        if parsed is not None:
            name, args, raw = parsed
            ctx = CommandContext(app, msg, command_name=name, args=args,
                                 raw_args=raw)
            await app.router.dispatch(ctx)
            return

        # 3) IA: solo si corresponde (mención, respuesta al bot o canal IA)
        ai_channel = app.setting(msg.guild_id, "ai_channel_id", 0)
        wants_ai = (msg.mentions_bot or msg.reply_to_bot
                    or (ai_channel and int(ai_channel) == msg.channel_id))
        if wants_ai and msg.guild_id is not None:
            for hook in list(app.hooks.get("ai_message", [])):
                try:
                    handled = await hook(mctx)
                except Exception:
                    log.exception("Error en hook de IA")
                    handled = False
                if handled:
                    return

    async def invoke_command(self, msg: IncomingMessage, command_name: str,
                             args: list[str], raw_args: str = "") -> list[str]:
        """Invocación programática (slash): mismos handlers/permisos/
        cooldowns que el prefijo, pero las respuestas se capturan y se
        devuelven para que el adaptador las muestre en la interacción.
        Las acciones reales (kick, roles…) sí se ejecutan vía `actions`.
        """
        replies: list[str] = []

        async def capture(text: str) -> None:
            replies.append(text)

        ctx = CommandContext(self.app, msg,
                             command_name=command_name.lower(),
                             args=list(args), raw_args=raw_args,
                             reply_fn=capture)
        await self.app.router.dispatch(ctx)
        return replies

    async def handle_reaction_add(self, *, guild_id: int, user_id: int,
                                  channel_id: int, message_id: int, emoji: str,
                                  member: MemberSnapshot | None) -> None:
        actions = self.app.actions
        if actions is not None and getattr(actions, "bot_user_id", 0) \
                and user_id == actions.bot_user_id:
            return
        await self._dispatch_event("reaction_add", {
            "guild_id": guild_id, "user_id": user_id, "channel_id": channel_id,
            "message_id": message_id, "emoji": emoji, "member": member,
            "app": self.app, "actions": actions})

    async def handle_reaction_remove(self, *, guild_id: int, user_id: int,
                                     channel_id: int, message_id: int, emoji: str,
                                     member: MemberSnapshot | None) -> None:
        actions = self.app.actions
        if actions is not None and getattr(actions, "bot_user_id", 0) \
                and user_id == actions.bot_user_id:
            return
        await self._dispatch_event("reaction_remove", {
            "guild_id": guild_id, "user_id": user_id, "channel_id": channel_id,
            "message_id": message_id, "emoji": emoji, "member": member,
            "app": self.app, "actions": actions})

    # -- eventos de servidor ----------------------------------------------------
    async def _dispatch_event(self, event: str, payload: dict) -> None:
        for hook in list(self.app.hooks.get(event, [])):
            try:
                await hook(payload)
            except Exception:
                log.exception("Error en hook %s", event)

    async def handle_member_join(self, guild_id: int, member: MemberSnapshot) -> None:
        await self._dispatch_event("member_join",
                                   {"guild_id": guild_id, "member": member,
                                    "app": self.app, "actions": self.app.actions})

    async def handle_member_remove(self, guild_id: int, member: MemberSnapshot) -> None:
        await self._dispatch_event("member_remove",
                                   {"guild_id": guild_id, "member": member,
                                    "app": self.app, "actions": self.app.actions})

    async def handle_message_delete(self, msg: IncomingMessage) -> None:
        await self._dispatch_event("message_delete",
                                   {"message": msg, "app": self.app,
                                    "actions": self.app.actions})

    async def handle_message_edit(self, before: IncomingMessage,
                                  after: IncomingMessage) -> None:
        await self._dispatch_event("message_edit",
                                   {"before": before, "after": after,
                                    "app": self.app, "actions": self.app.actions})
