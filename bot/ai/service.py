"""AIService: orquesta clasificación → presupuesto → cadena → saneamiento.

Garantías:
- Cuotas y cooldowns deterministas se chequean ANTES de llamar (en BD/memoria).
- Si todo falla, devuelve un fallback determinista (nunca excepción al usuario).
- Toda salida pasa por `sanitize_model_output` con el tope del modelo.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..config import AIConfig
from ..core import formatting
from ..core.chunking import estimate_tokens
from ..core.classifier import Classification
from ..core.cooldowns import Cooldowns
from ..core.templates import faq_answer, t
from ..errors import QuotaExceeded
from ..storage.repositories import AiUsage
from .budget import assemble
from .chain import ChainConfig, ProviderChain
from .prompts import build_system_prompt, build_user_content
from .provider import ChatMessage, ChatRequest


@dataclass
class AIReply:
    text: str
    provider: str = ""
    source: str = "ai"  # ai | faq | extractive | template
    input_tokens_est: int = 0
    output_tokens_est: int = 0


@dataclass
class ChannelHistory:
    messages: list[ChatMessage] = field(default_factory=list)

    def add(self, role: str, content: str, *, max_messages: int,
            max_chars: int = 50_000) -> None:
        self.messages.append(ChatMessage(role, content[:2000]))
        # Acotar memoria: primero por cantidad, después por caracteres totales
        while len(self.messages) > max_messages:
            self.messages.pop(0)
        total = sum(len(m.content) for m in self.messages)
        while total > max_chars and len(self.messages) > 1:
            total -= len(self.messages.pop(0).content)


def extractive_summary(text: str, *, max_sentences: int = 3,
                       max_chars: int = 900) -> str:
    """Resumen determinista sin IA: primeras oraciones + las que contienen
    palabras clave frecuentes. Suficiente como red de seguridad offline."""
    import re
    from collections import Counter

    cleaned = " ".join((text or "").split())
    if not cleaned:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", cleaned) if s.strip()]
    if len(sentences) <= max_sentences:
        return formatting.clip_to_sentences(cleaned, max_chars)
    words = [w for w in re.findall(r"[a-záéíóúñ]{4,}", cleaned.lower())]
    common = {w for w, _ in Counter(words).most_common(8)}
    scored = []
    for i, s in enumerate(sentences):
        score = sum(1 for w in re.findall(r"[a-záéíóúñ]{4,}", s.lower()) if w in common)
        if i < 2:
            score += 2  # sesgo a la introducción
        scored.append((score, i, s))
    chosen = sorted(sorted(scored, reverse=True)[:max_sentences], key=lambda x: x[1])
    return formatting.clip_to_sentences(" ".join(s for _, _, s in chosen), max_chars)


class AIService:
    def __init__(self, config: AIConfig, chain: ProviderChain | None,
                 *, usage: AiUsage | None = None, language: str = "es",
                 global_output_cap: int | None = None, clock=time.monotonic):
        self.cfg = config
        self.chain = chain
        self.usage = usage
        self.language = language
        self.global_output_cap = global_output_cap
        self._clock = clock
        self.cooldowns = Cooldowns(clock=clock)
        self._history: dict[int, ChannelHistory] = {}
        self.last_degradation: str = ""

    # -- historial ----------------------------------------------------------
    def history_for(self, channel_id: int) -> ChannelHistory:
        return self._history.setdefault(channel_id, ChannelHistory())

    def remember(self, channel_id: int, role: str, content: str) -> None:
        self.history_for(channel_id).add(
            role, content, max_messages=max(1, self.cfg.history_messages_per_channel))

    # -- cuotas (deterministas, antes de gastar) -----------------------------
    def _check_quota(self, guild_id: int | None, user_id: int) -> None:
        if self.usage is None or not self.cfg.enabled:
            return
        if self.cfg.daily_token_budget_per_user > 0 and \
                self.usage.user_today(user_id) >= self.cfg.daily_token_budget_per_user:
            raise QuotaExceeded("user")
        if guild_id is not None and self.cfg.daily_token_budget_per_guild > 0 and \
                self.usage.guild_today(guild_id) >= self.cfg.daily_token_budget_per_guild:
            raise QuotaExceeded("guild")

    def _degraded(self, classification: Classification, text: str,
                  target_text: str | None, reason: str) -> AIReply:
        self.last_degradation = reason
        lang = classification.language if classification.language != "unknown" \
            else self.language
        if classification.intent.value == "summarize" or classification.intent.value == "explain":
            source_text = target_text or text
            summary = extractive_summary(source_text)
            if summary:
                return AIReply(f"{t('extractive_header', lang)}\n{summary}",
                               source="extractive")
        faq = faq_answer(text)
        if faq:
            return AIReply(faq, source="faq")
        if not self.cfg.enabled:
            return AIReply(t("ai_disabled", lang), source="template")
        return AIReply(t("ai_unavailable", lang), source="template")

    # -- respuesta principal --------------------------------------------------
    async def reply(self, *, guild_id: int | None, channel_id: int, user_id: int,
                    classification: Classification, guild_name: str = "",
                    target_text: str | None = None) -> AIReply:
        text = classification.normalized
        # Cooldown por usuario (determinista, sin IA)
        if self.cfg.enabled and self.cfg.user_cooldown_seconds > 0:
            self.cooldowns.check(f"ai:{user_id}", self.cfg.user_cooldown_seconds)

        if not self.cfg.enabled or self.chain is None or not self.chain.providers:
            return self._degraded(classification, text, target_text, "ia desactivada")

        try:
            self._check_quota(guild_id, user_id)
        except QuotaExceeded:
            raise

        user_content = build_user_content(
            classification.intent.value, text, target_text=target_text)
        history = list(self.history_for(channel_id).messages)

        def make_request(caps):
            system = build_system_prompt(
                caps, guild_name=guild_name,
                language=classification.language
                if classification.language != "unknown" else self.language)
            assembled = assemble(system, history,
                                 ChatMessage("user", user_content), caps,
                                 self.global_output_cap)
            return ChatRequest(messages=assembled.messages,
                               max_output_tokens=assembled.output_tokens_cap,
                               temperature=0.4,
                               metadata={"input_est": assembled.input_tokens_est})

        result = await self.chain.chat(make_request)
        if result.response is None:
            detail = "; ".join(a.detail for a in result.attempts if a.detail)[:300]
            return self._degraded(classification, text, target_text,
                                  f"sin respuesta de proveedores: {detail}")

        resp = result.response
        # Tope de salida según el modelo que respondió (código, no prompt)
        prov_caps = next((p.capabilities for p in self.chain.providers
                          if p.name == resp.provider), None)
        max_chars = (prov_caps.max_output_tokens * 3) if prov_caps else 1500
        clean = formatting.sanitize_model_output(resp.text, max_chars=max_chars)
        if not clean:
            return self._degraded(classification, text, target_text,
                                  "salida vacía tras saneo")

        in_est = resp.input_tokens_est or estimate_tokens(user_content)
        out_est = estimate_tokens(clean)
        if self.usage is not None:
            self.usage.record(guild_id, user_id, in_est, out_est, resp.provider)
        self.remember(channel_id, "user", user_content)
        self.remember(channel_id, "assistant", clean)
        return AIReply(text=clean, provider=resp.provider, source="ai",
                       input_tokens_est=in_est, output_tokens_est=out_est)
