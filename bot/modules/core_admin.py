"""Administración: ping, help, status y configuración por servidor."""
from __future__ import annotations

import logging

from ..core.formatting import format_duration
from ..core.permissions import MANAGE_GUILD
from ..core.settings_schema import GUILD_SETTING_SCHEMA, validate_value
from .base import Module

log = logging.getLogger("bot.modules.core_admin")


class CoreAdminModule(Module):
    name = "core_admin"

    def register(self, app) -> None:
        self.command(app, "ping", self._ping, cooldown_seconds=2,
                     description="Responde pong y muestra el tiempo activo")
        self.command(app, "help", self._help, aliases=("ayuda",),
                     description="Lista comandos (o detalle de uno)")
        self.command(app, "status", self._status, cooldown_seconds=5,
                     description="Estado del bot, la IA y la base de datos")
        self.command(app, "set", self._set, permission=MANAGE_GUILD,
                     usage="set <clave> <valor>",
                     description="Configura una opción del servidor")
        self.command(app, "unset", self._unset, permission=MANAGE_GUILD,
                     usage="unset <clave>", description="Borra una opción del servidor")
        self.command(app, "config", self._config, permission=MANAGE_GUILD,
                     description="Muestra la configuración del servidor")

    async def _ping(self, ctx) -> None:
        await ctx.reply(f"🏓 Pong. Llevo activo {format_duration(ctx.app.uptime_seconds())}.")

    async def _help(self, ctx) -> None:
        app = ctx.app
        owner_ids = frozenset(app.config.owner_ids)
        if ctx.args:
            cmd = app.router.get(ctx.args[0])
            if cmd is None:
                await ctx.reply(ctx.t("unknown_command"))
                return
            bits = [f"**{app.prefix_for(ctx.guild_id)}{cmd.name}**"]
            if cmd.aliases:
                bits.append(f"alias: {', '.join(cmd.aliases)}")
            if cmd.usage:
                bits.append(f"uso: `{app.prefix_for(ctx.guild_id)}{cmd.usage}`")
            if cmd.description:
                bits.append(cmd.description)
            if cmd.permission:
                bits.append(f"permiso: `{cmd.permission}`")
            bits.append(f"módulo: `{cmd.module or '—'}`")
            await ctx.reply("\n".join(bits))
            return
        visible = app.router.visible_commands(ctx.author, owner_ids)
        lines = [f"**{ctx.t('help_header')}** ({len(visible)})"]
        for cmd in visible:
            desc = f" — {cmd.description}" if cmd.description else ""
            lines.append(f"`{app.prefix_for(ctx.guild_id)}{cmd.name}`{desc}")
        lines.append(ctx.t("help_footer"))
        await ctx.reply("\n".join(lines)[:1900])

    async def _status(self, ctx) -> None:
        app = ctx.app
        cfg = app.config
        lines = [f"**{ctx.t('status_title')}**",
                 f"{ctx.t('status_uptime')}: {format_duration(app.uptime_seconds())}"]
        if cfg.ai.enabled and app.ai is not None and app.ai.chain is not None:
            names = ", ".join(app.ai.chain.names) or "—"
            open_now = [n for n, p in zip(app.ai.chain.names, app.ai.chain.providers)
                        if app.ai.chain.breakers.is_open(n)]
            lines.append(f"{ctx.t('status_ai')}: {ctx.t('status_ai_on')} ({len(app.ai.chain.providers)} proveedor(es))")
            lines.append(f"{ctx.t('status_providers')}: {names}")
            if open_now:
                lines.append(f"⚠️ En enfriamiento (circuito abierto): {', '.join(open_now)}")
            if app.ai.last_degradation:
                lines.append(f"Última degradación de IA: {app.ai.last_degradation[:160]}")
        else:
            lines.append(f"{ctx.t('status_ai')}: {ctx.t('status_ai_off')}")
        lines.append(f"{ctx.t('status_modules')}: {', '.join(app.modules) or 'ninguno'}")
        health = app.db.health()
        lines.append(f"{ctx.t('status_db')}: {'✅' if health.get('ok') else '❌ ' + str(health.get('error', ''))}")
        await ctx.reply("\n".join(lines))

    async def _set(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ La configuración por servidor solo aplica dentro de un servidor.")
            return
        if len(ctx.args) < 2:
            keys = ", ".join(sorted(GUILD_SETTING_SCHEMA))
            await ctx.reply(f"Uso: `set <clave> <valor>`\nClaves: {keys}")
            return
        key = ctx.args[0].lower()
        spec = GUILD_SETTING_SCHEMA.get(key)
        if spec is None:
            await ctx.reply(f"❓ Clave desconocida: `{key}`. Ver `!config`.")
            return
        raw_value = " ".join(ctx.args[1:])
        try:
            value = spec.coerce(raw_value)
            validate_value(key, spec, value)
        except (ValueError, TypeError) as exc:
            await ctx.reply(f"❌ Valor inválido para `{key}`: {exc}")
            return
        ctx.app.settings.set(ctx.guild_id, key, value, ctx.author.user_id)
        ctx.audit("config_set", details=f"{key}={value!r}")
        await ctx.reply(f"✅ `{key}` configurado.")

    async def _unset(self, ctx) -> None:
        if ctx.guild_id is None or not ctx.args:
            await ctx.reply("Uso: `unset <clave>`")
            return
        key = ctx.args[0].lower()
        existed = ctx.app.settings.unset(ctx.guild_id, key)
        ctx.audit("config_unset", details=key)
        await ctx.reply(f"✅ `{key}` {'borrado' if existed else 'ya no tenía valor'}."

                        if existed else f"ℹ️ `{key}` no tenía valor en este servidor.")

    async def _config(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro de un servidor.")
            return
        stored = ctx.app.settings.all_for_guild(ctx.guild_id)
        lines = ["⚙️ **Configuración del servidor**"]
        for key, spec in sorted(GUILD_SETTING_SCHEMA.items()):
            current = stored.get(key, spec.default)
            mark = "•" if key in stored else "·"
            lines.append(f"{mark} `{key}` = {current!r} — {spec.description}")
        await ctx.reply("\n".join(lines)[:1900])
