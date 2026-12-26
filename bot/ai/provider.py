"""Interfaz agnóstica de proveedor de IA + capacidades del modelo.

Nada aquí conoce HTTP ni formatos de API: cada proveedor traduce.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

TIER_ORDER = {"tiny": 0, "small": 1, "medium": 2, "large": 3}

# Defaults conservadores por nivel: (contexto, salida máx.)
TIER_DEFAULTS: dict[str, tuple[int, int]] = {
    "tiny": (4096, 256),
    "small": (8192, 512),
    "medium": (32768, 1024),
    "large": (128000, 2048),
}
# Salida reservada al armar el prompt, por nivel (≤ max del nivel)
TIER_OUTPUT_RESERVE: dict[str, int] = {
    "tiny": 192, "small": 384, "medium": 768, "large": 1536,
}
# Largo máximo de un mensaje viejo del historial, por nivel (caracteres)
TIER_HISTORY_MSG_CHARS: dict[str, int] = {
    "tiny": 300, "small": 600, "medium": 1200, "large": 3000,
}
# Palabras máx. de salida enunciadas en el prompt, por nivel
TIER_MAX_WORDS: dict[str, int] = {
    "tiny": 120, "small": 300, "medium": 600, "large": 1200,
}


@dataclass(frozen=True)
class ModelCapabilities:
    context_tokens: int = 4096
    max_output_tokens: int = 256
    tier: str = "tiny"
    supports_json_mode: bool = False

    @classmethod
    def from_tier(cls, tier: str) -> "ModelCapabilities":
        tier = tier if tier in TIER_DEFAULTS else "tiny"
        ctx, out = TIER_DEFAULTS[tier]
        return cls(context_tokens=ctx, max_output_tokens=out, tier=tier)

    def with_overrides(self, context_tokens: int | None, max_output_tokens: int | None,
                       tier: str | None) -> "ModelCapabilities":
        ctx = context_tokens or self.context_tokens
        out = max_output_tokens or self.max_output_tokens
        t = tier or self.tier
        # Un contexto explícito manda sobre el tier; el tier solo ajusta si
        # no hubo override de contexto. Salida nunca supera el contexto.
        out = min(out, max(64, ctx // 4)) if (context_tokens or max_output_tokens) else out
        return ModelCapabilities(context_tokens=ctx, max_output_tokens=out,
                                 tier=t, supports_json_mode=self.supports_json_mode)

    @property
    def output_reserve(self) -> int:
        return min(self.max_output_tokens, TIER_OUTPUT_RESERVE.get(self.tier, 192))

    @property
    def history_msg_chars(self) -> int:
        return TIER_HISTORY_MSG_CHARS.get(self.tier, 300)

    @property
    def max_words(self) -> int:
        return TIER_MAX_WORDS.get(self.tier, 120)


@dataclass(frozen=True)
class ChatMessage:
    role: str  # system|user|assistant
    content: str


@dataclass(frozen=True)
class ChatRequest:
    messages: tuple[ChatMessage, ...]
    max_output_tokens: int
    temperature: float = 0.4
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ChatResponse:
    text: str
    provider: str = ""
    input_tokens_est: int = 0
    output_tokens_est: int = 0
    latency_ms: float = 0.0


@dataclass(frozen=True)
class HealthStatus:
    ok: bool
    detail: str = ""
    latency_ms: float = 0.0


@runtime_checkable
class AIProvider(Protocol):
    name: str
    capabilities: ModelCapabilities

    async def chat(self, request: ChatRequest) -> ChatResponse: ...
    async def health(self) -> HealthStatus: ...
