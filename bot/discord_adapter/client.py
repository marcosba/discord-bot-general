"""Cliente de Discord: eventos → Engine; acciones reales con re-chequeo.

Este es el único archivo (con mappers.py) que conoce discord.py.
Requisitos de intents (panel de desarrollador): SERVER MEMBERS y
MESSAGE CONTENT (privilegiados) — sin el segundo, los comandos por
prefijo no reciben texto. Ver README.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import discord

from ..core.chunking import split_discord_message
from ..core.classifier import classify
from ..core.engine import Engine
from ..errors import CooldownActive, PermissionDenied, QuotaExceeded
from ..core.templates import t as tpl
from ..modules.utility import ReminderScheduler
from . import mappers

log = logging.getLogger("bot.discord")


class DiscordActions:
    """Implementa BotActions. Toda acción privilegiada RE-verifica
    jerarquía acá adentro, aunque el núcleo ya la haya chequeado."""

    def __init__(self, client: "BotClient", app):
        self._client = client
        self.app = app

    @property
    def bot_user_id(self) -> int:
        return int(self._client.user.id) if self._client.user else 0

    # -- resolución ---------------------------------------------------------
    def _guild(self, guild_id: int) -> discord.Guild:
        guild = self._client.get_guild(int(guild_id))
        if guild is None:
            raise PermissionDenied("No estoy en ese servidor.")
        return guild

    async def _channel(self, channel_id: int):
        ch = self._client.get_channel(int(channel_id))
        if ch is None:
            ch = await self._client.fetch_channel(int(channel_id))
        return ch

    async def _member(self, guild: discord.Guild, user_id: int, *,
                      fetch: bool = False) -> discord.Member | None:
        member = guild.get_member(int(user_id))
        if member is None and fetch:
            try:
                member = await guild.fetch_member(int(user_id))
            except discord.HTTPException:
                member = None
        return member

    def _bot_member(self, guild: discord.Guild) -> discord.Member | None:
        return guild.get_member(self.bot_user_id) if self.bot_user_id else None

    def bot_role_position(self, guild_id: int | None) -> int:
        if guild_id is None:
            return 0
        cached = self.app.bot_position(int(guild_id))
        if cached:
            return cached
        guild = self._client.get_guild(int(guild_id))
        bot_member = self._bot_member(guild) if guild else None
        pos = int(bot_member.top_role.position) if bot_member else 0
        if guild and pos:
            self.app.set_bot_position(int(guild_id), pos)
        return pos

    def _assert_bot_can_act(self, guild: discord.Guild,
                            target: discord.Member | None) -> None:
        """Defensa en profundidad en el punto de ejecución."""
        if target is None:
            raise PermissionDenied("No encuentro a esa persona en el servidor.")
        if target.id == guild.owner_id:
            raise PermissionDenied("No puedo moderar al dueño del servidor.")
        bot_member = self._bot_member(guild)
        if bot_member is not None and target.id != self.bot_user_id:
            if target.top_role.position >= bot_member.top_role.position:
                raise PermissionDenied(
                    "Mi rol no está por encima del rol de esa persona.")

    # -- envíos / borrado ------------------------------------------------------
    async def send_message(self, channel_id: int, text: str) -> None:
        channel = await self._channel(channel_id)
        for chunk in split_discord_message(text):
            await channel.send(chunk)

    async def delete_message(self, channel_id: int, message_id: int) -> bool:
        try:
            channel = await self._channel(channel_id)
            msg = await channel.fetch_message(int(message_id))
            await msg.delete()
            return True
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return False

    async def get_member(self, guild_id: int, user_id: int):
        guild = self._guild(guild_id)
        member = await self._member(guild, user_id, fetch=True)
        return mappers.snapshot(member, guild_owner_id=guild.owner_id) if member else None

    # -- moderación -------------------------------------------------------------
    async def kick(self, guild_id: int, user_id: int, reason: str) -> None:
        guild = self._guild(guild_id)
        target = await self._member(guild, user_id, fetch=True)
        self._assert_bot_can_act(guild, target)
        await guild.kick(target, reason=reason[:500])

    async def ban(self, guild_id: int, user_id: int, reason: str,
                  delete_days: int = 0) -> None:
        guild = self._guild(guild_id)
        target = await self._member(guild, user_id, fetch=False)
        if target is not None:
            self._assert_bot_can_act(guild, target)
        await guild.ban(discord.Object(id=int(user_id)), reason=reason[:500],
                        delete_message_days=max(0, min(7, delete_days)))

    async def unban(self, guild_id: int, user_id: int, reason: str) -> None:
        guild = self._guild(guild_id)
        await guild.unban(discord.Object(id=int(user_id)), reason=reason[:500])

    async def timeout(self, guild_id: int, user_id: int, seconds: int,
                      reason: str) -> None:
        guild = self._guild(guild_id)
        target = await self._member(guild, user_id, fetch=True)
        self._assert_bot_can_act(guild, target)
        await target.timeout(discord.utils.utcnow() + timedelta(seconds=int(seconds)),
                             reason=reason[:500])

    async def purge(self, channel_id: int, limit: int) -> int:
        channel = await self._channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return 0
        deleted = await channel.purge(limit=int(limit))
        return len(deleted)

    # -- roles --------------------------------------------------------------------
    async def add_role(self, guild_id: int, user_id: int, role_id: int) -> None:
        guild = self._guild(guild_id)
        target = await self._member(guild, user_id, fetch=True)
        self._assert_bot_can_act(guild, target)
        role = guild.get_role(int(role_id))
        if role is None:
            raise PermissionDenied("No encuentro ese rol.")
        bot_member = self._bot_member(guild)
        if bot_member is not None and role.position >= bot_member.top_role.position:
            raise PermissionDenied("Mi rol no está por encima del rol a asignar.")
        await target.add_roles(role, reason="Bot modular: rol auto-asignable")

    async def remove_role(self, guild_id: int, user_id: int, role_id: int) -> None:
        guild = self._guild(guild_id)
        target = await self._member(guild, user_id, fetch=True)
        self._assert_bot_can_act(guild, target)
        role = guild.get_role(int(role_id))
        if role is None:
            raise PermissionDenied("No encuentro ese rol.")
        await target.remove_roles(role, reason="Bot modular: rol retirado por el usuario")

    async def role_name(self, guild_id: int, role_id: int) -> str | None:
        guild = self._client.get_guild(int(guild_id))
        role = guild.get_role(int(role_id)) if guild else None
        return role.name if role else None

    async def list_roles(self, guild_id: int) -> list[tuple[int, str, int]]:
        guild = self._client.get_guild(int(guild_id))
        if guild is None:
            return []
        return [(r.id, r.name, r.position) for r in guild.roles if not r.is_default()]


class BotClient(discord.Client):
    def __init__(self, app):
        intents = discord.Intents.default()
        intents.message_content = True   # imprescindible para leer comandos
        intents.members = True           # joins + snapshots de miembros
        super().__init__(intents=intents)
        self.app = app
        self.actions = DiscordActions(self, app)
        self.app.actions = self.actions
        self.engine = Engine(app)
        self._scheduler_task: asyncio.Task | None = None
        self._tree = None

    async def setup_hook(self) -> None:
        # Recordatorios persistentes (loop propio, aislado del gateway)
        self._scheduler_task = asyncio.create_task(
            ReminderScheduler(self.app).run(), name="reminders")
        if self.app.config.discord.slash_commands:
            try:
                self._register_slash()
                await self._tree.sync()
                log.info("Slash commands sincronizados (ping, ask).")
            except Exception:
                log.exception("Falló el registro de slash commands; "
                              "el bot sigue con prefijo.")

    def _register_slash(self) -> None:
        """Adaptador fino (etapa 2): reutiliza AIService, no handlers."""
        tree = discord.app_commands.CommandTree(self)
        self._tree = tree
        app, actions = self.app, self.actions

        @tree.command(name="ping", description="Responde pong")
        async def _ping(interaction: discord.Interaction) -> None:
            secs = int(app.uptime_seconds())
            await interaction.response.send_message(f"🏓 Pong ({secs}s activo).")

        @tree.command(name="ask", description="Pregunta a la IA (si está activada)")
        @discord.app_commands.describe(texto="Tu pregunta")
        async def _ask(interaction: discord.Interaction, texto: str) -> None:
            await interaction.response.defer(thinking=True)
            lang = app.config.language
            if app.ai is None:
                await interaction.followup.send(tpl("ai_disabled", lang))
                return
            user_id = int(interaction.user.id)
            try:
                reply = await app.ai.reply(
                    guild_id=interaction.guild_id,
                    channel_id=int(interaction.channel_id),
                    user_id=user_id,
                    classification=classify(texto, mentions_bot=True),
                    guild_name=interaction.guild.name if interaction.guild else "")
            except CooldownActive as exc:
                await interaction.followup.send(
                    tpl("cooldown", lang, s=exc.retry_after))
                return
            except QuotaExceeded:
                await interaction.followup.send(tpl("ai_quota", lang))
                return
            except Exception:
                log.exception("Error en /ask")
                await interaction.followup.send(tpl("ai_unavailable", lang))
                return
            for chunk in split_discord_message(reply.text):
                await interaction.followup.send(chunk)

    async def on_ready(self) -> None:
        assert self.user is not None
        log.info("Conectado como %s (id=%s) en %d servidor(es)",
                 self.user, self.user.id, len(self.guilds))
        for guild in self.guilds:
            self.app.guild_names[guild.id] = guild.name
            bot_member = guild.get_member(self.user.id)
            if bot_member is not None:
                self.app.set_bot_position(guild.id, bot_member.top_role.position)
            if guild.owner_id == self.user.id:
                log.warning("¡El bot es DUEÑO del servidor %s! Quitale ese rol: "
                            "nunca debe ser owner.", guild.name)

    async def close(self) -> None:
        if self._scheduler_task:
            self._scheduler_task.cancel()
        await super().close()

    # -- eventos ------------------------------------------------------------------
    async def _build(self, message: discord.Message):
        replied_content, replied_author = None, None
        ref = message.reference
        if ref is not None and ref.message_id is not None:
            try:
                target = ref.resolved if isinstance(ref.resolved, discord.Message) else \
                    await message.channel.fetch_message(ref.message_id)
                if target is not None:
                    replied_content = str(target.content or "")[:4000]
                    replied_author = str(getattr(target.author, "display_name", target.author))
            except discord.HTTPException:
                pass  # best-effort: resumir exige ese fetch; si falla, se usa el texto pegado
        return mappers.incoming(message, bot_user_id=self.actions.bot_user_id,
                                replied_content=replied_content,
                                replied_author=replied_author)

    async def on_message(self, message: discord.Message) -> None:
        if self.user is not None and message.author.id == self.user.id:
            return
        try:
            incoming = await self._build(message)
            prefix = self.app.prefix_for(incoming.guild_id)
            wants_typing = (incoming.mentions_bot or incoming.reply_to_bot
                            or (prefix and incoming.content.startswith(prefix)))
            if wants_typing:
                async with message.channel.typing():
                    await self.engine.handle_message(incoming)
            else:
                await self.engine.handle_message(incoming)
        except Exception:
            log.exception("Error procesando mensaje %s", getattr(message, "id", "?"))

    async def on_member_join(self, member: discord.Member) -> None:
        self.app.guild_names[member.guild.id] = member.guild.name
        await self.engine.handle_member_join(
            member.guild.id, mappers.snapshot(member, guild_owner_id=member.guild.owner_id))

    async def on_member_remove(self, member: discord.Member) -> None:
        await self.engine.handle_member_remove(
            member.guild.id, mappers.snapshot(member, guild_owner_id=member.guild.owner_id))

    async def on_message_delete(self, message: discord.Message) -> None:
        try:
            await self.engine.handle_message_delete(await self._build(message))
        except Exception:
            log.exception("Error en on_message_delete")

    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        try:
            await self.engine.handle_message_edit(
                await self._build(before), await self._build(after))
        except Exception:
            log.exception("Error en on_message_edit")


def create_client(app) -> BotClient:
    return BotClient(app)
