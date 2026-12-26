"""Tickets simples y persistidos.

`!ticket [tema]` crea un canal privado (dueño + staff + bot) y guarda
el ticket en SQLite. `!ticket close` (dentro del canal, dueño o
moderación) lo cierra y lo bloquea. Un ticket abierto por usuario.

La creación/cierre de canales vive en el adaptador (`create_channel` /
`close_channel`), que re-verifica permisos antes de tocar Discord.
"""
from __future__ import annotations

import logging
import re

from ..core.permissions import MODERATE_MEMBERS, has_permission
from .base import Module

log = logging.getLogger("bot.modules.tickets")


def _slug(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:limit].strip("-") or "consulta"


class TicketsModule(Module):
    name = "tickets"

    def register(self, app) -> None:
        self.command(app, "ticket", self._ticket,
                     usage="ticket [tema] | ticket close [motivo]",
                     description="Abre tu ticket (o cerralo dentro del canal)",
                     cooldown_seconds=10)
        self.command(app, "tickets", self._list,
                     permission=MODERATE_MEMBERS,
                     description="Lista tickets abiertos (staff)")

    async def _ticket(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Los tickets funcionan dentro del servidor.")
            return
        sub = ctx.arg(0).lower()
        if sub == "close":
            await self._close(ctx, reason=" ".join(ctx.args[1:]))
            return
        await self._open(ctx, topic=ctx.raw_args.strip()[:200])

    async def _open(self, ctx, topic: str) -> None:
        repo = ctx.app.tickets
        existing = repo.open_for_owner(ctx.guild_id, ctx.author.user_id)
        if existing is not None:
            await ctx.reply(f"ℹ️ Ya tenés un ticket abierto: <#{existing.channel_id}>. "
                            "Cerralo ahí con `!ticket close`.")
            return
        category_id = int(ctx.setting("ticket_category_id", 0) or 0)
        name = f"ticket-{ctx.author.user_id}-{_slug(topic)}"[:90]
        try:
            channel_id = await ctx.actions.create_channel(
                ctx.guild_id, name, category_id, ctx.author.user_id, topic)
        except Exception:
            log.exception("create_channel falló")
            await ctx.reply("⚠️ No pude crear el canal del ticket "
                            "(revisá permisos/categoría del bot). Quedó registrado.")
            return
        tid = repo.add(ctx.guild_id, int(channel_id), ctx.author.user_id, topic)
        ctx.audit("ticket_open", target_id=int(channel_id), details=f"#{tid} {topic}")
        await ctx.reply(f"🎫 Ticket #{tid} creado: <#{channel_id}>. "
                        "Contanos ahí; cerralo con `!ticket close`.")

    async def _close(self, ctx, reason: str) -> None:
        repo = ctx.app.tickets
        ticket = repo.by_channel(ctx.guild_id, ctx.channel_id)
        if ticket is None or ticket.status != "open":
            await ctx.reply("ℹ️ Este canal no es un ticket abierto. "
                            "Abrí uno con `!ticket [tema]`.")
            return
        is_owner = ctx.author.user_id == ticket.owner_id
        is_mod = has_permission(ctx.author, MODERATE_MEMBERS,
                                owner_ids=frozenset(ctx.app.config.owner_ids))
        if not (is_owner or is_mod):
            await ctx.reply("🚫 Solo el dueño del ticket o moderación puede cerrarlo.")
            return
        repo.close(ticket.id, ctx.author.user_id)
        closed = False
        try:
            closed = bool(await ctx.actions.close_channel(ticket.channel_id, ticket.owner_id))
        except Exception:
            log.exception("close_channel falló")
        ctx.audit("ticket_close", target_id=ticket.channel_id,
                  details=f"#{ticket.id} {reason[:100]}")
        # Aviso al canal de registro si está configurado (o al propio ticket)
        log_channel = int(ctx.setting("log_channel_id", 0) or 0)
        notice = (f"🔒 Ticket #{ticket.id} cerrado por <@{ctx.author.user_id}>"
                  + (f": {ctx.escape(reason, 200)}" if reason else "."))
        if log_channel and log_channel != ticket.channel_id:
            try:
                await ctx.actions.send_message(log_channel, notice)
            except Exception:
                log.exception("No pude avisar el cierre al canal de registro")
        await ctx.reply(notice + ("" if closed else
                                   " (el canal quedó cerrado en el registro; "
                                   "revisá a mano sus permisos)"))

    async def _list(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro del servidor.")
            return
        items = ctx.app.tickets.list_open(ctx.guild_id)
        if not items:
            await ctx.reply("ℹ️ No hay tickets abiertos.")
            return
        lines = ["🎫 Tickets abiertos:"]
        for t in items:
            lines.append(f"#{t.id} · <#{t.channel_id}> · <@{t.owner_id}> · "
                         f"{ctx.escape(t.topic, 80) or 'sin tema'}")
        await ctx.reply("\n".join(lines)[:1900])
