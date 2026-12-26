"""Roles auto-asignables (`!iam` / `!uniam`).

Solo roles de la lista blanca del servidor (`self_roles`). El chequeo
de jerarquía bot>rol se repite en el adaptador al ejecutar.
"""
from __future__ import annotations

import logging
import re

from .base import Module

log = logging.getLogger("bot.modules.roles")

_ROLE_MENTION_RE = re.compile(r"<@&(\d+)>")


class RolesModule(Module):
    name = "roles"

    def register(self, app) -> None:
        self.command(app, "roles", self._list,
                     description="Lista roles auto-asignables")
        self.command(app, "iam", self._iam, aliases=("unirme",),
                     usage="iam <rol|@rol|id>", description="Recibe un rol de la lista")
        self.command(app, "uniam", self._uniam,
                     usage="uniam <rol|@rol|id>", description="Quita un rol de la lista")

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
