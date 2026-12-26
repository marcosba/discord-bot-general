"""Jerarquía de errores: distinguir lo reintentable de lo fatal es clave
para la cadena de fallback (no reintentar un 401, sí un 429/timeout)."""
from __future__ import annotations


class BotError(Exception):
    """Base de todos los errores del bot."""


class ConfigError(BotError):
    pass


class PermissionDenied(BotError):
    """Denegación determinista (código, nunca el prompt de la IA)."""
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class CooldownActive(BotError):
    def __init__(self, retry_after: float, scope: str = ""):
        super().__init__(f"Enfriamiento activo ({scope}), reintentar en {retry_after:.1f}s")
        self.retry_after = retry_after
        self.scope = scope


class ProviderError(BotError):
    """Fallo de un proveedor de IA."""
    def __init__(self, message: str, *, status: int | None = None,
                 retryable: bool = False, provider: str = ""):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.provider = provider


class ProviderUnavailable(ProviderError):
    def __init__(self, message: str, *, provider: str = ""):
        super().__init__(message, retryable=True, provider=provider)


class QuotaExceeded(BotError):
    """Presupuesto de tokens (determinista) agotado; no se llamó al modelo."""
    def __init__(self, message: str):
        super().__init__(message)
        self.reason_id = "quota"


class AIServiceUnavailable(BotError):
    """Todos los proveedores fallaron: corresponde el fallback determinista."""
