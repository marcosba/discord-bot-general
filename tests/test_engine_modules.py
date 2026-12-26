import time
import unittest

from bot.core.engine import Engine
from bot.core.models import IncomingMessage
from bot.modules.utility import ReminderScheduler
from support import FakeActions, admin, make_app, member


def msg(mid=1, content="!ping", author=None, guild_id=11, channel_id=22, **kw):
    return IncomingMessage(
        message_id=mid, guild_id=guild_id, channel_id=channel_id,
        author=author or member(), content=content, **kw)


class TestRouterAndPermissions(unittest.IsolatedAsyncioTestCase):
    async def test_ping_works_without_ai(self):
        app = make_app()
        await Engine(app).handle_message(msg(content="!ping"))
        self.assertIn("Pong", app.actions.texts())

    async def test_unknown_command_and_mention_free_text(self):
        app = make_app()
        await Engine(app).handle_message(msg(content="!inventado"))
        self.assertIn("No conozco", app.actions.texts())
        app.actions.sent.clear()
        await Engine(app).handle_message(
            msg(content="<@999> ping", mentions_bot=True))
        self.assertIn("Pong", app.actions.texts())

    async def test_mention_with_free_text_goes_to_ai_fallback_when_disabled(self):
        app = make_app()
        await Engine(app).handle_message(msg(
            content="<@999> decime una curiosidad", mentions_bot=True))
        self.assertIn("desactivada", app.actions.texts())

    async def test_permission_denied_for_warn(self):
        app = make_app()
        target = member(99, "Target", position=1)
        await Engine(app).handle_message(msg(
            content="!warn <@99> motivo", author=member(42),
            mentions={99: target}))
        self.assertIn("permiso", app.actions.texts().lower())
        self.assertEqual(app.warnings.count(11, 99), 0)

    async def test_admin_warn_persists(self):
        app = make_app()
        target = member(99, "Target", position=1)
        await Engine(app).handle_message(msg(
            content="!warn <@99> spam en el chat", author=admin(7),
            mentions={99: target}))
        self.assertEqual(app.warnings.count(11, 99), 1)
        self.assertIn("advertido", app.actions.texts())

    async def test_help_hides_commands_without_permission(self):
        app = make_app()
        await Engine(app).handle_message(msg(content="!help", author=member(42)))
        text = app.actions.texts()
        self.assertIn("`!ping`", text)
        self.assertNotIn("`!warn`", text)

    async def test_cooldown_blocks_repeat(self):
        app = make_app()
        app.config = app.config  # sin cambios: ping tiene cooldown 2s
        await Engine(app).handle_message(msg(mid=1, content="!ping"))
        app.actions.sent.clear()
        await Engine(app).handle_message(msg(mid=2, content="!ping"))
        self.assertIn("Esperá", app.actions.texts())

    async def test_bot_messages_ignored(self):
        app = make_app()
        await Engine(app).handle_message(
            msg(content="!ping", author=member(1234, "OtroBot", is_bot=True)))
        self.assertEqual(app.actions.sent, [])

    async def test_dm_ping_ok_but_warn_refused(self):
        app = make_app()
        await Engine(app).handle_message(
            msg(content="!ping", author=admin(7), guild_id=None))
        self.assertIn("Pong", app.actions.texts())
        app.actions.sent.clear()
        await Engine(app).handle_message(msg(
            content="!warn <@99> x", author=admin(7), guild_id=None,
            mentions={99: member(99, "T")}))
        self.assertIn("servidor", app.actions.texts())


class TestModeration(unittest.IsolatedAsyncioTestCase):
    async def test_kick_refused_by_hierarchy_even_for_admin(self):
        app = make_app()
        jefe = member(88, "Jefe", perms=("administrator",), position=50)
        actor = admin(7, position=10)
        await Engine(app).handle_message(msg(
            content="!kick <@88>", author=actor, mentions={88: jefe}))
        self.assertEqual(app.actions.kicked, [])
        self.assertIn("rol", app.actions.texts().lower())

    async def test_kick_success(self):
        app = make_app(actions=FakeActions(bot_position=90))
        target = member(99, "Target", position=1)
        await Engine(app).handle_message(msg(
            content="!kick <@99> puerto", author=admin(7, position=10),
            mentions={99: target}))
        self.assertEqual(len(app.actions.kicked), 1)
        self.assertEqual(app.actions.kicked[0][2], "puerto")

    async def test_automod_banned_word_deletes_and_stops_flow(self):
        app = make_app()
        app.settings.set(11, "banned_words", ["malapalabra"], actor_id=7)
        await Engine(app).handle_message(
            msg(mid=5, content="!ping malapalabra", author=member(42)))
        self.assertEqual(app.actions.deleted, [(22, 5)])
        self.assertNotIn("Pong", app.actions.texts())  # el comando nunca corrió
        self.assertEqual(app.warnings.count(11, 42), 1)

    async def test_automod_exempts_mods(self):
        app = make_app()
        app.settings.set(11, "banned_words", ["malapalabra"], actor_id=7)
        mod = member(7, "Mod", perms=("manage_messages",), position=10)
        await Engine(app).handle_message(
            msg(mid=6, content="dije malapalabra", author=mod))
        self.assertEqual(app.actions.deleted, [])
        self.assertEqual(app.warnings.count(11, 7), 0)

    async def test_automod_mention_spam(self):
        app = make_app()
        content = " ".join(f"<@{100 + i}>" for i in range(6))
        await Engine(app).handle_message(
            msg(mid=7, content=content, author=member(42)))
        self.assertEqual(len(app.actions.deleted), 1)

    async def test_automod_repeat_spam(self):
        app = make_app()
        for i in range(5):
            await Engine(app).handle_message(
                msg(mid=10 + i, content="mensaje repetido", author=member(42)))
        self.assertEqual(len(app.actions.deleted), 1)
        self.assertEqual(app.warnings.count(11, 42), 1)

    async def test_automod_can_be_disabled_per_guild(self):
        app = make_app()
        app.settings.set(11, "banned_words", ["malapalabra"], actor_id=7)
        app.settings.set(11, "automod_enabled", False, actor_id=7)
        await Engine(app).handle_message(
            msg(mid=8, content="malapalabra", author=member(42)))
        self.assertEqual(app.actions.deleted, [])


class TestRolesConfigUtil(unittest.IsolatedAsyncioTestCase):
    async def test_iam_only_allowlisted_roles(self):
        actions = FakeActions()
        actions.roles[(11, 555)] = "Jugador"
        app = make_app(actions=actions)
        app.settings.set(11, "self_roles", [555], actor_id=7)
        await Engine(app).handle_message(
            msg(content="!iam Jugador", author=member(42)))
        self.assertEqual(actions.roles_added, [(11, 42, 555)])
        app.actions.sent.clear()
        await Engine(app).handle_message(
            msg(mid=2, content="!iam 999", author=member(42)))
        self.assertEqual(len(actions.roles_added), 1)
        self.assertIn("no es auto-asignable", actions.texts())

    async def test_set_prefix_validates_and_applies(self):
        app = make_app()
        await Engine(app).handle_message(
            msg(content="!set prefix ?", author=admin(7)))
        self.assertEqual(app.prefix_for(11), "?")
        app.actions.sent.clear()
        await Engine(app).handle_message(
            msg(content="?ping", author=member(42)))
        self.assertIn("Pong", app.actions.texts())
        app.actions.sent.clear()
        await Engine(app).handle_message(
            msg(content="?set welcome_channel_id abc", author=admin(7)))
        self.assertIn("inválido", app.actions.texts().lower())

    async def test_remind_persists_and_scheduler_delivers(self):
        app = make_app()
        await Engine(app).handle_message(
            msg(content="!remind 10m estudiar python", author=member(42)))
        items = app.reminders.list_for_user(11, 42)
        self.assertEqual(len(items), 1)
        self.assertTrue(abs(items[0].fire_at - (time.time() + 600)) < 5)
        app.actions.sent.clear()
        sent = await ReminderScheduler(app).tick(now=items[0].fire_at + 1)
        self.assertEqual(sent, 1)
        self.assertIn("estudiar python", app.actions.texts())
        self.assertEqual(app.reminders.due(now=items[0].fire_at + 10), [])

    async def test_poll_vote_and_close_permissions(self):
        app = make_app()
        eng = Engine(app)
        await eng.handle_message(msg(
            content="!poll ¿color favorito? | rojo | azul", author=member(42)))
        await eng.handle_message(msg(
            mid=2, content="!vote 2", author=member(50)))
        app.actions.sent.clear()
        await eng.handle_message(msg(
            mid=3, content="!pollclose", author=member(51)))
        self.assertIn("Solo quien creó", app.actions.texts())
        app.actions.sent.clear()
        await eng.handle_message(msg(
            mid=4, content="!pollclose", author=member(42)))
        text = app.actions.texts()
        self.assertIn("azul", text)
        self.assertIn("**1**", text)


if __name__ == "__main__":
    unittest.main()
