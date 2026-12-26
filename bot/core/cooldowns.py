"""Rate-limiting fijo por clave (usuario, comando, canal...).

En memoria: reiniciar el proceso resetea los cooldowns, aceptable para
anti-spam de comandos. Las cuotas de IA sí persisten (SQLite).
"""
from __future__ import annotations

import time
from collections import deque

from ..errors import CooldownActive


class Cooldowns:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._last: dict[str, float] = {}
        self._events: dict[str, deque[float]] = {}

    def check(self, key: str, cooldown_seconds: float) -> None:
        if cooldown_seconds <= 0:
            return
        now = self._clock()
        last = self._last.get(key, float("-inf"))
        remaining = cooldown_seconds - (now - last)
        if remaining > 0:
            raise CooldownActive(remaining, scope=key)
        self._last[key] = now

    def check_and_record_window(self, key: str, limit: int, window_seconds: float) -> bool:
        """Sliding window: True si está dentro del límite (y registra)."""
        now = self._clock()
        dq = self._events.setdefault(key, deque())
        while dq and now - dq[0] > window_seconds:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True

    def reset(self, key: str) -> None:
        self._last.pop(key, None)
        self._events.pop(key, None)
