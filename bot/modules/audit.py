"""Registro en canal: borrados, ediciones, entradas y salidas.

Solo espeja a un canal configurado (`log_channel_id`); el registro en
BD (audit_log) lo hacen los propios comandos vía ctx.audit().
"""
from __future__ import annotations

import logging

from ..core.formatting import escape_user_text
from .base import Module

log = logging.getLogger("bot.modules.audit")


class AuditModule(Module):
    name = "audit"

    def register(self, app) -> None:
        self.hook(app, "message_delete", self._on_delete)
        self.hook(app, "message_edit", self._on_edit)
        self.hook(app, "member_join", self._on_join)
        self.hook(app, "member_remove", self._on_remove)

    async def _log_channel(self, app, guild_id) -> int:
        return int(app.setting(guild_id, "log_channel_id", 0) or 0)

    async def _on_delete(self, payload: dict) -> None:
        app, actions, msg = payload["app"], payload["actions"], payload["message"]
        if actions is None or msg.guild_id is None or msg.author.is_bot:
            return
        ch = await self._log_channel(app, msg.guild_id)
        if not ch:
            return
        app.audit(msg.guild_id, msg.author.user_id, "message_deleted",
                  msg.message_id, msg.content[:200])
        await actions.send_message(ch, (
            f"🗑️ Mensaje borrado de **{escape_user_text(msg.author.name, 60)}** "
            f"(`{msg.author.user_id}`) en <#{msg.channel_id}>:\n"
            f"{escape_user_text(msg.content or '(sin contenido)', 800)}")[:1900])

    async def _on_edit(self, payload: dict) -> None:
        app, actions = payload["app"], payload["actions"]
        before, after = payload["before"], payload["after"]
        if actions is None or after.guild_id is None or after.author.is_bot:
            return
        if (before.content or "") == (after.content or ""):
            return
        ch = await self._log_channel(app, after.guild_id)
        if not ch:
            return
        await actions.send_message(ch, (
            f"✏️ Mensaje editado de **{escape_user_text(after.author.name, 60)}** "
            f"en <#{after.channel_id}>:\n"
            f"antes: {escape_user_text(before.content, 400)}\n"
            f"después: {escape_user_text(after.content, 400)}")[:1900])

    async def _on_join(self, payload: dict) -> None:
        app, actions = payload["app"], payload["actions"]
        guild_id, member = payload["guild_id"], payload["member"]
        if actions is None:
            return
        ch = await self._log_channel(app, guild_id)
        if ch:
            await actions.send_message(
                ch, f"📥 **{escape_user_text(member.name, 60)}** (`{member.user_id}`) entró al servidor.")
        app.audit(guild_id, member.user_id, "member_join")

    async def _on_remove(self, payload: dict) -> None:
        app, actions = payload["app"], payload["actions"]
        guild_id, member = payload["guild_id"], payload["member"]
        if actions is None:
            return
        ch = await self._log_channel(app, guild_id)
        if ch:
            await actions.send_message(
                ch, f"📤 **{escape_user_text(member.name, 60)}** (`{member.user_id}`) salió del servidor.")
        app.audit(guild_id, member.user_id, "member_leave")
