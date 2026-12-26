"""Punto de entrada: cableado, arranque y modo --doctor.

Uso:
  python -m bot                 # arranca (requiere DISCORD_TOKEN)
  python -m bot --doctor        # valida config/BD/módulos/IA sin conectar
  python -m bot --config ruta.toml
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import os
import sys

from .ai.chain import ChainConfig, ProviderChain
from .ai.provider import ModelCapabilities
from .ai.providers import NullProvider, OllamaProvider, build_provider
from .ai.service import AIService
from .config import AppConfig, default_config_path, load_config
from .context import BotContext, build_repositories
from .errors import BotError, ConfigError
from .logging_setup import setup_logging
from .modules import load_modules
from .storage.database import Database

log = logging.getLogger("bot.app")


def load_dotenv(path: str = ".env") -> None:
    """Carga KEY=VAL simple de ./.env si existe (sin pisar el entorno real).

    Formato mínimo a propósito: sin comillas elaboradas ni expansión.
    El .env real está en .gitignore; ver .env.example.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
    except (FileNotFoundError, OSError):
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def build_chain(config: AppConfig) -> ProviderChain:
    if config.ai.enabled:
        providers = [build_provider(p) for p in config.ai.providers]
        if not any(getattr(p, "is_null", False) for p in providers):
            providers.append(NullProvider())  # cierre degradable de la cadena
    else:
        providers = [NullProvider()]
    return ProviderChain(providers, ChainConfig(
        overall_timeout_seconds=config.ai.overall_timeout_seconds,
        max_retries_per_provider=config.ai.max_retries_per_provider))


def build_context(config: AppConfig) -> BotContext:
    db = Database(config.database_path)
    (settings, warnings, reminders, usage, audit_repo,
     reaction_roles, tickets, polls) = build_repositories(db)
    app = BotContext(config=config, db=db, settings=settings, warnings=warnings,
                     reminders=reminders, usage=usage, audit_repo=audit_repo,
                     reaction_roles=reaction_roles, tickets=tickets, polls=polls)
    chain = build_chain(config)
    app.ai = AIService(config.ai, chain, usage=usage, language=config.language)
    load_modules(app)
    return app


async def discover_ollama_contexts(app: BotContext, timeout: float = 5.0) -> None:
    """Afinar capacidades con /api/show cuando es posible (best-effort)."""
    if app.ai is None or app.ai.chain is None:
        return
    for prov in app.ai.chain.providers:
        if isinstance(prov, OllamaProvider) and prov.cfg.context_tokens is None:
            try:
                found = await asyncio.wait_for(
                    prov.discover_context_tokens(), timeout=timeout)
            except Exception:
                found = None
            if found:
                caps = prov.capabilities
                prov.capabilities = dataclasses.replace(
                    caps, context_tokens=int(found))
                log.info("Proveedor %s: contexto descubierto %s (antes %s)",
                         prov.name, found, caps.context_tokens)


def format_doctor(app: BotContext) -> tuple[str, bool]:
    cfg = app.config
    lines: list[str] = []
    ok = True
    lines.append("== discord-bot-general · doctor ==")
    lines.append(f"Config: {cfg.source_path or '(defaults + entorno)'}")
    lines.append(f"Prefijo global: {cfg.discord.prefix!r} · Idioma: {cfg.language}")
    lines.append(f"DB: {app.db.health()}")
    if not app.db.health().get("ok"):
        ok = False
    lines.append(f"Módulos: {', '.join(app.modules) or 'NINGUNO'}")
    lines.append(f"Dueños (owner_ids): {cfg.owner_ids or '—'}")
    if cfg.discord.token:
        lines.append("Token de Discord: presente ✅ (nunca se imprime)")
    else:
        lines.append("Token de Discord: AUSENTE ⚠️ (doctor sigue; para correr falta DISCORD_TOKEN)")
    if cfg.ai.enabled:
        lines.append(f"IA: activada · plazo global {cfg.ai.overall_timeout_seconds}s · "
                     f"reintentos/proveedor {cfg.ai.max_retries_per_provider}")
        for p in app.ai.chain.providers:
            c: ModelCapabilities = p.capabilities
            lines.append(f"  - {p.name}: ctx={c.context_tokens} "
                         f"salida_máx={c.max_output_tokens} nivel={c.tier} "
                         f"json={c.supports_json_mode}")
    else:
        lines.append("IA: desactivada → modo determinista completo (válido)")
    return "\n".join(lines), ok


async def run_doctor(app: BotContext) -> int:
    text, ok = format_doctor(app)
    print(text)
    if app.config.ai.enabled and app.ai is not None and app.ai.chain is not None:
        print("Salud de proveedores (timeout corto):")
        for p in app.ai.chain.providers:
            if getattr(p, "is_null", False):
                print(f"  - {p.name}: (null) cierre de cadena")
                continue
            try:
                health = await asyncio.wait_for(p.health(), timeout=4.0)
                print(f"  - {p.name}: {'✅' if health.ok else '⚠️'} {health.detail} "
                      f"({health.latency_ms:.0f} ms)")
            except Exception as exc:
                print(f"  - {p.name}: ⚠️ {exc} (el bot degradará a fallback)")
    print("Doctor:", "OK" if ok else "REVISAR (ver arriba)")
    return 0 if ok else 1


async def run_bot(app: BotContext) -> None:
    from .discord_adapter.client import create_client  # import perezoso: el núcleo no necesita discord.py

    # PaaS con puerto (Render Web Service inyecta PORT): salud mínima.
    # En un Background Worker no hay PORT y no se levanta nada.
    port = os.environ.get("PORT", "").strip()
    if port.isdigit():
        try:
            from .health import start_health_server

            def _status() -> dict:
                return {
                    "uptime_s": int(app.uptime_seconds()),
                    "ai_enabled": bool(app.config.ai.enabled),
                    "db_ok": bool(app.db.health().get("ok")),
                }

            start_health_server(int(port), _status)
        except Exception:
            log.exception("No pude levantar el servidor de salud en PORT=%s", port)

    await discover_ollama_contexts(app)
    client = create_client(app)
    try:
        await client.start(app.config.discord.token)
    finally:
        if client._scheduler_task:
            client._scheduler_task.cancel()
        app.db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="discord-bot-general",
                                     description="Bot modular de Discord (determinista + IA opcional)")
    parser.add_argument("--config", default=None,
                        help="Ruta al config.toml (default: $BOT_CONFIG o ./config.toml si existe)")
    parser.add_argument("--doctor", action="store_true",
                        help="Valida configuración, BD, módulos y proveedores; no conecta a Discord")
    args = parser.parse_args(argv)

    load_dotenv()
    cfg_path = args.config
    if cfg_path is None and default_config_path().exists():
        cfg_path = str(default_config_path())
    try:
        config = load_config(cfg_path)
    except BotError as exc:
        print(f"Error de configuración: {exc}", file=sys.stderr)
        return 2
    setup_logging(config.log_level)

    try:
        app = build_context(config)
    except (BotError, OSError) as exc:
        print(f"No se pudo inicializar el bot: {exc}", file=sys.stderr)
        return 2

    if args.doctor:
        code = asyncio.run(_doctor_then_close(app))
        return code

    if not config.discord.token:
        print("Falta el token de Discord: definí DISCORD_TOKEN en el entorno "
              "(ver .env.example) o ejecutá `python -m bot --doctor`.",
              file=sys.stderr)
        app.db.close()
        return 2
    try:
        asyncio.run(run_bot(app))
    except KeyboardInterrupt:
        log.info("Corte por teclado; cerrando.")
    return 0


async def _doctor_then_close(app: BotContext) -> int:
    try:
        return await run_doctor(app)
    finally:
        app.db.close()


if __name__ == "__main__":
    raise SystemExit(main())
