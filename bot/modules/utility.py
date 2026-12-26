"""Utilidades: info, dados, encuestas persistentes y recordatorios
con scheduler determinista."""
from __future__ import annotations

import logging
import random
import time

from ..core.formatting import format_duration, parse_duration_seconds
from ..core.permissions import MODERATE_MEMBERS
from .base import Module

log = logging.getLogger("bot.modules.utility")


class UtilityModule(Module):
    name = "utility"
    # Sin estado en memoria: las encuestas viven en SQLite (sobreviven
    # reinicios y las puede continuar otra instancia del proceso).

    def register(self, app) -> None:
        self.command(app, "userinfo", self._userinfo,
                     usage="userinfo [@usuario]", description="Info de un usuario")
        self.command(app, "serverinfo", self._serverinfo,
                     description="Info básica del servidor")
        self.command(app, "roll", self._roll, usage="roll [NdM]",
                     description="Tira dados (ej: 2d6)", cooldown_seconds=1)
        self.command(app, "poll", self._poll,
                     usage="poll pregunta | opción1 | opción2",
                     description="Crea una encuesta", cooldown_seconds=5)
        self.command(app, "vote", self._vote, usage="vote <número>",
                     description="Vota en la encuesta del canal")
        self.command(app, "pollclose", self._pollclose,
                     description="Cierra la encuesta del canal")
        self.command(app, "remind", self._remind,
                     usage="remind 10m|1h30m <mensaje>",
                     description="Recordatorio (persiste reinicios)")
        self.command(app, "reminders", self._reminders,
                     description="Tus recordatorios pendientes")

    async def _userinfo(self, ctx) -> None:
        target = ctx.mentioned_member() or ctx.author
        if ctx.args and ctx.args[0].startswith("<@"):
            got = await ctx.target_member()
            if got:
                target = got
        perms = ", ".join(sorted(target.permissions)[:12]) or "ninguno"
        await ctx.reply(
            f"👤 **{ctx.escape(target.name, 80)}** (`{target.user_id}`)\n"
            f"• Bot: {'sí' if target.is_bot else 'no'}\n"
            f"• Roles: {len(target.role_ids)}\n• Permisos: {perms}")

    async def _serverinfo(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro de un servidor.")
            return
        app = ctx.app
        await ctx.reply(
            f"🖥️ Servidor `{ctx.guild_id}`\n"
            f"• Prefijo: `{app.prefix_for(ctx.guild_id)}`\n"
            f"• IA: {'activada' if app.config.ai.enabled else 'desactivada'}\n"
            f"• Módulos: {', '.join(app.modules) or 'ninguno'}")

    async def _roll(self, ctx) -> None:
        spec = (ctx.args[0] if ctx.args else "1d20").lower()
        try:
            if "d" in spec:
                n_s, m_s = spec.split("d", 1)
                n, sides = int(n_s or 1), int(m_s)
            else:
                n, sides = 1, int(spec)
        except ValueError:
            await ctx.reply("Uso: `!roll 2d6` (dados entre 1 y 100, lados 2..1000).")
            return
        n = max(1, min(100, n))
        sides = max(2, min(1000, sides))
        rolls = [random.randint(1, sides) for _ in range(n)]
        await ctx.reply(f"🎲 `{n}d{sides}` → {rolls} = **{sum(rolls)}**")

    # -- encuestas ------------------------------------------------------------
    def _active_poll(self, ctx):
        polls = getattr(ctx.app, "polls", None)
        if polls is None:
            return None
        return polls.active_for_channel(ctx.guild_id or 0, ctx.channel_id)

    async def _poll(self, ctx) -> None:
        parts = [p.strip() for p in ctx.raw_args.split("|")]
        if len(parts) < 3 or not parts[0]:
            await ctx.reply("Uso: `!poll pregunta | opción 1 | opción 2`")
            return
        if self._active_poll(ctx) is not None:
            await ctx.reply("ℹ️ Ya hay una encuesta activa en este canal. "
                            "Cerrala con `!pollclose` antes de crear otra.")
            return
        question, options = parts[0][:200], [p[:80] for p in parts[1:7] if p]
        ctx.app.polls.create(ctx.guild_id or 0, ctx.channel_id, question,
                             options, ctx.author.user_id)
        lines = [f"📊 **{ctx.escape(question)}**"]
        for i, opt in enumerate(options, start=1):
            lines.append(f"{i}. {ctx.escape(opt)}")
        lines.append("Votá con `!vote <número>`. Cierre: `!pollclose`.")
        await ctx.reply("\n".join(lines)[:1900])

    async def _vote(self, ctx) -> None:
        poll = self._active_poll(ctx)
        if poll is None:
            await ctx.reply("ℹ️ No hay encuesta activa en este canal.")
            return
        if not ctx.args or not ctx.args[0].isdigit():
            await ctx.reply("Uso: `!vote <número>`")
            return
        choice = int(ctx.args[0])
        if not 1 <= choice <= len(poll.options):
            await ctx.reply(f"❓ Elegí entre 1 y {len(poll.options)}.")
            return
        ctx.app.polls.record_vote(poll.id, ctx.author.user_id, choice)
        await ctx.reply(f"✅ Voto registrado: opción {choice}.")

    async def _pollclose(self, ctx) -> None:
        poll = self._active_poll(ctx)
        if poll is None:
            await ctx.reply("ℹ️ No hay encuesta activa en este canal.")
            return
        if ctx.author.user_id != poll.author_id \
                and MODERATE_MEMBERS not in ctx.author.permissions \
                and "administrator" not in ctx.author.permissions \
                and ctx.author.user_id not in ctx.app.config.owner_ids:
            await ctx.reply("🚫 Solo quien creó la encuesta (o moderación) puede cerrarla.")
            return
        counts = ctx.app.polls.results(poll)
        ctx.app.polls.close(poll.id)
        ctx.audit("poll_close", details=poll.question[:100])
        lines = [f"📊 **{ctx.escape(poll.question)}** (cerrada)"]
        for i, (opt, n) in enumerate(zip(poll.options, counts), start=1):
            lines.append(f"{i}. {ctx.escape(opt)} — **{n}** voto(s)")
        lines.append(f"Total: {sum(counts)} voto(s)")
        await ctx.reply("\n".join(lines)[:1900])

    # -- recordatorios ----------------------------------------------------------
    async def _remind(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Los recordatorios funcionan dentro del servidor.")
            return
        if len(ctx.args) < 2:
            await ctx.reply("Uso: `!remind 10m mensaje` · `!remind 1h30m mensaje` "
                            "(un número pelado = minutos)")
            return
        seconds = parse_duration_seconds(ctx.args[0])
        if seconds is None or seconds <= 0:
            await ctx.reply("❓ No entendí la duración. Probá `10m`, `1h30m`, `2d`…")
            return
        seconds = min(seconds, 366 * 86400)
        message = " ".join(ctx.args[1:])[:500]
        fire_at = time.time() + seconds
        rid = ctx.app.reminders.add(ctx.guild_id, ctx.channel_id,
                                    ctx.author.user_id, fire_at, message)
        ctx.audit("reminder_set", details=f"#{rid} en {seconds}s")
        await ctx.reply(f"⏰ Listo: te aviso en {format_duration(seconds)} "
                        f"(recordatorio #{rid}).")

    async def _reminders(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro del servidor.")
            return
        items = ctx.app.reminders.list_for_user(ctx.guild_id, ctx.author.user_id)
        if not items:
            await ctx.reply("ℹ️ No tenés recordatorios pendientes.")
            return
        now = time.time()
        lines = ["⏰ Tus recordatorios:"]
        for r in items:
            when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(r.fire_at))
            lines.append(f"#{r.id} · {when} UTC · faltan {format_duration(r.fire_at - now)} · "
                         f"{ctx.escape(r.message, 100)}")
        await ctx.reply("\n".join(lines)[:1900])


class ReminderScheduler:
    """Entrega recordatorios vencidos. Lo corre el adaptador (loop asyncio);
    `tick` es testeable con reloj y acciones falsas."""
    def __init__(self, app, interval_seconds: float = 15.0):
        self.app = app
        self.interval = interval_seconds

    async def tick(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        sent = 0
        for r in self.app.reminders.due(now):
            try:
                text = f"⏰ <@{r.user_id}> recordatorio: {r.message}"
                await self.app.actions.send_message(r.channel_id, text)
                self.app.reminders.mark_sent(r.id)
                sent += 1
            except Exception:
                log.exception("Falló recordatorio #%s; queda pendiente", r.id)
        return sent

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("Error en el scheduler de recordatorios")
            await _sleep(self.interval)


async def _sleep(seconds: float) -> None:
    import asyncio
    await asyncio.sleep(seconds)
