"""Transporte HTTP con la stdlib (`urllib` en threads).

Sin dependencias nuevas: discord.py ya trae su stack async para
Discord; para los proveedores basta un POST JSON con timeout duro.
El protocolo es inyectable → los tests usan un transporte falso.
"""
from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from ..errors import ProviderError


@dataclass(frozen=True)
class HttpResult:
    status: int
    body: dict
    headers: dict


class Transport(Protocol):
    async def post_json(self, url: str, payload: dict, headers: dict,
                        timeout: float) -> HttpResult: ...
    async def get_json(self, url: str, headers: dict,
                       timeout: float) -> HttpResult: ...


def _request(method: str, url: str, payload: dict | None, headers: dict,
             timeout: float) -> HttpResult:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        if v:
            req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (URL de config)
            raw = resp.read().decode("utf-8", errors="replace")
            return HttpResult(resp.status, _loads(raw), dict(resp.headers.items()))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        hdrs = dict(exc.headers.items()) if exc.headers else {}
        return HttpResult(exc.code, _loads(raw), hdrs)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"Error de red/tiempo de espera: {exc}",
                            retryable=True) from exc


def _loads(raw: str) -> dict:
    try:
        parsed = json.loads(raw) if raw.strip() else {}
        return parsed if isinstance(parsed, dict) else {"_raw": parsed}
    except json.JSONDecodeError:
        return {"_raw": raw}


class UrllibTransport:
    async def post_json(self, url, payload, headers, timeout) -> HttpResult:
        return await asyncio.to_thread(_request, "POST", url, payload, headers, timeout)

    async def get_json(self, url, headers, timeout=5.0) -> HttpResult:
        return await asyncio.to_thread(_request, "GET", url, None, headers, timeout)


def retryable_status(status: int) -> bool:
    return status == 429 or 500 <= status <= 599


def retry_after_seconds(headers: dict, default: float = 1.0) -> float:
    raw = (headers or {}).get("Retry-After") or (headers or {}).get("retry-after")
    try:
        return min(30.0, max(0.0, float(raw))) if raw else default
    except (TypeError, ValueError):
        return default
