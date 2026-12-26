"""Bienvenida/despedida y rol automático al entrar (determinista)."""
from __future__ import annotations

import logging

from ..core.formatting import escape_user_text
from .base import Module

log = logging.getLogger("bot.modules.welcome")


class WelcomeModule(Module):
    name = "welcome"

    def register(self, app) -> None:
        self.hook(app, "member_join", self._on_join)
        self.hook(app, "member_remove", self._on_remove)

    def _render(self, template: str, user_id: int, guild_name: str) -> str:
        return (template.replace("{user}", f"<@{user_id}>")
                        .replace("{server}", escape_user_text(guild_name, 80)))

    async def _on_join(self, payload: dict) -> None:
        app, actions = payload["app"], payload["actions"]
        guild_id, member = payload["guild_id"], payload["member"]
        channel_id = int(app.setting(guild_id, "welcome_channel_id", 0) or 0)
        autorole = int(app.setting(guild_id, "autorole_id", 0) or 0)
        if autorole and actions is not None:
            try:
                await actions.add_role(guild_id, member.user_id, autorole)
            except Exception:
                log.exception("autorole falló para %s", member.user_id)
        template = str(app.setting(guild_id, "welcome_message", "") or "")
        if channel_id and template and actions is not None:
            guild_name = app.guild_names.get(int(guild_id), "")
            await actions.send_message(
                channel_id, self._render(template, member.user_id, guild_name)[:1900])

    async def _on_remove(self, payload: dict) -> None:
        app, actions = payload["app"], payload["actions"]
        guild_id, member = payload["guild_id"], payload["member"]
        channel_id = int(app.setting(guild_id, "welcome_channel_id", 0) or 0)
        template = str(app.setting(guild_id, "goodbye_message", "") or "")
        if channel_id and template and actions is not None:
            guild_name = app.guild_names.get(int(guild_id), "")
            await actions.send_message(
                channel_id, self._render(template, member.user_id, guild_name)[:1900])
