"""Saneamiento de textos.

Dos mundos:
- Texto del MODELO (no confiable): recortar, neutralizar menciones
  masivas y falsos comandos. La IA genera texto, jamás acciones.
- Texto de USUARIO citado por el bot: escapar para que no rompa el
  formato ni mencione gente por accidente.
"""
from __future__ import annotations

import re

_MASS_MENTION_RE = re.compile(r"@(everyone|here)\b", re.I)
_ROLE_MENTION_RE = re.compile(r"<@&\d+>")
_USER_MENTION_RE = re.compile(r"<@[!]?(\d+)>")
# Líneas que parecen comandos ejecutables de este bot
_FAKE_COMMAND_RE = re.compile(r"^(\s*)(!)(ban|kick|unban|timeout|clear|warn|set|unset)\b", re.M | re.I)
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def neutralize_mass_mentions(text: str) -> str:
    text = _MASS_MENTION_RE.sub(lambda m: "@\u200b" + m.group(1), text)
    text = _ROLE_MENTION_RE.sub("[rol]", text)
    return text


def neutralize_fake_commands(text: str) -> str:
    return _FAKE_COMMAND_RE.sub(
        lambda m: f"{m.group(1)}!\u200b{m.group(3)}", text)


def clip_to_sentences(text: str, max_chars: int) -> str:
    """Recorta a max_chars en el último borde de oración posible."""
    if len(text) <= max_chars:
        return text.strip()
    head = text[:max_chars]
    parts = list(_SENTENCE_END.finditer(head))
    if parts and parts[-1].start() >= max_chars // 2:
        return head[: parts[-1].start() + 1].strip()
    # Sin borde de oración usable: cortar en palabra, con elipsis
    cut = head.rfind(" ")
    return (head[:cut].strip() if cut > max_chars // 2 else head.strip()) + "…"


def sanitize_model_output(text: str, max_chars: int) -> str:
    """Pipeline obligatorio de TODA salida de IA antes de enviarla."""
    text = text.strip().strip('"') if text.strip().startswith('"') else text.strip()
    text = neutralize_fake_commands(text)
    text = neutralize_mass_mentions(text)
    return clip_to_sentences(text, max_chars)


def escape_user_text(text: str, limit: int = 500) -> str:
    """Escapa texto de usuario para citarlo (resumen, auditoría, ecos)."""
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    text = neutralize_mass_mentions(text)
    text = text.replace("\\", "\\\\").replace("`", "\\`")
    text = _USER_MENTION_RE.sub(r"@\1", text)
    return text


def first_mention_id(content: str) -> int | None:
    m = _USER_MENTION_RE.search(content)
    return int(m.group(1)) if m else None


_DURATION_PART = re.compile(r"(\d+)\s*(s|m|h|d|seg|min|hora|horas|dia|día|dias|días)?", re.I)
_UNIT_SECONDS = {"s": 1, "seg": 1, "m": 60, "min": 60, "h": 3600, "hora": 3600,
                 "horas": 3600, "d": 86400, "dia": 86400, "día": 86400,
                 "dias": 86400, "días": 86400}


def parse_duration_seconds(text: str) -> int | None:
    """'10m', '1h30m', '2d', '45' (=minutos). None si no parsea."""
    text = (text or "").strip().lower()
    if not text:
        return None
    if text.isdigit():
        return int(text) * 60
    total, pos, found = 0, 0, False
    for m in _DURATION_PART.finditer(text):
        if m.start() != pos and text[pos:m.start()].strip():
            return None
        unit = (m.group(2) or "m").lower()
        total += int(m.group(1)) * _UNIT_SECONDS[unit]
        pos = m.end()
        found = True
    if not found or text[pos:].strip():
        return None
    return total


def format_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m" if seconds % 3600 else f"{seconds // 3600}h"
    return f"{seconds // 86400}d"
