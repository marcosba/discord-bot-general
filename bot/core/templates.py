"""Textos de cara al usuario (es/en). Los fallbacks deterministas de IA
viven acá: si todos los proveedores fallan, el bot habla con estas
plantillas en vez de quedarse mudo o explotar."""
from __future__ import annotations

_T: dict[str, dict[str, str]] = {
    "es": {
        "ai_disabled": "💬 La IA está desactivada en este servidor. "
                       "Sigo funcionando con comandos: escribí `!help`.",
        "ai_unavailable": "⚠️ Ahora mismo no puedo usar la IA (proveedor no disponible). "
                          "Los comandos siguen funcionando: `!help`. Probá de nuevo en un rato.",
        "ai_quota": "🚦 Alcanzaste el límite de uso de IA (presupuesto de tokens). "
                    "Los comandos normales no se ven afectados.",
        "status_title": "🤖 Estado del bot",
        "status_uptime": "Tiempo activo",
        "status_ai": "IA",
        "status_ai_off": "desactivada (modo determinista completo)",
        "status_ai_on": "activada",
        "status_providers": "Proveedores configurados",
        "status_modules": "Módulos activos",
        "status_db": "Base de datos",
        "help_header": "Comandos disponibles",
        "help_footer": "Tip: `!help <comando>` muestra el detalle de uno.",
        "no_permission": "🚫 No tenés permiso para usar ese comando.",
        "cooldown": "⏳ Esperá {s:.0f}s antes de volver a usarlo.",
        "unknown_command": "❓ No conozco ese comando. Probá `!help`.",
        "extractive_header": "(Resumen automático sin IA — extracto de las primeras ideas)",
    },
    "en": {
        "ai_disabled": "💬 AI is disabled on this server. "
                       "Commands still work: try `!help`.",
        "ai_unavailable": "⚠️ AI is currently unavailable (provider down). "
                          "Commands still work: `!help`. Please retry later.",
        "ai_quota": "🚦 AI usage limit reached (token budget). "
                    "Regular commands are unaffected.",
        "status_title": "🤖 Bot status",
        "status_uptime": "Uptime",
        "status_ai": "AI",
        "status_ai_off": "disabled (full deterministic mode)",
        "status_ai_on": "enabled",
        "status_providers": "Configured providers",
        "status_modules": "Active modules",
        "status_db": "Database",
        "help_header": "Available commands",
        "help_footer": "Tip: `!help <command>` shows details for one.",
        "no_permission": "🚫 You don't have permission to use that command.",
        "cooldown": "⏳ Wait {s:.0f}s before using that again.",
        "unknown_command": "❓ Unknown command. Try `!help`.",
        "extractive_header": "(Automatic summary without AI — extract of the leading ideas)",
    },
}


def t(key: str, lang: str = "es", **kw) -> str:
    lang = lang if lang in _T else "es"
    text = _T[lang].get(key) or _T["es"].get(key) or key
    return text.format(**kw) if kw else text


# FAQ mínima y determinista: responde sin IA preguntas frecuentes.
_FAQ: tuple[tuple[str, str], ...] = (
    ("hola|buenas|hello|hey", "¡Hola! 👋 Escribí `!help` para ver qué puedo hacer."),
    ("como|qué|que|how|what", "Puedo moderar, asignar roles, avisar, recordar y —si la IA "
                              "está activada— responder preguntas con `!chat`. `!help` lo detalla."),
    ("gracias|thank", "¡De nada! 😊"),
    ("quien eres|quién eres|who are you|tu nombre", "Soy un bot modular de Discord: "
                                                   "funciono completo sin IA y la uso solo como apoyo."),
)

import re as _re  # al final para no ensuciar la lectura de arriba

_FAQ_RE = [( _re.compile(p, _re.I), a) for p, a in _FAQ]


def faq_answer(text: str) -> str | None:
    for rx, answer in _FAQ_RE:
        if rx.search(text):
            return answer
    return None
