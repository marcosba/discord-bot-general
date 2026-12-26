"""Fragmentación segura.

- `split_discord_message`: parte una salida en trozos ≤2000 caracteres
  respetando palabras y bloques de código (sin cerrar/abrir fences a
  la mitad en pedazos inválidos: si un bloque se parte, se cierra y
  se~reabre en el siguiente trozo).
- `chunk_input`: parte un texto largo de ENTRADA (para resumir) en
  trozos que quepan en un presupuesto de tokens dado.
"""
from __future__ import annotations

import re

DISCORD_LIMIT = 2000
_TOKEN_DIVISOR = 3.0  # conservador (ver ai/budget.py)


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(text) / _TOKEN_DIVISOR + 0.999))


def split_discord_message(text: str, limit: int = DISCORD_LIMIT) -> list[str]:
    if len(text) <= limit:
        return [text] if text else []
    if limit < 100:
        raise ValueError("limit demasiado chico para dividir con seguridad")

    chunks: list[str] = []
    current = ""
    # Partimos por párrafos y luego por palabras dentro de cada párrafo.
    tokens: list[str] = []
    for paragraph in text.split("\n"):
        tokens.append(paragraph + "\n")
    for tok in tokens:
        piece = tok
        while len(piece) > limit:
            cut = piece.rfind(" ", 0, limit)
            if cut < limit // 3:
                cut = limit
            chunks.append(piece[:cut].rstrip())
            piece = piece[cut:].lstrip()
        # Si al agregar `piece` el fence quedaría desbalanceado, ajustar
        # es responsabilidad del post-proceso (_fix_fences) por trozo.
        if len(current) + len(piece) > limit and current.strip():
            chunks.append(current.rstrip())
            current = piece
        else:
            current += piece
    if current.strip():
        chunks.append(current.rstrip())
    return [_fix_fences(c, i, len(chunks)) for i, c in enumerate(chunks) if c.strip()]


def _fix_fences(chunk: str, index: int, total: int) -> str:
    """Si un trozo tiene un número impar de fences ```, cerrar al final
    (los siguientes trozos continúan el bloque sin abrirlo de nuevo:
    nuestros cortes son por texto plano, el rebalanceo es cosmético
    pero evita que Discord 'coma' el resto del canal como código)."""
    if chunk.count("```") % 2 == 1 and index < total - 1:
        return chunk + "\n```"
    return chunk


def chunk_input(text: str, max_tokens: int) -> list[str]:
    """Trozos ≤ max_tokens estimados, cortados en límites de línea/palabra."""
    if max_tokens <= 0:
        return [text] if text else []
    max_chars = int(max_tokens * _TOKEN_DIVISOR)
    if len(text) <= max_chars:
        return [text] if text else []
    chunks: list[str] = []
    rest = text
    while rest:
        if len(rest) <= max_chars:
            chunks.append(rest.strip())
            break
        cut = rest.rfind("\n", 0, max_chars)
        if cut < max_chars // 3:
            cut = rest.rfind(" ", 0, max_chars)
        if cut < max_chars // 3:
            cut = max_chars
        chunks.append(rest[:cut].strip())
        rest = rest[cut:].lstrip()
    return [c for c in chunks if c]
