"""Roles auto-asignables (`!iam` / `!uniam`).

Solo roles de la lista blanca del servidor (`self_roles`). El chequeo
de jerarquía bot>rol se repite en el adaptador al ejecutar.
"""
from __future__ import annotations

import logging
import re

from ..core.permissions import MANAGE_ROLES
from .base import Module

log = logging.getLogger("bot.modules.roles")

_ROLE_MENTION_RE = re.compile(r"<@&(\d+)>")
_CUSTOM_EMOJI_RE = re.compile(r"<a?:[^:\s>]+:(\d+)>")


def emoji_key(raw: str) -> str:
    """Forma comparable de un emoji de reacción: 'custom:<id>' para los
    de servidor, el carácter (sin selector de variación) para unicode."""
    raw = (raw or "").strip()
    m = _CUSTOM_EMOJI_RE.match(raw)
    if m:
        return f"custom:{m.group(1)}"
    return raw.replace("\ufe0f", "")


class RolesModule(Module):
    name = "roles"

    def register(self, app) -> None:
        self.command(app, "roles", self._list,
                     description="Lista roles auto-asignables")
        self.command(app, "iam", self._iam, aliases=("unirme",),
                     usage="iam <rol|@rol|id>", description="Recibe un rol de la lista")
        self.command(app, "uniam", self._uniam,
                     usage="uniam <rol|@rol|id>", description="Quita un rol de la lista")
        self.command(app, "rrole", self._rrole, aliases=("reactionrole",),
                     usage="rrole add <msg_id> <emoji> <rol> | remove <msg_id> <emoji> | list",
                     description="Roles por reacción (mensaje actual)")
        self.command(app, "rroles", self._rroles,
                     usage="rroles [msg_id]", description="Lista roles por reacción")
        self.hook(app, "reaction_add", lambda p: self._on_reaction(p, True))
        self.hook(app, "reaction_remove", lambda p: self._on_reaction(p, False))

    def _allowed(self, ctx) -> list[int]:
        return [int(r) for r in (ctx.setting("self_roles", []) or [])]

    async def _resolve_role(self, ctx) -> int | None:
        allowed = self._allowed(ctx)
        if not allowed:
            return None
        m = _ROLE_MENTION_RE.search(ctx.message.content)
        candidates: list[int] = []
        if m:
            candidates.append(int(m.group(1)))
        for tok in ctx.args:
            if tok.isdigit():
                candidates.append(int(tok))
            else:
                break
        for cand in candidates:
            if cand in allowed:
                return cand
        # Por nombre (case-insensitive) vía el adaptador
        wanted = " ".join(ctx.args).lower().strip()
        if wanted and ctx.actions is not None and ctx.guild_id is not None:
            try:
                for rid, rname, _pos in await ctx.actions.list_roles(ctx.guild_id):
                    if rname.lower() == wanted and rid in allowed:
                        return rid
            except Exception:
                log.exception("list_roles falló")
        return candidates[0] if candidates else None

    async def _list(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro de un servidor.")
            return
        allowed = self._allowed(ctx)
        if not allowed:
            await ctx.reply("ℹ️ Este servidor no tiene roles auto-asignables. "
                            "Un admin puede configurar: `!set self_roles <id1,id2>`")
            return
        names = []
        for rid in allowed:
            name = None
            if ctx.actions is not None:
                name = await ctx.actions.role_name(ctx.guild_id, rid)
            names.append(f"<@&{rid}>" + (f" ({name})" if name else ""))
        await ctx.reply("🎭 Roles disponibles: " + ", ".join(names)
                        + "\nUsá `!iam <rol>` / `!uniam <rol>`.")

    async def _iam(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro de un servidor.")
            return
        rid = await self._resolve_role(ctx)
        if rid is None:
            await ctx.reply("❓ Indicá un rol de la lista (`!roles`).")
            return
        if rid not in self._allowed(ctx):
            await ctx.reply("🚫 Ese rol no es auto-asignable en este servidor.")
            return
        await ctx.actions.add_role(ctx.guild_id, ctx.author.user_id, rid)
        ctx.audit("role_add", ctx.author.user_id, f"rol {rid}")
        await ctx.reply(f"✅ Rol <@&{rid}> asignado.")

    async def _uniam(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro de un servidor.")
            return
        rid = await self._resolve_role(ctx)
        if rid is None:
            await ctx.reply("❓ Indicá un rol de la lista (`!roles`).")
            return
        if rid not in self._allowed(ctx):
            await ctx.reply("🚫 Ese rol no es auto-asignable en este servidor.")
            return
        await ctx.actions.remove_role(ctx.guild_id, ctx.author.user_id, rid)
        ctx.audit("role_remove", ctx.author.user_id, f"rol {rid}")
        await ctx.reply(f"✅ Rol <@&{rid}> retirado.")

    # -- roles por reacción (persistidos) ---------------------------------------
    async def _resolve_any_role(self, ctx, tokens: list[str]) -> int | None:
        joined = " ".join(tokens)
        m = _ROLE_MENTION_RE.search(joined)
        if m:
            return int(m.group(1))
        for tok in tokens:
            if tok.isdigit():
                return int(tok)
        wanted = joined.strip().lower()
        if wanted and ctx.actions is not None and ctx.guild_id is not None:
            try:
                for rid, rname, _pos in await ctx.actions.list_roles(ctx.guild_id):
                    if rname.lower() == wanted:
                        return rid
            except Exception:
                log.exception("list_roles falló")
        return None

    async def _rrole(self, ctx) -> None:
        sub = ctx.arg(0).lower()
        if sub == "list":
            await self._rroles(ctx)
            return
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro de un servidor.")
            return
        ctx.require(MANAGE_ROLES)
        repo = ctx.app.reaction_roles
        if sub == "add":
            if len(ctx.args) < 4 or not ctx.args[1].isdigit():
                await ctx.reply("Uso: `!rrole add <msg_id> <emoji> <rol>` "
                                "(el mensaje debe estar en este canal)")
                return
            message_id = int(ctx.args[1])
            emoji_raw = ctx.args[2]
            role_id = await self._resolve_any_role(ctx, ctx.args[3:])
            if role_id is None:
                await ctx.reply("❓ No encuentro ese rol en el servidor.")
                return
            repo.add(ctx.guild_id, ctx.channel_id, message_id,
                     emoji_key(emoji_raw), emoji_raw, role_id, ctx.author.user_id)
            seeded = False
            try:
                seeded = bool(await ctx.actions.add_reaction(
                    ctx.channel_id, message_id, emoji_raw))
            except Exception:
                log.exception("add_reaction falló")
            ctx.audit("reaction_role_set", details=f"msg={message_id} emoji={emoji_raw} rol={role_id}")
            await ctx.reply(f"✅ {emoji_raw} en el mensaje `{message_id}` → <@&{role_id}>"
                            + ("" if seeded else " (configurado; no pude reaccionar al mensaje)"))
            return
        if sub == "remove":
            if len(ctx.args) < 3 or not ctx.args[1].isdigit():
                await ctx.reply("Uso: `!rrole remove <msg_id> <emoji>`")
                return
            removed = repo.remove(ctx.guild_id, ctx.channel_id,
                                  int(ctx.args[1]), emoji_key(ctx.args[2]))
            ctx.audit("reaction_role_remove", details=f"msg={ctx.args[1]}")
            await ctx.reply("✅ " + ("Configuración borrada." if removed
                                     else "No había configuración para ese emoji/mensaje."))
            return
        await ctx.reply("Uso: `!rrole add <msg_id> <emoji> <rol>` · "
                        "`!rrole remove <msg_id> <emoji>` · `!rroles`")

    async def _rroles(self, ctx) -> None:
        if ctx.guild_id is None:
            await ctx.reply("⚠️ Solo dentro de un servidor.")
            return
        repo = ctx.app.reaction_roles
        if ctx.args and ctx.args[0].isdigit():
            items = repo.list_for_message(ctx.guild_id, ctx.channel_id, int(ctx.args[0]))
            header = f"🎭 Roles por reacción del mensaje `{ctx.args[0]}`:"
        else:
            items = repo.list_for_guild(ctx.guild_id, limit=25)
            header = "🎭 Roles por reacción configurados:"
        if not items:
            await ctx.reply("ℹ️ No hay roles por reacción configurados. "
                            "Creá uno con `!rrole add <msg_id> <emoji> <rol>` en el canal del mensaje.")
            return
        lines = [header]
        for rr in items:
            lines.append(f"• <#{rr.channel_id}> msg `{rr.message_id}` {rr.emoji_raw} → <@&{rr.role_id}>")
        await ctx.reply("\n".join(lines)[:1900])

    async def _on_reaction(self, payload: dict, added: bool) -> None:
        app = payload["app"]
        actions = payload["actions"]
        repo = getattr(app, "reaction_roles", None)
        if repo is None or actions is None:
            return
        member = payload.get("member")
        if member is not None and getattr(member, "is_bot", False):
            return
        rr = repo.find(int(payload["guild_id"]), int(payload["channel_id"]),
                       int(payload["message_id"]), emoji_key(str(payload["emoji"])))
        if rr is None:
            return
        user_id = int(payload["user_id"])
        if added:
            await actions.add_role(int(payload["guild_id"]), user_id, rr.role_id)
            app.audit(int(payload["guild_id"]), user_id, "reaction_role_add",
                      details=f"{rr.emoji_raw} -> rol {rr.role_id}")
        else:
            await actions.remove_role(int(payload["guild_id"]), user_id, rr.role_id)
            app.audit(int(payload["guild_id"]), user_id, "reaction_role_remove",
                      details=f"{rr.emoji_raw} -> rol {rr.role_id}")
