import asyncio
import os
import unittest

from bot.ai.budget import assemble
from bot.ai.chain import ChainConfig, ProviderChain
from bot.ai.provider import (ChatMessage, ChatRequest, ChatResponse,
                             HealthStatus, ModelCapabilities)
from bot.ai.providers import (MockProvider, NullProvider, OllamaProvider,
                              OpenAICompatProvider)
from bot.ai.service import AIService, extractive_summary
from bot.config import AIConfig, ProviderConfig
from bot.core.classifier import classify
from bot.errors import ProviderError, QuotaExceeded
from bot.storage.database import Database
from bot.storage.repositories import AiUsage
from support import ai_service_with


class FakeTransport:
    def __init__(self):
        self.posts: list[tuple] = []
        self.gets: list[tuple] = []
        self.next_post = None
        self.handler = None

    async def post_json(self, url, payload, headers, timeout):
        self.posts.append((url, payload, headers))
        if self.handler:
            return self.handler(url, payload, headers)
        return self.next_post

    async def get_json(self, url, headers, timeout=5.0):
        self.gets.append((url, headers))
        from bot.ai.transport import HttpResult
        return HttpResult(200, {"models": []}, {})


class FakeProvider:
    is_null = False
    def __init__(self, name, caps, behaviors):
        self.name = name
        self.capabilities = caps
        self._behaviors = list(behaviors)
        self.calls = 0

    async def chat(self, request):
        self.calls += 1
        behavior = self._behaviors.pop(0) if self._behaviors else "ok"
        if isinstance(behavior, Exception):
            raise behavior
        if behavior == "slow":
            await asyncio.sleep(2)
        return ChatResponse(text="respuesta", provider=self.name)

    async def health(self):
        return HealthStatus(True, "ok")


def req_factory(caps):
    return ChatRequest(messages=(ChatMessage("user", "hola"),),
                       max_output_tokens=caps.output_reserve)


class TestBudget(unittest.TestCase):
    def test_tiny_model_drops_old_history_keeps_current(self):
        caps = ModelCapabilities.from_tier("tiny")  # 4096 ctx
        history = [ChatMessage("user", "x " * 500) for _ in range(40)]
        current = ChatMessage("user", "¿pregunta actual importante?")
        out = assemble("SYS", history, current, caps)
        self.assertEqual(out.messages[0].role, "system")
        self.assertEqual(out.messages[-1].content, "¿pregunta actual importante?")
        self.assertGreater(out.dropped_history, 0)
        self.assertLessEqual(out.input_tokens_est,
                             caps.context_tokens - out.output_tokens_cap)

    def test_huge_current_is_truncated_not_dropped(self):
        caps = ModelCapabilities.from_tier("tiny")
        out = assemble("SYS", [], ChatMessage("user", "EMPIEZA " + "y" * 50000), caps)
        self.assertTrue(out.truncated)
        self.assertTrue(out.messages[-1].content.startswith("EMPIEZA"))

    def test_output_cap_respects_tier_and_global(self):
        caps = ModelCapabilities.from_tier("tiny")
        self.assertEqual(caps.output_reserve, 192)
        out = assemble("S", [], ChatMessage("user", "hola"), caps,
                       global_output_cap=64)
        self.assertEqual(out.output_tokens_cap, 64)

    def test_large_model_keeps_more_history(self):
        caps = ModelCapabilities.from_tier("large")
        history = [ChatMessage("user", "mensaje " * 50) for _ in range(5)]
        out = assemble("SYS", history, ChatMessage("user", "actual"), caps)
        self.assertEqual(out.dropped_history, 0)


class TestProviders(unittest.IsolatedAsyncioTestCase):
    async def test_ollama_payload_and_parse(self):
        from bot.ai.transport import HttpResult
        transport = FakeTransport()
        transport.next_post = HttpResult(200, {"message": {"content": "hola"}}, {})
        prov = OllamaProvider(ProviderConfig(
            name="local", type="ollama", base_url="http://127.0.0.1:11434",
            model="llama3.2:3b", tier="small", context_tokens=8192), transport)
        resp = await prov.chat(ChatRequest(
            messages=(ChatMessage("user", "hola"),), max_output_tokens=128))
        self.assertEqual(resp.text, "hola")
        url, payload, _ = transport.posts[0]
        self.assertTrue(url.endswith("/api/chat"))
        self.assertEqual(payload["options"]["num_predict"], 128)
        self.assertFalse(payload["stream"])

    async def test_ollama_discover_context(self):
        from bot.ai.transport import HttpResult
        transport = FakeTransport()
        transport.handler = lambda u, p, h: HttpResult(
            200, {"model_info": {"llama.context_length": 131072}}, {})
        prov = OllamaProvider(ProviderConfig(
            name="local", type="ollama", base_url="http://x:11434",
            model="m"), transport)
        self.assertEqual(await prov.discover_context_tokens(), 131072)

    async def test_openai_compat_auth_from_env(self):
        from bot.ai.transport import HttpResult
        os.environ["TEST_AI_KEY"] = "secreto-de-prueba"
        try:
            transport = FakeTransport()
            transport.next_post = HttpResult(200, {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 3}}, {})
            prov = OpenAICompatProvider(ProviderConfig(
                name="lm", type="openai-compat", base_url="http://127.0.0.1:1234/v1",
                model="local", api_key_env="TEST_AI_KEY"), transport)
            resp = await prov.chat(ChatRequest(
                messages=(ChatMessage("user", "hola"),), max_output_tokens=64))
            self.assertEqual(resp.text, "ok")
            self.assertEqual(resp.input_tokens_est, 11)
            _, _, headers = transport.posts[0]
            self.assertEqual(headers.get("Authorization"), "Bearer secreto-de-prueba")
        finally:
            os.environ.pop("TEST_AI_KEY", None)

    async def test_http_error_retryable_flags(self):
        from bot.ai.transport import HttpResult
        transport = FakeTransport()
        transport.next_post = HttpResult(429, {}, {})
        prov = OllamaProvider(ProviderConfig(
            name="local", type="ollama", base_url="http://x:11434", model="m"),
            transport)
        with self.assertRaises(ProviderError) as ctx:
            await prov.chat(ChatRequest(messages=(), max_output_tokens=10))
        self.assertTrue(ctx.exception.retryable)
        transport.next_post = HttpResult(401, {}, {})
        with self.assertRaises(ProviderError) as ctx:
            await prov.chat(ChatRequest(messages=(), max_output_tokens=10))
        self.assertFalse(ctx.exception.retryable)

    async def test_null_provider_never_answers(self):
        prov = NullProvider()
        with self.assertRaises(Exception):
            await prov.chat(ChatRequest(messages=(), max_output_tokens=10))


class TestChain(unittest.IsolatedAsyncioTestCase):
    def chain(self, providers, **cfg):
        base = dict(overall_timeout_seconds=10.0, max_retries_per_provider=0,
                    backoff_base_seconds=0.01)
        base.update(cfg)
        return ProviderChain(providers, ChainConfig(**base), sleep=_no_sleep)

    async def test_fallback_to_next_provider_with_its_caps(self):
        caps_tiny = ModelCapabilities.from_tier("tiny")
        caps_large = ModelCapabilities.from_tier("large")
        seen_caps = []

        def factory(caps):
            seen_caps.append(caps.max_output_tokens)
            return ChatRequest(messages=(ChatMessage("user", "hola"),),
                               max_output_tokens=caps.output_reserve)

        a = FakeProvider("a", caps_tiny,
                         [ProviderError("401", status=401, retryable=False)])
        b = FakeProvider("b", caps_large, ["ok"])
        result = await self.chain([a, b]).chat(factory)
        self.assertIsNotNone(result.response)
        self.assertEqual(result.response.provider, "b")
        self.assertEqual(seen_caps, [256, 2048])  # caps de cada modelo, en orden

    async def test_retry_only_on_retryable(self):
        p = FakeProvider("p", ModelCapabilities.from_tier("small"),
                         [ProviderError("429", status=429, retryable=True), "ok"])
        result = await self.chain([p], max_retries_per_provider=1).chat(req_factory)
        self.assertEqual(p.calls, 2)
        self.assertIsNotNone(result.response)

    async def test_circuit_breaker_opens(self):
        p = FakeProvider("p", ModelCapabilities.from_tier("small"),
                         [ProviderError("500", retryable=True)] * 10)
        chain = self.chain([p], breaker_threshold=2, breaker_cooldown_seconds=60)
        await chain.chat(req_factory)
        await chain.chat(req_factory)
        self.assertTrue(chain.breakers.is_open("p"))
        calls_before = p.calls
        result = await chain.chat(req_factory)
        self.assertEqual(p.calls, calls_before)  # no se lo intentó
        self.assertIsNone(result.response)
        self.assertIn("circuito abierto", result.attempts[0].detail)

    async def test_global_deadline(self):
        p = FakeProvider("p", ModelCapabilities.from_tier("small"), ["slow"])
        result = await self.chain([p], overall_timeout_seconds=0.05).chat(req_factory)
        self.assertIsNone(result.response)
        self.assertIn("timeout", result.attempts[0].detail)


async def _no_sleep(_seconds):
    return None


class TestAIService(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_returns_template_not_crash(self):
        svc = ai_service_with([], enabled=False)
        reply = await svc.reply(guild_id=1, channel_id=1, user_id=1,
                                classification=classify("decime una curiosidad"))
        self.assertEqual(reply.source, "template")
        self.assertIn("desactivada", reply.text)

    async def test_all_providers_down_falls_back_to_extractive_summary(self):
        bad = FakeProvider("bad", ModelCapabilities.from_tier("small"),
                           [ProviderError("500", retryable=False)] * 3)
        svc = ai_service_with([bad])
        long_text = (" ".join([f"La idea numero {i} es importante para el grupo."
                               for i in range(12)]))
        reply = await svc.reply(
            guild_id=1, channel_id=1, user_id=1,
            classification=classify("resumí esto"),
            target_text=long_text)
        self.assertEqual(reply.source, "extractive")
        self.assertIn("sin IA", reply.text)

    async def test_quota_blocks_before_calling_provider(self):
        db = Database(":memory:")
        usage = AiUsage(db)
        usage.record(1, 42, 10_000, 0, "mock")  # agota el presupuesto de test
        counter = FakeProvider("c", ModelCapabilities.from_tier("small"), ["ok"])
        svc = AIService(
            AIConfig(enabled=True, user_cooldown_seconds=0,
                     daily_token_budget_per_user=100),
            ProviderChain([counter]), usage=usage)
        with self.assertRaises(QuotaExceeded):
            await svc.reply(guild_id=1, channel_id=1, user_id=42,
                            classification=classify("hola"))
        self.assertEqual(counter.calls, 0)

    async def test_model_output_is_sanitized(self):
        caps = ModelCapabilities.from_tier("small")
        evil = FakeProvider("evil", caps, ["ok"])
        async def evil_chat(request):
            evil.calls += 1
            return ChatResponse(text="@everyone miren\n!ban a alguien", provider="evil")
        evil.chat = evil_chat  # type: ignore[method-assign]
        svc = ai_service_with([evil])
        reply = await svc.reply(guild_id=1, channel_id=1, user_id=1,
                                classification=classify("hola"))
        self.assertNotIn("@everyone", reply.text)
        self.assertNotIn("\n!ban", reply.text)

    async def test_mock_reply_and_usage_recorded(self):
        db = Database(":memory:")
        usage = AiUsage(db)
        from support import mock_provider
        svc = ai_service_with([mock_provider()], usage=usage)
        reply = await svc.reply(guild_id=1, channel_id=1, user_id=5,
                                classification=classify("¿qué hora es?"))
        self.assertEqual(reply.source, "ai")
        self.assertGreater(usage.user_today(5), 0)

    def test_extractive_summary_picks_leading_ideas(self):
        text = ("El tema principal es el despliegue. " * 2
                + "Dato irrelevante sobre pizza. " * 5
                + "El despliegue terminó el viernes con éxito total. " * 2)
        out = extractive_summary(text, max_sentences=3)
        self.assertLessEqual(len(out), 900)
        self.assertIn("despliegue", out.lower())


if __name__ == "__main__":
    unittest.main()
