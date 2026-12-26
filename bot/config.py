"""Configuración: TOML (stdlib) + overrides por entorno.

Secretos (token, claves de API) solo por entorno y nunca registrados:
`redact()` se usa al imprimir config en logs/doctor.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigError


def redact(value: str | None) -> str:
    if not value:
        return "<vacío>"
    if len(value) <= 4:
        return "****"
    return value[:2] + "…****" + f"({len(value)} car.)"


@dataclass(frozen=True)
class DiscordConfig:
    token: str = ""
    prefix: str = "!"
    slash_commands: bool = False  # activar en config.toml; requiere scope applications.commands
    ignore_other_bots: bool = True

    def __repr__(self) -> str:  # nunca filtrar el token
        return f"DiscordConfig(token={redact(self.token)!r}, prefix={self.prefix!r}, …)"


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    type: str = "none"  # ollama | openai-compat | mock | none
    base_url: str = ""
    model: str = ""
    api_key_env: str = ""  # nombre de la env var con la clave (no la clave)
    timeout_seconds: float = 20.0
    # Capacidades declaradas (opcional): contexto/salida/nivel
    context_tokens: int | None = None
    max_output_tokens: int | None = None
    tier: str | None = None  # tiny|small|medium|large
    supports_json_mode: bool = False

    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "") if self.api_key_env else ""


@dataclass(frozen=True)
class AIConfig:
    enabled: bool = False
    overall_timeout_seconds: float = 60.0
    max_retries_per_provider: int = 1
    daily_token_budget_per_user: int = 200_000
    daily_token_budget_per_guild: int = 2_000_000
    user_cooldown_seconds: float = 3.0
    history_messages_per_channel: int = 10
    providers: tuple[ProviderConfig, ...] = ()

    def __repr__(self) -> str:
        return (f"AIConfig(enabled={self.enabled}, providers="
                f"{[p.name for p in self.providers]!r}, …)")


@dataclass(frozen=True)
class AppConfig:
    discord: DiscordConfig = field(default_factory=DiscordConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    database_path: str = "data/bot.db"
    owner_ids: tuple[int, ...] = ()
    language: str = "es"  # es | en
    modules: tuple[str, ...] = (
        "core_admin", "moderation", "roles", "utility",
        "welcome", "audit", "ai_chat", "tickets",
    )
    log_level: str = "INFO"
    source_path: str = ""  # ruta del TOML cargado (para doctor)

    def guild_prefix_default(self) -> str:
        return self.discord.prefix


# ---------------------------------------------------------------------------
def _providers(raw: list[dict]) -> tuple[ProviderConfig, ...]:
    out = []
    for i, p in enumerate(raw or []):
        try:
            out.append(ProviderConfig(
                name=str(p.get("name") or f"provider-{i}"),
                type=str(p.get("type", "none")).lower(),
                base_url=str(p.get("base_url", "")).rstrip("/"),
                model=str(p.get("model", "")),
                api_key_env=str(p.get("api_key_env", "")),
                timeout_seconds=float(p.get("timeout_seconds", 20.0)),
                context_tokens=p.get("context_tokens"),
                max_output_tokens=p.get("max_output_tokens"),
                tier=(str(p["tier"]).lower() if p.get("tier") else None),
                supports_json_mode=bool(p.get("supports_json_mode", False)),
            ))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"Proveedor inválido en la posición {i}: {exc}") from exc
    return tuple(out)


def validate(cfg: AppConfig) -> None:
    """Validación determinista: fallar al arrancar, no a mitad de un chat."""
    p = cfg.discord.prefix
    if not (1 <= len(p) <= 3) or any(c.isspace() for c in p):
        raise ConfigError(f"Prefijo inválido: {p!r} (1-3 car., sin espacios)")
    if cfg.ai.overall_timeout_seconds <= 0:
        raise ConfigError("ai.overall_timeout_seconds debe ser > 0")
    if cfg.ai.daily_token_budget_per_user < 0 or cfg.ai.daily_token_budget_per_guild < 0:
        raise ConfigError("Los presupuestos diarios de tokens no pueden ser negativos")
    seen = set()
    for prov in cfg.ai.providers:
        if prov.name in seen:
            raise ConfigError(f"Proveedor duplicado: {prov.name!r}")
        seen.add(prov.name)
        if prov.type not in {"ollama", "openai-compat", "mock", "none"}:
            raise ConfigError(f"Proveedor {prov.name!r}: tipo desconocido {prov.type!r}")
        if prov.type in {"ollama", "openai-compat"} and not prov.base_url:
            raise ConfigError(f"Proveedor {prov.name!r}: falta base_url")
        if prov.type == "openai-compat" and not prov.model:
            raise ConfigError(f"Proveedor {prov.name!r}: falta model")
        if prov.timeout_seconds <= 0:
            raise ConfigError(f"Proveedor {prov.name!r}: timeout_seconds debe ser > 0")
        if prov.tier is not None and prov.tier not in {"tiny", "small", "medium", "large"}:
            raise ConfigError(f"Proveedor {prov.name!r}: tier inválido {prov.tier!r}")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "si", "sí"}


def load_config(path: str | Path | None = None) -> AppConfig:
    """Lee TOML si existe; si no, defaults + entorno. DISCORD_TOKEN manda."""
    raw: dict = {}
    source = ""
    if path:
        source = str(path)
        try:
            with open(path, "rb") as fh:
                raw = tomllib.load(fh)
        except FileNotFoundError as exc:
            raise ConfigError(f"No existe el archivo de configuración: {path}") from exc
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"TOML inválido en {path}: {exc}") from exc

    d = raw.get("discord", {})
    a = raw.get("ai", {})
    # Overrides por entorno (Render/PaaS sin config.toml): BOT_* manda sobre el TOML.
    cfg = AppConfig(
        discord=DiscordConfig(
            token=os.environ.get("DISCORD_TOKEN", str(d.get("token", ""))),
            prefix=os.environ.get("BOT_PREFIX", str(d.get("prefix", "!"))),
            slash_commands=_env_bool("BOT_SLASH_COMMANDS",
                                     bool(d.get("slash_commands", False))),
            ignore_other_bots=bool(d.get("ignore_other_bots", True)),
        ),
        ai=AIConfig(
            enabled=_env_bool("BOT_AI_ENABLED", bool(a.get("enabled", False))),
            overall_timeout_seconds=float(a.get("overall_timeout_seconds", 60.0)),
            max_retries_per_provider=int(a.get("max_retries_per_provider", 1)),
            daily_token_budget_per_user=int(a.get("daily_token_budget_per_user", 200_000)),
            daily_token_budget_per_guild=int(a.get("daily_token_budget_per_guild", 2_000_000)),
            user_cooldown_seconds=float(a.get("user_cooldown_seconds", 3.0)),
            history_messages_per_channel=int(a.get("history_messages_per_channel", 10)),
            providers=_providers(a.get("providers", [])),
        ),
        database_path=os.environ.get(
            "BOT_DATABASE_PATH", str(raw.get("database_path", "data/bot.db"))),
        owner_ids=tuple(int(x) for x in raw.get("owner_ids", [])),
        language=os.environ.get("BOT_LANGUAGE", str(raw.get("language", "es"))).lower(),
        modules=tuple(raw.get("modules", AppConfig().modules)),
        log_level=os.environ.get("BOT_LOG_LEVEL", str(raw.get("log_level", "INFO"))).upper(),
        source_path=source,
    )
    validate(cfg)
    return cfg


def default_config_path() -> Path:
    env = os.environ.get("BOT_CONFIG")
    if env:
        return Path(env)
    if Path("config.toml").exists():
        return Path("config.toml")
    # Render Secret Files: /etc/secrets/<nombre> (ver docs/RENDER.md)
    return Path("/etc/secrets/config.toml")
