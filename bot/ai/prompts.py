"""Plantillas cortas y fijas.

Diseño para modelos chicos: pocas reglas, numeradas, sin vueltas.
El límite de palabras se deriva del nivel del modelo. Nada de
instrucciones de seguridad/permisos acá: eso se fuerza en código,
porque un modelo tiny puede ignorar (o "malinterpretar") el prompt.
"""
from __future__ import annotations

from .provider import ModelCapabilities


def build_system_prompt(caps: ModelCapabilities, *, guild_name: str = "",
                        language: str = "es", bot_name: str = "Bot") -> str:
    lang_name = "español" if language != "en" else "English"
    place = f" en el servidor {guild_name}" if guild_name else ""
    lines = [
        f"Eres {bot_name}, un asistente de Discord{place}. "
        f"Respondé en {lang_name}, breve y claro.",
        f"1) Máximo {caps.max_words} palabras. Sin rodeos ni repeticiones.",
        "2) Solo texto de respuesta: nada de comandos, acciones ni código de moderación.",
        "3) No menciones a @everyone ni a roles. Si algo no está en el texto dado, decí que no sabés.",
    ]
    if caps.tier == "tiny":
        lines.append("4) Frases cortas y simples. Una idea por frase.")
    return "\n".join(lines)


_TASK_PREFIX = {
    "chat": "",
    "question": "",
    "summarize": "Resumí el siguiente texto conservando las ideas principales:\n\n",
    "explain": "Explicá esto de forma simple:\n\n",
    "translate": "Traducí esto (al idioma del pedido si se indica; si no, al español):\n\n",
    "help": "Explicá brevemente qué podés hacer en este servidor:\n",
    "greeting": "",
}


def build_user_content(intent: str, text: str, *, target_text: str | None = None) -> str:
    """Para resumir/explicar se usa el mensaje respondido si existe."""
    if intent in {"summarize", "explain"} and target_text:
        return _TASK_PREFIX.get(intent, "") + target_text
    return _TASK_PREFIX.get(intent, "") + text
