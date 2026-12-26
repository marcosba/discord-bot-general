"""Normalización y clasificación heurística (determinista, sin ML).

Su trabajo NO es "entender" al usuario como lo haría un modelo, sino
enrutar y priorizar barato: detectar intención probable, idioma,
entidades (URLs, código, menciones) y limpiar el texto antes de gastar
un solo token de IA. Las reglas son explícitas y testeables.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum

_MENTION_RE = re.compile(r"<@[!&]?\d+>")
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_CODEBLOCK_RE = re.compile(r"```")
_ZW_RE = re.compile(r"[\u200b-\u200f\ufeff]")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def normalize(text: str) -> str:
    """Unicode NFC, sin caracteres invisibles ni dobles espacios.

    Conserva saltos de línea y bloques de código: son señal útil.
    """
    text = unicodedata.normalize("NFC", text or "")
    text = _ZW_RE.sub("", text)
    lines = [_MULTI_SPACE_RE.sub(" ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def strip_mentions(text: str) -> str:
    return _MULTI_SPACE_RE.sub(" ", _MENTION_RE.sub(" ", text)).strip()


class Intent(str, Enum):
    CHAT = "chat"
    QUESTION = "question"
    SUMMARIZE = "summarize"
    EXPLAIN = "explain"
    TRANSLATE = "translate"
    HELP = "help"
    GREETING = "greeting"


_ES_STOP = {"que", "de", "la", "el", "en", "y", "los", "del", "las", "una",
            "hola", "gracias", "porque", "esto", "como", "cuando", "donde"}
_EN_STOP = {"the", "is", "and", "of", "to", "what", "how", "when", "this",
            "please", "thanks", "why", "where"}
_ES_QUE = {"qué", "cómo", "cuándo", "dónde", "cuál", "cuáles", "quién", "quiénes", "por qué"}
_EN_QUE = {"what", "how", "when", "where", "which", "who", "why"}


def detect_language(text: str) -> str:
    """'es' | 'en' | 'unknown' por palabras señal. Barato y suficiente
    para elegir plantilla de respuesta; nunca bloquea nada."""
    words = re.findall(r"[a-záéíóúñ]+", text.lower())
    if not words:
        return "unknown"
    es = sum(w in _ES_STOP for w in words)
    en = sum(w in _EN_STOP for w in words)
    if "¿" in text or "¡" in text:
        es += 2
    if es == en:
        return "unknown"
    return "es" if es > en else "en"


@dataclass(frozen=True)
class Entities:
    urls: tuple[str, ...] = ()
    has_code_block: bool = False
    mention_count: int = 0
    char_len: int = 0


def extract_entities(text: str) -> Entities:
    return Entities(
        urls=tuple(_URL_RE.findall(text))[:5],
        has_code_block=bool(_CODEBLOCK_RE.search(text)),
        mention_count=len(_MENTION_RE.findall(text)),
        char_len=len(text),
    )


# Prioridad: primero las intenciones "de acción sobre texto" (resumir,
# traducir, explicar), después pregunta/ayuda/saludo, al final chat.
_RULES: tuple[tuple[Intent, re.Pattern], ...] = (
    (Intent.SUMMARIZE, re.compile(r"\b(resum|resumen|summar|condensa|acorta)\w*\b", re.I)),
    (Intent.TRANSLATE, re.compile(r"\b(traduc|translate|traduce)\w*\b", re.I)),
    (Intent.EXPLAIN, re.compile(r"\b(explic|explai|qué significa|que significa|meaning of)\b", re.I)),
    (Intent.HELP, re.compile(r"\b(ayuda|help|qué podés|que podes|qué sabés hacer|comandos)\b", re.I)),
    (Intent.GREETING, re.compile(r"^\s*(hola|buenas|hey|hello|hi)\b", re.I)),
)


@dataclass(frozen=True)
class Classification:
    intent: Intent
    language: str
    entities: Entities
    normalized: str
    is_question: bool = False
    # Prioridad para la poda de contexto: el mensaje actual siempre
    # es lo más importante; una pregunta con código también pesa.
    priority: int = 3  # 1=alta … 5=baja (solo para orden de poda)


def classify(raw_text: str, *, mentions_bot: bool = False) -> Classification:
    normalized = normalize(strip_mentions(raw_text))
    low = normalized.lower()
    entities = extract_entities(normalized)
    first_word = (re.findall(r"[a-záéíóúñ¿?]+", low) or [""])[0]
    is_question = ("?" in normalized or "¿" in normalized
                   or first_word.strip("¿") in _ES_QUE
                   or first_word in _EN_QUE)

    intent = Intent.CHAT
    for candidate, pattern in _RULES:
        if pattern.search(normalized):
            intent = candidate
            break
    if intent is Intent.CHAT and is_question:
        intent = Intent.QUESTION

    priority = 3
    if entities.has_code_block or is_question:
        priority = 2
    if intent in {Intent.SUMMARIZE, Intent.EXPLAIN, Intent.TRANSLATE} or mentions_bot:
        priority = 1

    return Classification(
        intent=intent,
        language=detect_language(normalized),
        entities=entities,
        normalized=normalized,
        is_question=is_question,
        priority=priority,
    )
