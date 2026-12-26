"""Despliegue: endpoint de salud ($PORT) y artefactos de Render/Docker."""
import json
import unittest
import urllib.request
from pathlib import Path

from bot.health import start_health_server

ROOT = Path(__file__).resolve().parent.parent


class TestHealthServer(unittest.TestCase):
    def test_health_and_root_endpoints(self):
        server, _thread = start_health_server(
            0, lambda: {"uptime_s": 42, "ai_enabled": False, "db_ok": True},
            host="127.0.0.1")
        try:
            port = server.server_address[1]
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["uptime_s"], 42)
            self.assertFalse(payload["ai_enabled"])
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/nope", timeout=5)
            self.assertEqual(ctx.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()

    def test_health_still_200_if_status_fn_breaks(self):
        def boom():
            raise RuntimeError("db caída")
        server, _thread = start_health_server(0, boom, host="127.0.0.1")
        try:
            port = server.server_address[1]
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertFalse(json.loads(resp.read().decode("utf-8"))["ok"])
        finally:
            server.shutdown()
            server.server_close()


class TestRenderArtifacts(unittest.TestCase):
    def test_render_blueprint_declares_worker_and_secrets(self):
        text = (ROOT / "render.yaml").read_text(encoding="utf-8")
        self.assertIn("type: worker", text)
        self.assertIn("runtime: docker", text)
        self.assertIn("dockerfilePath: ./Dockerfile", text)
        self.assertIn("DISCORD_TOKEN", text)
        self.assertIn("sync: false", text)  # secretos fuera del repo
        self.assertIn("BOT_DATABASE_PATH", text)
        self.assertIn("mountPath: /app/data", text)

    def test_dockerfile_runs_the_bot(self):
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn('CMD ["python", "-m", "bot"]', text)
        self.assertIn("pip install .", text)

    def test_render_guide_exists_and_warns_about_local_ai(self):
        guide = (ROOT / "docs" / "RENDER.md").read_text(encoding="utf-8")
        self.assertIn("Background Worker", guide)
        self.assertIn("/etc/secrets/config.toml", guide)
        self.assertIn("Ollama", guide)  # advierte que lo local no aplica en Render


if __name__ == "__main__":
    unittest.main()
