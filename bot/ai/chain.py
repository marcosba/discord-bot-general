"""Cadena de proveedores: fallback ordenado + reintentos acotados +
circuit-breaker por proveedor + plazo global.

El llamador pasa una *fábrica* de request que recibe las capacidades
del proveedor que se va a intentar: así cada modelo recibe un prompt
presupuestado para ÉL, no uno genérico (clave con modelos tiny).
"""
from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..errors import ProviderError, ProviderUnavailable
from .provider import ChatRequest, ChatResponse, ModelCapabilities


@dataclass
class _Breaker:
    failures: int = 0
    opened_until: float = 0.0


class CircuitBreakers:
    def __init__(self, threshold: int = 3, cooldown_seconds: float = 60.0,
                 clock=time.monotonic):
        self.threshold = threshold
        self.cooldown = cooldown_seconds
        self.clock = clock
        self._states: dict[str, _Breaker] = {}

    def allow(self, name: str) -> bool:
        st = self._states.get(name)
        return st is None or self.clock() >= st.opened_until

    def record_success(self, name: str) -> None:
        self._states.pop(name, None)

    def record_failure(self, name: str) -> None:
        st = self._states.setdefault(name, _Breaker())
        st.failures += 1
        if st.failures >= self.threshold:
            st.opened_until = self.clock() + self.cooldown
            st.failures = 0

    def is_open(self, name: str) -> bool:
        return not self.allow(name)


@dataclass
class ChainConfig:
    overall_timeout_seconds: float = 60.0
    max_retries_per_provider: int = 1
    backoff_base_seconds: float = 0.5
    breaker_threshold: int = 3
    breaker_cooldown_seconds: float = 60.0


@dataclass
class AttemptLog:
    provider: str
    ok: bool
    detail: str = ""
    elapsed_ms: float = 0.0


@dataclass
class ChainResult:
    response: ChatResponse | None
    attempts: list[AttemptLog] = field(default_factory=list)


class ProviderChain:
    def __init__(self, providers: list, config: ChainConfig | None = None,
                 *, sleep=asyncio.sleep, rng: random.Random | None = None):
        self.providers = list(providers)
        self.cfg = config or ChainConfig()
        self.breakers = CircuitBreakers(self.cfg.breaker_threshold,
                                        self.cfg.breaker_cooldown_seconds)
        self._sleep = sleep
        self._rng = rng or random.Random()

    @property
    def names(self) -> list[str]:
        return [p.name for p in self.providers]

    async def chat(self, make_request: Callable[[ModelCapabilities], ChatRequest],
                   *, deadline_seconds: float | None = None) -> ChainResult:
        overall = deadline_seconds or self.cfg.overall_timeout_seconds
        deadline = time.monotonic() + overall
        result = ChainResult(response=None)

        for provider in self.providers:
            if getattr(provider, "is_null", False):
                continue  # el Null nunca "responde": es el cierre silencioso
            if not self.breakers.allow(provider.name):
                result.attempts.append(AttemptLog(provider.name, False, "circuito abierto"))
                continue
            for attempt in range(self.cfg.max_retries_per_provider + 1):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    result.attempts.append(
                        AttemptLog(provider.name, False, "plazo global agotado"))
                    return result
                request = make_request(provider.capabilities)
                t0 = time.monotonic()
                try:
                    # El timeout por llamada nunca excede el plazo global
                    resp = await asyncio.wait_for(
                        provider.chat(request), timeout=remaining)
                    self.breakers.record_success(provider.name)
                    result.attempts.append(AttemptLog(
                        provider.name, True, "", (time.monotonic() - t0) * 1000))
                    result.response = resp
                    return result
                except asyncio.TimeoutError:
                    self.breakers.record_failure(provider.name)
                    result.attempts.append(AttemptLog(
                        provider.name, False, "timeout",
                        (time.monotonic() - t0) * 1000))
                    break  # timeout: no insistir con el mismo proveedor lento
                except ProviderUnavailable as exc:
                    result.attempts.append(AttemptLog(provider.name, False, str(exc)[:120]))
                    break
                except ProviderError as exc:
                    self.breakers.record_failure(provider.name)
                    result.attempts.append(AttemptLog(
                        provider.name, False, str(exc)[:200],
                        (time.monotonic() - t0) * 1000))
                    if exc.retryable and attempt < self.cfg.max_retries_per_provider:
                        delay = self.cfg.backoff_base_seconds * (2 ** attempt) \
                            + self._rng.uniform(0, 0.25)
                        delay = min(delay, max(0.0, deadline - time.monotonic()))
                        if delay > 0:
                            await self._sleep(delay)
                        continue
                    break  # no reintentable o sin reintentos: siguiente proveedor
        return result

