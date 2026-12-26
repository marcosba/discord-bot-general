"""Moderación determinista: advertencias persistentes, acciones y
automoderación por reglas. La IA nunca castiga: como mucho, un humano
decide usar estos comandos."""
from __future__ import annotations

import logging
import re
import time
from collections import deque

from ..core.context import MessageContext
from ..errors import PermissionDenied
from ..core.formatting import escape_user_text, first_mention_id, parse_duration_seconds
from ..core.models import MemberSnapshot
from ..core.permissions import (ADMINISTRATOR, BAN_MEMBERS, KICK_MEMBERS,
                                MANAGE_MESSAGES, MODERATE_MEMBERS, can_act_on)
from .base import Module

log = logging.getLogger("bot.modules.moderation")


class ModerationModule(Module):
    name = "moderation"
    MAX_REPEAT = 5
    REPEAT_WINDOW = 60.0

    def __init__(self):
        self._recent: dict[tuple[int, int], deque[tuple[float, str]]] = {}

    def register(self, app) -> None:
        self.command(app, "warn", self._warn, permission=MODERATE_MEMBERS,
                     usage="warn @usuario [motivo]", description="Advierte a un usuario")
        self.command(app, "warnings", self._warnings, permission=MODERATE_MEMBERS,
                     usage="warnings @usuario", description="Lista advertencias")
        self.command(app, "clearwarn", self._clearwarn, permission=MODERATE_MEMBERS,
                     usage="clearwarn @usuario", description="Borra advertencias de alguien")
        self.command(app, "kick", self._kick, permission=KICK_MEMBERS,
                     usage="kick @usuario [motivo]", description="Expulsa a un usuario")
        self.command(app, "ban", self._ban, permission=BAN_MEMBERS,
                     usage="ban @usuario [motivo]", description="Banea a un usuario")
        self.command(app, "unban", self._unban, permission=BAN_MEMBERS,
                     usage="unban <id|@usuario>", description="Desbanea a un usuario")
        self.command(app, "timeout", self._timeout, permission=MODERATE_MEMBERS,
                     usage="timeout @usuario 10m [motivo]", description="Silencia temporalmente")
        self.command(app, "clear", self._clear, permission=MANAGE_MESSAGES,
                     usage="clear <cantidad>", description="Borra mensajes recientes",
                     cooldown_seconds=3)
        self.hook(app, "message", self._automod)

    # -- helpers --------------------------------------------------------------
    async def _resolve_target(self, ctx) -> MemberSnapshot:
        member = await ctx.target_member()
        if member is None:
            raise PermissionDenied("Indicá a quién aplicar la acción (mención o ID).")
        return member

    def _check_hierarchy(self, ctx, target: MemberSnapshot) -> None:
        if ctx.actions is None:
            return
        ok, why = can_act_on(ctx.author, target,
                             ctx.actions.bot_role_position(ctx.guild_id))
        if not ok:
            raise PermissionDenied(why)

    def _require_guild(self, ctx) -> int:
        if ctx.guild_id is None:
            raise PermissionDenied("Ese comando solo funciona dentro de un servidor.")
        return ctx.guild_id

    # -- comandos ---------------------------------------------------------------
    async def _warn(self, ctx) -> None:
        guild_id = self._require_guild(ctx)
        target = await self._resolve_target(ctx)
        if target.is_bot:
            raise PermissionDenied("No se advierte a bots.")
        reason = ctx.escape(ctx.reason_after_target("Sin motivo"), 300)
        wid = ctx.app.warnings.add(guild_id, target.user_id, ctx.author.user_id, reason)
        total = ctx.app.warnings.count(guild_id, target.user_id)
        ctx.audit("warn", target.user_id, f"#{wid} {reason}")
        await ctx.reply(f"⚠️ <@{target.user_id}> advertido (#{wid}). "
                        f"Total en el servidor: {total}. Motivo: {reason or '—'}")

    async def _warnings(self, ctx) -> None:
        guild_id = self._require_guild(ctx)
        target = await self._resolve_target(ctx)
        items = ctx.app.warnings.list_for(guild_id, target.user_id)
        if not items:
            await ctx.reply(f"ℹ️ <@{target.user_id}> no tiene advertencias.")
            return
        lines = [f"📋 Advertencias de <@{target.user_id}> ({len(items)} recientes):"]
        for w in items:
            when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(w.created_at))
            lines.append(f"#{w.id} · {when} UTC · por <@{w.moderator_id}> · "
                         f"{escape_user_text(w.reason, 150) or 'sin motivo'}")
        await ctx.reply("\n".join(lines)[:1900])

    async def _clearwarn(self, ctx) -> None:
        guild_id = self._require_guild(ctx)
        target = await self._resolve_target(ctx)
        removed = ctx.app.warnings.clear(guild_id, target.user_id)
        ctx.audit("clearwarn", target.user_id, f"{removed} borradas")
        await ctx.reply(f"✅ Se borraron {removed} advertencia(s) de <@{target.user_id}>.")

    async def _kick(self, ctx) -> None:
        guild_id = self._require_guild(ctx)
        target = await self._resolve_target(ctx)
        self._check_hierarchy(ctx, target)
        reason = ctx.reason_after_target("Expulsado por moderación")
        await ctx.actions.kick(guild_id, target.user_id, reason)
        ctx.audit("kick", target.user_id, reason)
        await ctx.reply(f"👢 <@{target.user_id}> expulsado.")

    async def _ban(self, ctx) -> None:
        guild_id = self._require_guild(ctx)
        target = await self._resolve_target(ctx)
        self._check_hierarchy(ctx, target)
        reason = ctx.reason_after_target("Baneado por moderación")
        await ctx.actions.ban(guild_id, target.user_id, reason)
        ctx.audit("ban", target.user_id, reason)
        await ctx.reply(f"🔨 <@{target.user_id}> baneado.")

    async def _unban(self, ctx) -> None:
        guild_id = self._require_guild(ctx)
        uid = first_mention_id(ctx.message.content)
        if uid is None:
            for tok in ctx.args:
                if tok.strip().lstrip("<@!>").isdigit():
                    uid = int(tok.strip().lstrip("<@!>"))
                    break
        if uid is None:
            raise PermissionDenied("Indicá el ID del usuario a desbanear.")
        await ctx.actions.unban(guild_id, uid, ctx.reason_after_target("Desbaneado"))
        ctx.audit("unban", uid)
        await ctx.reply(f"✅ <@{uid}> puede volver al servidor.")

    async def _timeout(self, ctx) -> None:
        guild_id = self._require_guild(ctx)
        target = await self._resolve_target(ctx)
        self._check_hierarchy(ctx, target)
        seconds = 600
        rest = []
        for tok in ctx.args[1:]:
            parsed = parse_duration_seconds(tok)
            if parsed is not None and not rest:
                seconds = parsed
            else:
                rest.append(tok)
        seconds = max(60, min(seconds, 28 * 86400))
        reason = " ".join(rest) or "Timeout por moderación"
        await ctx.actions.timeout(guild_id, target.user_id, seconds, reason)
        ctx.audit("timeout", target.user_id, f"{seconds}s {reason}")
        await ctx.reply(f"🔇 <@{target.user_id}> silenciado por {seconds // 60} min.")

    async def _clear(self, ctx) -> None:
        self._require_guild(ctx)
        amount = 10
        if ctx.args and ctx.args[0].isdigit():
            amount = max(1, min(100, int(ctx.args[0])))
        deleted = await ctx.actions.purge(ctx.channel_id, amount)
        ctx.audit("purge", details=f"{deleted} mensajes en canal {ctx.channel_id}")
        await ctx.reply(f"🧹 {deleted} mensaje(s) borrado(s).")

    # -- automoderación (hook determinista, sin IA) ------------------------------
    async def _automod(self, ctx: MessageContext) -> bool:
        app = ctx.app
        msg = ctx.message
        if msg.guild_id is None or not ctx.setting("automod_enabled", True):
            return False
        author = msg.author
        if ADMINISTRATOR in author.permissions or MANAGE_MESSAGES in author.permissions:
            return False
        # Rate-limit de escaneo: nada de trabajo caro por mensaje
        text = msg.content or ""
        low = text.lower()
        tokens = set(re.findall(r"[a-záéíóúñ0-9]+", low))
        banned = [str(w).lower() for w in (ctx.setting("banned_words", []) or [])]
        hit_word = next((w for w in banned if (w in tokens or " " in w and w in low)), None)
        mention_hits = len(re.findall(r"<@[!&]?\d+>", text))
        repeat_hit = self._is_repeat_spam(msg.guild_id, author.user_id, low)

        trigger = hit_word or (mention_hits > 5) or repeat_hit
        if not trigger:
            return False
        mode = str(ctx.setting("automod_action", "delete_warn") or "delete_warn")
        reason = (f"palabra prohibida: {hit_word}" if hit_word
                  else "spam de menciones" if mention_hits > 5 else "spam repetido")
        deleted = False
        if mode in {"delete_warn", "delete"} and ctx.actions is not None:
            deleted = await ctx.actions.delete_message(msg.channel_id, msg.message_id)
        if mode in {"delete_warn", "warn"}:
            app.warnings.add(msg.guild_id, author.user_id, 0, f"[automod] {reason}")
        app.audit(msg.guild_id, 0, "automod", author.user_id,
                  f"{reason} mode={mode} deleted={deleted}")
        if ctx.actions is not None:
            await ctx.actions.send_message(
                msg.channel_id,
                f"⚠️ <@{author.user_id}> mensaje en infracción ({reason}).")
        return True  # detener el flujo: nada de comandos ni IA de este mensaje

    def _is_repeat_spam(self, guild_id: int, user_id: int, normalized: str) -> bool:
        if not normalized.strip():
            return False
        now = time.time()
        key = (guild_id, user_id)
        dq = self._recent.setdefault(key, deque())
        dq.append((now, normalized))
        while dq and now - dq[0][0] > self.REPEAT_WINDOW:
            dq.popleft()
        identical = sum(1 for _, c in dq if c == normalized)
        if len(dq) == 0:
            self._recent.pop(key, None)
        return identical >= self.MAX_REPEAT
