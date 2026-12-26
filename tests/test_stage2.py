"""Etapa 2: slash (vía Engine.invoke_command), roles por reacción,
tickets, polls persistentes y migración de esquema v1→v2."""
import sqlite3
import tempfile
import unittest

from bot.core.engine import Engine
from bot.core.models import IncomingMessage
from bot.modules.roles import emoji_key
from bot.storage.database import Database
from bot.storage.repositories import GuildSettings
from support import (FakeActions, MOCK_PROVIDER_CFG, admin, make_app, member)


def msg(mid=1, content="!ping", author=None, guild_id=11, channel_id=22, **kw):
    return IncomingMessage(
        message_id=mid, guild_id=guild_id, channel_id=channel_id,
        author=author or member(), content=content, **kw)


class TestMigrationV1ToV2(unittest.TestCase):
    def test_existing_v1_db_gains_v2_tables_and_keeps_data(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        import os
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE guild_settings (guild_id INTEGER NOT NULL, key TEXT NOT NULL,"
            " value_json TEXT NOT NULL, updated_by INTEGER, updated_at REAL NOT NULL,"
            " PRIMARY KEY (guild_id, key))")
        conn.execute("INSERT INTO guild_settings VALUES (11, 'prefix', '\"?\"', 7, 0)")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
        conn.close()

        db = Database(path)
        self.assertEqual(db.health()["schema"], 2)
        settings = GuildSettings(db)
        self.assertEqual(settings.get(11, {}, "prefix"), "?")  # dato v1 intacto
        # tablas v2 utilizables tras migrar
        rid = db.execute(
            "INSERT INTO reaction_roles(guild_id,channel_id,message_id,emoji_key,"
            "emoji_raw,role_id,created_at) VALUES(11,22,1,'k','😀',5,0)")
        self.assertEqual(rid, 1)
        self.assertEqual(db.query("SELECT * FROM polls"), [])  # tabla existe, vacía
        db.close()


class TestInvokeCommandSlashCore(unittest.IsolatedAsyncioTestCase):
    async def test_warn_via_invoke_captures_reply_and_persists(self):
        app = make_app()
        target = member(99, "Target", position=1)
        replies = await Engine(app).invoke_command(
            msg(content="<@99> spam", author=admin(7), mentions={99: target}),
            "warn", ["<@99>", "spam"], "<@99> spam")
        self.assertTrue(any("advertido" in r for r in replies))
        self.assertEqual(app.warnings.count(11, 99), 1)
        self.assertEqual(app.actions.sent, [])  # capturado, NO enviado al canal

    async def test_kick_via_invoke_executes_action_but_captures_text(self):
        app = make_app(actions=FakeActions(bot_position=90))
        target = member(99, "Target", position=1)
        replies = await Engine(app).invoke_command(
            msg(content="<@99>", author=admin(7, position=10), mentions={99: target}),
            "kick", ["<@99>"])
        self.assertEqual(len(app.actions.kicked), 1)
        self.assertTrue(any("expulsado" in r for r in replies))
        self.assertEqual(app.actions.sent, [])

    async def test_permission_denied_via_invoke(self):
        app = make_app()
        replies = await Engine(app).invoke_command(
            msg(content="<@99>", author=member(42),
                mentions={99: member(99, "T")}),
            "kick", ["<@99>"])
        self.assertTrue(any("permiso" in r.lower() for r in replies))
        self.assertEqual(app.actions.kicked, [])

    async def test_chat_via_invoke_uses_ai_service(self):
        app = make_app(ai_enabled=True, providers=(MOCK_PROVIDER_CFG,))
        replies = await Engine(app).invoke_command(
            msg(content="hola"), "chat", ["hola"], "hola")
        self.assertTrue(any("[mock:" in r for r in replies))


class TestEmojiKey(unittest.TestCase):
    def test_custom_and_unicode_normalization(self):
        self.assertEqual(emoji_key("<:party:777>"), "custom:777")
        self.assertEqual(emoji_key("<a:party:777>"), "custom:777")
        self.assertEqual(emoji_key("❤️"), emoji_key("❤"))  # sin selector FE0F
        self.assertEqual(emoji_key("😀"), "😀")


class TestReactionRoles(unittest.IsolatedAsyncioTestCase):
    async def _setup_role(self, app):
        app.actions.roles[(11, 555)] = "Jugador"
        await Engine(app).handle_message(msg(
            content="!rrole add 123 😀 <@&555>", author=admin(7)))
        app.actions.sent.clear()
        app.actions.reactions_added.clear()

    async def test_set_then_react_adds_and_removes_role(self):
        app = make_app()
        await self._setup_role(app)
        rr = app.reaction_roles.find(11, 22, 123, emoji_key("😀"))
        self.assertIsNotNone(rr)
        self.assertEqual(rr.role_id, 555)

        eng = Engine(app)
        await eng.handle_reaction_add(
            guild_id=11, user_id=42, channel_id=22, message_id=123,
            emoji="😀", member=member(42))
        self.assertEqual(app.actions.roles_added, [(11, 42, 555)])

        await eng.handle_reaction_remove(
            guild_id=11, user_id=42, channel_id=22, message_id=123,
            emoji="😀", member=member(42))
        self.assertEqual(app.actions.roles_removed, [(11, 42, 555)])

    async def test_unconfigured_emoji_and_bot_reactions_are_noops(self):
        app = make_app()
        await self._setup_role(app)
        eng = Engine(app)
        await eng.handle_reaction_add(
            guild_id=11, user_id=42, channel_id=22, message_id=123,
            emoji="🔥", member=member(42))
        await eng.handle_reaction_add(
            guild_id=11, user_id=999, channel_id=22, message_id=123,
            emoji="😀", member=member(999, "Bot", is_bot=True))
        self.assertEqual(app.actions.roles_added, [])

    async def test_rrole_add_requires_manage_roles(self):
        app = make_app()
        app.actions.roles[(11, 555)] = "Jugador"
        await Engine(app).handle_message(msg(
            content="!rrole add 123 😀 <@&555>", author=member(42)))
        self.assertIsNone(app.reaction_roles.find(11, 22, 123, emoji_key("😀")))
        self.assertIn("🚫", app.actions.texts())

    async def test_custom_emoji_key_matches_animated_variant(self):
        app = make_app()
        app.actions.roles[(11, 556)] = "Fiestero"
        await Engine(app).handle_message(msg(
            content="!rrole add 124 <:party:777> <@&556>", author=admin(7)))
        app.actions.roles_added.clear()
        await Engine(app).handle_reaction_add(
            guild_id=11, user_id=42, channel_id=22, message_id=124,
            emoji="<a:party:777>", member=member(42))
        self.assertEqual(app.actions.roles_added, [(11, 42, 556)])


class TestTickets(unittest.IsolatedAsyncioTestCase):
    def _reset_cooldown(self, app, user_id=42):
        app.cooldowns.reset(f"cmd:ticket:{user_id}")

    async def test_open_duplicate_close_flow(self):
        app = make_app()
        eng = Engine(app)
        await eng.handle_message(msg(content="!ticket ayuda con mi cuenta",
                                     author=member(42)))
        created = app.actions.channels_created
        self.assertEqual(len(created), 1)
        _g, name, _cat, owner, _topic, channel_id = created[0]
        self.assertTrue(name.startswith("ticket-42-"))
        self.assertIn(f"<#{channel_id}>", app.actions.texts())
        ticket = app.tickets.open_for_owner(11, 42)
        self.assertIsNotNone(ticket)
        self.assertEqual(ticket.channel_id, channel_id)

        # Segundo ticket abierto: rechazado
        self._reset_cooldown(app)
        app.actions.sent.clear()
        await eng.handle_message(msg(mid=2, content="!ticket otra cosa",
                                     author=member(42)))
        self.assertIn("Ya tenés un ticket abierto", app.actions.texts())
        self.assertEqual(len(app.actions.channels_created), 1)

        # Un extraño no puede cerrar
        app.actions.sent.clear()
        await eng.handle_message(msg(mid=3, content="!ticket close",
                                     author=member(50), channel_id=channel_id))
        self.assertIn("🚫", app.actions.texts())
        self.assertEqual(app.tickets.by_channel(11, channel_id).status, "open")

        # El dueño sí (reseteando el cooldown anti-spam del comando)
        self._reset_cooldown(app)
        app.actions.sent.clear()
        await eng.handle_message(msg(mid=4, content="!ticket close resuelto",
                                     author=member(42), channel_id=channel_id))
        self.assertEqual(app.actions.channels_closed, [(channel_id, 42)])
        self.assertEqual(app.tickets.by_channel(11, channel_id).status, "closed")

    async def test_tickets_list_requires_moderate(self):
        app = make_app()
        eng = Engine(app)
        await eng.handle_message(msg(content="!ticket soporte", author=member(42)))
        app.actions.sent.clear()
        await eng.handle_message(msg(mid=2, content="!tickets", author=member(43)))
        self.assertIn("permiso", app.actions.texts().lower())
        app.actions.sent.clear()
        await eng.handle_message(msg(mid=3, content="!tickets", author=admin(7)))
        self.assertIn("Tickets abiertos", app.actions.texts())
        self.assertIn("soporte", app.actions.texts())


class TestPollsPersisted(unittest.IsolatedAsyncioTestCase):
    async def test_poll_survives_new_app_instance(self):
        app1 = make_app()
        eng1 = Engine(app1)
        await eng1.handle_message(msg(
            content="!poll ¿color favorito? | rojo | azul", author=member(42)))
        await eng1.handle_message(msg(mid=2, content="!vote 2", author=member(50)))

        # "Reinicio": instancia nueva (módulo utility nuevo, sin memoria),
        # misma base de datos.
        app2 = make_app()
        for attr in ("db", "settings", "warnings", "reminders", "usage",
                     "audit_repo", "reaction_roles", "tickets", "polls"):
            setattr(app2, attr, getattr(app1, attr))
        eng2 = Engine(app2)
        await eng2.handle_message(msg(mid=3, content="!pollclose", author=member(42)))
        text = app2.actions.texts()
        self.assertIn("azul", text)
        self.assertIn("**1**", text)

        # Y una encuesta nueva ya se puede crear en el canal
        app2.actions.sent.clear()
        await eng2.handle_message(msg(mid=4, content="!poll ¿otra? | sí | no",
                                      author=member(42)))
        self.assertIn("¿otra?", app2.actions.texts())


class TestSlashRegistration(unittest.TestCase):
    def test_all_slash_commands_register_against_real_discord_py(self):
        try:
            import discord  # noqa: F401
        except ImportError:
            self.skipTest("discord.py no instalado en este entorno "
                          "(en CI se instala: pip install .)")
        from bot.discord_adapter.client import BotClient
        app = make_app()
        client = BotClient(app)
        client._register_slash()
        names = {c.name for c in client._tree.get_commands()}
        expected = {"ping", "help", "status", "chat", "ask", "summarize", "explain",
                    "warn", "warnings", "clearwarn", "kick", "ban", "unban",
                    "timeout", "clear", "roles", "iam", "uniam", "rrole_add",
                    "rrole_remove", "rroles", "poll", "vote", "pollclose",
                    "remind", "reminders", "ticket", "ticket_close", "tickets",
                    "config", "set", "unset", "userinfo", "serverinfo", "roll"}
        self.assertLessEqual(expected, names)
        self.assertGreaterEqual(len(names), 30)


if __name__ == "__main__":
    unittest.main()
