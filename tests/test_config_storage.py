import os
import tempfile
import unittest
from pathlib import Path

from bot.config import ConfigError, load_config, redact
from bot.errors import ConfigError as _CE  # mismo tipo, alias por claridad
from bot.storage.database import Database
from bot.storage.repositories import (AiUsage, AuditLog, GuildSettings,
                                      Reminders, Warnings)


class TestConfig(unittest.TestCase):
    def _write(self, text: str) -> str:
        fd, path = tempfile.mkstemp(suffix=".toml")
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        return path

    def test_defaults_without_file_and_env_token(self):
        os.environ["DISCORD_TOKEN"] = "token-secreto-de-prueba"
        try:
            cfg = load_config(None)
            self.assertEqual(cfg.discord.token, "token-secreto-de-prueba")
            self.assertNotIn("token-secreto", repr(cfg.discord))
            self.assertFalse(cfg.ai.enabled)
        finally:
            os.environ.pop("DISCORD_TOKEN", None)

    def test_loads_toml_and_env_wins_over_file(self):
        path = self._write('[discord]\nprefix = "?"\n[ai]\nenabled = true\n'
                           '[[ai.providers]]\nname="m"\ntype="mock"\nmodel="x"\n')
        os.environ["DISCORD_TOKEN"] = "desde-entorno"
        try:
            cfg = load_config(path)
            self.assertEqual(cfg.discord.prefix, "?")
            self.assertEqual(cfg.discord.token, "desde-entorno")
            self.assertTrue(cfg.ai.enabled)
            self.assertEqual(cfg.ai.providers[0].type, "mock")
        finally:
            os.environ.pop("DISCORD_TOKEN", None)

    def test_env_overrides_bot_prefix(self):
        # Overrides tipo Render (BOT_*): entorno > TOML > default
        keys = ["BOT_PREFIX", "BOT_AI_ENABLED", "BOT_DATABASE_PATH",
                "BOT_SLASH_COMMANDS", "BOT_LANGUAGE", "BOT_LOG_LEVEL"]
        saved = {k: os.environ.get(k) for k in keys}
        os.environ.update({
            "BOT_PREFIX": "?", "BOT_AI_ENABLED": "true",
            "BOT_DATABASE_PATH": "/app/data/bot.db",
            "BOT_SLASH_COMMANDS": "true", "BOT_LANGUAGE": "en",
            "BOT_LOG_LEVEL": "debug",
        })
        try:
            cfg = load_config(None)
            self.assertEqual(cfg.discord.prefix, "?")
            self.assertTrue(cfg.ai.enabled)
            self.assertEqual(cfg.database_path, "/app/data/bot.db")
            self.assertTrue(cfg.discord.slash_commands)
            self.assertEqual(cfg.language, "en")
            self.assertEqual(cfg.log_level, "DEBUG")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_invalid_prefix_rejected(self):
        path = self._write('[discord]\nprefix = "a b"\n')
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_provider_without_base_url_rejected(self):
        path = self._write('[ai]\nenabled=true\n[[ai.providers]]\n'
                           'name="x"\ntype="ollama"\nmodel="m"\n')
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_missing_file_rejected(self):
        with self.assertRaises(ConfigError):
            load_config("/no/existe/config.toml")

    def test_redact(self):
        self.assertNotIn("secreto", redact("secreto-largo"))
        self.assertEqual(redact(""), "<vacío>")

    def test_load_dotenv_no_pisa_entorno(self):
        from bot.app import load_dotenv
        fd, path = tempfile.mkstemp(suffix=".env")
        with os.fdopen(fd, "w") as fh:
            fh.write("# comentario\nTEST_DOTENV=desde-archivo\nDISCORD_TOKEN=no-pisar\n\n")
        os.environ["DISCORD_TOKEN"] = "real"
        try:
            load_dotenv(path)
            self.assertEqual(os.environ.get("TEST_DOTENV"), "desde-archivo")
            self.assertEqual(os.environ.get("DISCORD_TOKEN"), "real")
        finally:
            os.environ.pop("TEST_DOTENV", None)
            os.environ.pop("DISCORD_TOKEN", None)
            os.unlink(path)


class TestStorage(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.settings = GuildSettings(self.db)
        self.warnings = Warnings(self.db)
        self.reminders = Reminders(self.db)
        self.usage = AiUsage(self.db)
        self.audit = AuditLog(self.db)

    def test_settings_roundtrip_and_unset(self):
        self.settings.set(11, "welcome_channel_id", 777, actor_id=1)
        self.assertEqual(self.settings.get(11, {}, "welcome_channel_id"), 777)
        self.assertEqual(self.settings.get(12, {}, "welcome_channel_id", 0), 0)
        self.assertTrue(self.settings.unset(11, "welcome_channel_id"))
        self.assertFalse(self.settings.unset(11, "welcome_channel_id"))

    def test_warnings_lifecycle(self):
        self.warnings.add(11, 42, 7, "motivo uno")
        self.warnings.add(11, 42, 7, "motivo dos")
        self.assertEqual(self.warnings.count(11, 42), 2)
        items = self.warnings.list_for(11, 42)
        self.assertEqual(items[0].reason, "motivo dos")  # más reciente primero
        self.assertEqual(self.warnings.clear(11, 42), 2)
        self.assertEqual(self.warnings.count(11, 42), 0)

    def test_reminders_due_and_sent(self):
        rid = self.reminders.add(11, 22, 42, 1000.0, "estudiar")
        self.assertEqual(self.reminders.due(now=999.0), [])
        due = self.reminders.due(now=1000.0)
        self.assertEqual([r.id for r in due], [rid])
        self.reminders.mark_sent(rid)
        self.assertEqual(self.reminders.due(now=2000.0), [])

    def test_usage_sums_per_user_and_guild(self):
        self.usage.record(11, 42, 100, 50, "mock")
        self.usage.record(11, 43, 10, 10, "mock")
        self.usage.record(12, 42, 5, 5, "mock")
        self.assertEqual(self.usage.user_today(42), 160)
        self.assertEqual(self.usage.guild_today(11), 170)

    def test_audit_recent(self):
        self.audit.add(11, 7, "warn", 42, "detalle")
        rows = self.audit.recent(11)
        self.assertEqual(rows[0]["action"], "warn")

    def test_injection_attempt_is_just_data(self):
        evil = "x'); DROP TABLE warnings; --"
        self.warnings.add(11, 42, 7, evil)
        self.assertEqual(self.warnings.count(11, 42), 1)  # tabla intacta


if __name__ == "__main__":
    unittest.main()
