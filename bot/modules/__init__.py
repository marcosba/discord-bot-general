"""Registro de módulos activables por configuración.

El núcleo no conoce esta lista: `app.build_context` pide cargar por
nombre y un nombre desconocido es error de configuración (falla al
arrancar, no en producción a mitad de camino).
"""
from __future__ import annotations

from ..errors import ConfigError
from .ai_chat import AIChatModule
from .audit import AuditModule
from .base import Module
from .core_admin import CoreAdminModule
from .moderation import ModerationModule
from .roles import RolesModule
from .tickets import TicketsModule
from .utility import ReminderScheduler, UtilityModule
from .welcome import WelcomeModule

ALL_MODULES: dict[str, type[Module]] = {
    "core_admin": CoreAdminModule,
    "moderation": ModerationModule,
    "roles": RolesModule,
    "utility": UtilityModule,
    "welcome": WelcomeModule,
    "audit": AuditModule,
    "ai_chat": AIChatModule,
    "tickets": TicketsModule,
}

__all__ = ["ALL_MODULES", "Module", "ReminderScheduler", "load_modules"]


def load_modules(app) -> list[str]:
    loaded: list[str] = []
    for name in app.config.modules:
        cls = ALL_MODULES.get(name)
        if cls is None:
            raise ConfigError(
                f"Módulo desconocido en config: {name!r}. "
                f"Disponibles: {', '.join(sorted(ALL_MODULES))}")
        cls().register(app)
        loaded.append(name)
    app.modules = loaded
    return loaded
