"""Proveedores concretos. Todos traducen a/desde ChatRequest/Response
y reportan errores como ProviderError tipados (retryable o no)."""
from __future__ import annotations

import time

from ..config import ProviderConfig
from ..errors import ProviderError, ProviderUnavailable
from ..core.chunking import estimate_tokens
from .provider import (ChatRequest, ChatResponse, HealthStatus,
                       ModelCapabilities)
from .transport import Transport, UrllibTransport, retryable_status


class _Base:
    def __init__(self, cfg: ProviderConfig, transport: Transport | None = None):
        self.cfg = cfg
        self.name = cfg.name
        self.transport = transport or UrllibTransport()
        self.capabilities = self._capabilities()

    def _capabilities(self) -> ModelCapabilities:
        # Default conservador por tipo; la config puede declarar lo exacto.
        if self.cfg.type == "ollama":
            base = ModelCapabilities.from_tier("small")
            base = ModelCapabilities(context_tokens=8192, max_output_tokens=384, tier="small")
        elif self.cfg.type == "openai-compat":
            base = ModelCapabilities(context_tokens=8192, max_output_tokens=512, tier="small")
        else:
            base = ModelCapabilities.from_tier("tiny")
        caps = base.with_overrides(self.cfg.context_tokens,
                                   self.cfg.max_output_tokens, self.cfg.tier)
        return ModelCapabilities(
            context_tokens=caps.context_tokens,
            max_output_tokens=caps.max_output_tokens,
            tier=caps.tier,
            supports_json_mode=self.cfg.supports_json_mode
            or base.supports_json_mode)

    def _headers(self) -> dict:
        key = self.cfg.api_key()
        return {"Authorization": f"Bearer {key}"} if key else {}

    @staticmethod
    def _check(result, provider: str, what: str) -> dict:
        if result.status >= 400:
            msg = ""
            try:
                msg = str(result.body.get("error", {}).get("message", ""))[:200]
            except AttributeError:
                pass
            raise ProviderError(
                f"{provider}: HTTP {result.status} en {what} {msg}".strip(),
                status=result.status,
                retryable=retryable_status(result.status),
                provider=provider)
        return result.body

    @staticmethod
    def _latency(t0: float) -> float:
        return (time.monotonic() - t0) * 1000.0


class OllamaProvider(_Base):
    async def chat(self, request: ChatRequest) -> ChatResponse:
        t0 = time.monotonic()
        payload = {
            "model": self.cfg.model or "llama3.2:3b",
            "messages": [{"role": m.role, "content": m.content}
                         for m in request.messages],
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_output_tokens,
                "num_ctx": self.capabilities.context_tokens,
            },
        }
        result = await self.transport.post_json(
            f"{self.cfg.base_url}/api/chat", payload, self._headers(),
            timeout=self.cfg.timeout_seconds)
        body = self._check(result, self.name, "/api/chat")
        text = str(body.get("message", {}).get("content", "")).strip()
        if not text:
            raise ProviderError(f"{self.name}: respuesta vacía", retryable=True,
                                provider=self.name)
        return ChatResponse(
            text=text, provider=self.name,
            input_tokens_est=sum(estimate_tokens(m.content) for m in request.messages),
            output_tokens_est=estimate_tokens(text),
            latency_ms=self._latency(t0))

    async def health(self) -> HealthStatus:
        t0 = time.monotonic()
        try:
            result = await self.transport.get_json(
                f"{self.cfg.base_url}/api/tags", self._headers(), timeout=3.0)
            self._check(result, self.name, "/api/tags")
            return HealthStatus(True, "Ollama responde", self._latency(t0))
        except ProviderError as exc:
            return HealthStatus(False, str(exc)[:160], self._latency(t0))

    async def discover_context_tokens(self) -> int | None:
        """Best-effort: /api/show puede informar el contexto del modelo.
        Si falla o no trae el dato, se conserva el valor conservador."""
        try:
            result = await self.transport.post_json(
                f"{self.cfg.base_url}/api/show",
                {"name": self.cfg.model}, self._headers(), timeout=3.0)
            info = (result.body or {}).get("model_info") or {}
            for key, val in info.items():
                if "context_length" in str(key) and isinstance(val, (int, float)) and val > 0:
                    return int(val)
        except Exception:
            pass
        return None


class OpenAICompatProvider(_Base):
    """LM Studio, llama.cpp server, vLLM, OpenAI, Groq, OpenRouter…"""

    async def chat(self, request: ChatRequest) -> ChatResponse:
        t0 = time.monotonic()
        payload: dict = {
            "model": self.cfg.model,
            "messages": [{"role": m.role, "content": m.content}
                         for m in request.messages],
            "max_tokens": request.max_output_tokens,
            "temperature": request.temperature,
            "stream": False,
        }
        if self.capabilities.supports_json_mode:
            payload["response_format"] = {"type": "json_object"}
        result = await self.transport.post_json(
            f"{self.cfg.base_url}/chat/completions", payload, self._headers(),
            timeout=self.cfg.timeout_seconds)
        body = self._check(result, self.name, "/chat/completions")
        try:
            text = str(body["choices"][0]["message"]["content"]).strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name}: formato de respuesta inesperado",
                                retryable=True, provider=self.name) from exc
        if not text:
            raise ProviderError(f"{self.name}: respuesta vacía", retryable=True,
                                provider=self.name)
        usage = body.get("usage") or {}
        return ChatResponse(
            text=text, provider=self.name,
            input_tokens_est=int(usage.get("prompt_tokens") or
                                 sum(estimate_tokens(m.content) for m in request.messages)),
            output_tokens_est=int(usage.get("completion_tokens") or estimate_tokens(text)),
            latency_ms=self._latency(t0))

    async def health(self) -> HealthStatus:
        t0 = time.monotonic()
        try:
            result = await self.transport.get_json(
                f"{self.cfg.base_url}/models", self._headers(), timeout=3.0)
            self._check(result, self.name, "/models")
            return HealthStatus(True, "Endpoint OpenAI-compatible responde",
                                self._latency(t0))
        except ProviderError as exc:
            return HealthStatus(False, str(exc)[:160], self._latency(t0))


class NullProvider(_Base):
    """Sin IA: siempre 'no disponible'. Cierra la cadena degradando
    al fallback determinista, nunca lanzando al usuario un traceback."""
    is_null = True
    def __init__(self, name: str = "none"):
        # ProviderConfig mínimo, sin tocar disco/red
        super().__init__(ProviderConfig(name=name, type="none"))

    async def chat(self, request: ChatRequest) -> ChatResponse:
        raise ProviderUnavailable("IA desactivada (proveedor none)", provider=self.name)

    async def health(self) -> HealthStatus:
        return HealthStatus(False, "IA desactivada (proveedor none)")


class MockProvider(_Base):
    """Respuestas deterministas: demos sin red y tests del pipeline."""
    def _capabilities(self) -> ModelCapabilities:
        base = ModelCapabilities.from_tier(self.cfg.tier or "small")
        return base.with_overrides(self.cfg.context_tokens,
                                   self.cfg.max_output_tokens, self.cfg.tier)

    async def chat(self, request: ChatRequest) -> ChatResponse:
        last_user = next((m.content for m in reversed(request.messages)
                          if m.role == "user"), "")
        text = f"[mock:{self.cfg.model or 'mock'}] Recibí: {last_user[:120]}"
        return ChatResponse(
            text=text, provider=self.name,
            input_tokens_est=sum(estimate_tokens(m.content) for m in request.messages),
            output_tokens_est=estimate_tokens(text))

    async def health(self) -> HealthStatus:
        return HealthStatus(True, "mock (offline)")


def build_provider(cfg: ProviderConfig, transport: Transport | None = None):
    if cfg.type == "ollama":
        return OllamaProvider(cfg, transport)
    if cfg.type == "openai-compat":
        return OpenAICompatProvider(cfg, transport)
    if cfg.type == "mock":
        return MockProvider(cfg, transport)
    return NullProvider(cfg.name)
