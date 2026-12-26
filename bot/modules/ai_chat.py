"""Chat con IA: comandos `chat/ask/summarize/explain` y respuesta al
mencionar al bot. Si la IA no está o falla, responde el fallback
determinista del AIService. Este es el ÚNICO módulo que toca la IA, y
solo para generar texto: ninguna acción nace del texto del modelo."""
from __future__ import annotations

import logging

from ..core.classifier import classify
from ..core.context import CommandContext, MessageContext
from ..core.templates import t as tpl
from ..errors import CooldownActive, QuotaExceeded
from .base import Module

log = logging.getLogger("bot.modules.ai_chat")


class AIChatModule(Module):
    name = "ai_chat"

    def register(self, app) -> None:
        self.command(app, "chat", self._cmd_chat, aliases=("ask", "ia"),
                     usage="chat <pregunta o texto>",
                     description="Pregunta a la IA (si está activada)")
        self.command(app, "summarize", self._cmd_summarize, aliases=("resumir", "resumen"),
                     usage="summarize (respondé a un mensaje o pegá el texto)",
                     description="Resume un mensaje")
        self.command(app, "explain", self._cmd_explain, aliases=("explicar",),
                     usage="explain (respondé a un mensaje o pegá el texto)",
                     description="Explica un mensaje de forma simple")
        self.hook(app, "ai_message", self._on_ai_message)

    # -- núcleo compartido -----------------------------------------------------
    async def _ask(self, ctx: CommandContext, text: str,
                   target_text: str | None) -> None:
        app = ctx.app
        lang = app.config.language
        if app.ai is None:
            await ctx.reply(tpl("ai_disabled", lang))
            return
        classification = classify(text, mentions_bot=True)
        guild_name = app.guild_names.get(int(ctx.guild_id), "") if ctx.guild_id else ""
        try:
            reply = await app.ai.reply(
                guild_id=ctx.guild_id, channel_id=ctx.channel_id,
                user_id=ctx.author.user_id, classification=classification,
                guild_name=guild_name, target_text=target_text)
        except CooldownActive as exc:
            await ctx.reply(tpl("cooldown", lang, s=exc.retry_after))
            return
        except QuotaExceeded:
            await ctx.reply(tpl("ai_quota", lang))
            return
        if reply.source != "ai":
            ctx.audit("ai_degraded", details=f"fuente={reply.source} {app.ai.last_degradation}")
            log.info("IA degradada → fallback %s (%s)", reply.source,
                     app.ai.last_degradation)
        else:
            ctx.audit("ai_reply", details=f"proveedor={reply.provider} "
                                           f"in~{reply.input_tokens_est} out~{reply.output_tokens_est}")
        await ctx.reply(reply.text)

    # -- comandos ---------------------------------------------------------------
    async def _cmd_chat(self, ctx) -> None:
        text = ctx.raw_args.strip()
        if not text:
            text = ctx.message.replied_content or ""
        if not text:
            await ctx.reply("Escribí tu pregunta: `!chat ¿...?`")
            return
        await self._ask(ctx, text, target_text=None)

    async def _cmd_summarize(self, ctx) -> None:
        target = ctx.message.replied_content or ctx.raw_args.strip()
        if not target:
            await ctx.reply("Respondé a un mensaje con `!summarize` o pegá el texto: "
                            "`!summarize <texto>`")
            return
        await self._ask(ctx, "resumí esto", target_text=target)

    async def _cmd_explain(self, ctx) -> None:
        target = ctx.message.replied_content or ctx.raw_args.strip()
        if not target:
            await ctx.reply("Respondé a un mensaje con `!explain` o pegá el texto: "
                            "`!explain <texto>`")
            return
        await self._ask(ctx, "explicá esto", target_text=target)

    # -- hook: mención / respuesta / canal de IA --------------------------------
    async def _on_ai_message(self, ctx: MessageContext) -> bool:
        await self._ask(ctx, ctx.message.content,
                        target_text=ctx.message.replied_content)
        return True
