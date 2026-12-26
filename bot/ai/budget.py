"""Presupuesto de tokens de ENTRADA y SALIDA.

Reglas (deterministas, sin depender del modelo):
- Estimación ~3 car./token (conservadora para español).
- La reserva de salida sale del nivel del modelo y se capa con el
  máximo global de config. Se impone en la API (`max_tokens`).
- Margen de seguridad 10% del contexto.
- Poda por prioridad: primero lo más viejo del historial; el mensaje
  actual y el núcleo del system prompt se conservan.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..core.chunking import estimate_tokens
from .provider import ChatMessage, ModelCapabilities

SAFETY_MARGIN_RATIO = 0.10
CHARS_PER_TOKEN = 3.0


@dataclass(frozen=True)
class AssembledPrompt:
    messages: tuple[ChatMessage, ...]
    input_tokens_est: int
    output_tokens_cap: int
    dropped_history: int = 0
    truncated: bool = False


def output_cap(caps: ModelCapabilities, global_cap: int | None) -> int:
    cap = caps.output_reserve
    if global_cap:
        cap = min(cap, global_cap)
    return max(32, min(cap, caps.max_output_tokens))


def assemble(system_prompt: str, history: list[ChatMessage], current: ChatMessage,
             caps: ModelCapabilities, global_output_cap: int | None = None,
             *, history_msg_chars: int | None = None) -> AssembledPrompt:
    out_cap = output_cap(caps, global_output_cap)
    margin = int(caps.context_tokens * SAFETY_MARGIN_RATIO)
    budget = max(64, caps.context_tokens - out_cap - margin)
    hist_char_cap = history_msg_chars or caps.history_msg_chars

    system_msg = ChatMessage("system", system_prompt)
    used = estimate_tokens(system_prompt)
    current_cost = estimate_tokens(current.content)
    # El mensaje actual tiene prioridad absoluta: si él solo no entra,
    # se trunca (conservando el inicio, que suele traer la pregunta).
    truncated = False
    current_content = current.content
    remaining = budget - used
    if current_cost > remaining:
        keep_chars = max(64, int(remaining * CHARS_PER_TOKEN))
        current_content = current.content[:keep_chars].rstrip() + "…"
        truncated = True
        current_cost = estimate_tokens(current_content)

    # Historial: de lo más NUEVO a lo viejo, truncando mensajes viejos.
    kept_reversed: list[ChatMessage] = []
    room = budget - used - current_cost
    for msg in reversed(history):
        content = msg.content
        if len(content) > hist_char_cap:
            content = content[:hist_char_cap].rstrip() + "…"
        cost = estimate_tokens(content)
        if cost > room:
            continue  # lo más viejo queda fuera primero
        kept_reversed.append(ChatMessage(msg.role, content))
        room -= cost
    kept = list(reversed(kept_reversed))
    dropped = len(history) - len(kept)

    messages = tuple([system_msg, *kept, ChatMessage("user", current_content)])
    total = sum(estimate_tokens(m.content) for m in messages)
    return AssembledPrompt(messages=messages, input_tokens_est=total,
                           output_tokens_cap=out_cap, dropped_history=dropped,
                           truncated=truncated)
