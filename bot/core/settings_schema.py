"""Esquema de configuración por servidor: lista blanca tipada.

`!set` solo acepta estas claves, con coerción/validación en código.
Agregar una opción nueva = una línea acá (sin tocar el router).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SettingSpec:
    kind: str  # str|int|bool|int_list|str_list|enum
    default: object
    description: str
    choices: tuple[str, ...] = ()

    def coerce(self, raw: str):
        raw = raw.strip()
        if self.kind == "str":
            return raw[:500]
        if self.kind == "int":
            return int(raw)  # ValueError si no parsea
        if self.kind == "bool":
            if raw.lower() in {"true", "si", "sí", "yes", "on", "1"}:
                return True
            if raw.lower() in {"false", "no", "off", "0"}:
                return False
            raise ValueError("valor booleano inválido (true/false)")
        if self.kind == "int_list":
            vals = []
            for part in raw.replace(";", ",").split(","):
                part = part.strip()
                if part:
                    vals.append(int(part))
            return vals[:50]
        if self.kind == "str_list":
            return [p.strip()[:60] for p in raw.replace(";", ",").split(",") if p.strip()][:50]
        if self.kind == "enum":
            v = raw.lower()
            if v not in self.choices:
                raise ValueError(f"valores válidos: {', '.join(self.choices)}")
            return v
        raise ValueError(f"tipo de configuración desconocido: {self.kind}")


GUILD_SETTING_SCHEMA: dict[str, SettingSpec] = {
    "welcome_channel_id": SettingSpec("int", 0, "Canal de bienvenida (ID)"),
    "welcome_message": SettingSpec("str", "", "Texto de bienvenida; {user} = @usuario"),
    "goodbye_message": SettingSpec("str", "", "Texto de despedida; {user} = @usuario"),
    "log_channel_id": SettingSpec("int", 0, "Canal de registro/auditoría (ID)"),
    "prefix": SettingSpec("str", "", "Prefijo alternativo (1-3 caracteres)"),
    "self_roles": SettingSpec("int_list", [], "IDs de roles asignables con !iam"),
    "autorole_id": SettingSpec("int", 0, "Rol automático al entrar (ID, 0 = ninguno)"),
    "banned_words": SettingSpec("str_list", [], "Palabras prohibidas (automod), separadas por coma"),
    "automod_enabled": SettingSpec("bool", True, "Activar automoderación determinista"),
    "automod_action": SettingSpec("enum", "delete_warn",
                                  "Acción del automod", ("delete_warn", "delete", "warn")),
    "ai_channel_id": SettingSpec("int", 0,
                                  "Canal donde la IA responde sin mención (ID, 0 = ninguno)"),
    "ticket_category_id": SettingSpec("int", 0,
                                      "Categoría para canales de tickets (ID, 0 = sin categoría)"),
}


def validate_value(key: str, spec: SettingSpec, value) -> None:
    if key == "prefix" and value and (len(str(value)) > 3 or any(c.isspace() for c in str(value))):
        raise ValueError("El prefijo debe tener 1-3 caracteres y sin espacios")
