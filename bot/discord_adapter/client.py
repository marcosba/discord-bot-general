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
from ..core.models import IncomingMessage
from ..core.engine import Engine
from ..errors import PermissionDenied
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
        if target.bot:
            raise PermissionDenied("No asigno roles a otros bots.")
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

    async def add_reaction(self, channel_id: int, message_id: int, emoji: str) -> bool:
        try:
            channel = await self._channel(channel_id)
            msg = await channel.fetch_message(int(message_id))
            await msg.add_reaction(discord.PartialEmoji.from_str(emoji))
            return True
        except (discord.NotFound, discord.Forbidden, discord.HTTPException, ValueError):
            return False

    async def create_channel(self, guild_id: int, name: str, category_id: int,
                             owner_id: int, topic: str) -> int:
        guild = self._guild(guild_id)
        category = guild.get_channel(int(category_id)) if category_id else None
        if category_id and category is None:
            raise PermissionDenied("La categoría de tickets configurada no existe.")
        owner = await self._member(guild, owner_id, fetch=True)
        if owner is None:
            raise PermissionDenied("No encuentro al dueño del ticket en el servidor.")
        overwrites: dict = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
        user_over = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True)
        overwrites[owner] = user_over
        bot_member = self._bot_member(guild)
        if bot_member is not None:
            overwrites[bot_member] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_messages=True,
                read_message_history=True)
        # Staff: rol con nombre habitual si existe (best-effort)
        for role in guild.roles:
            if role.name.lower() in {"moderación", "moderacion", "staff", "mods", "mod"}:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, manage_messages=True,
                    read_message_history=True)
                break
        channel = await guild.create_text_channel(
            name=name[:100], category=category,
            topic=(topic or "")[:100], overwrites=overwrites,
            reason="Bot modular: canal de ticket")
        return int(channel.id)

    async def close_channel(self, channel_id: int, owner_id: int) -> bool:
        try:
            channel = await self._channel(channel_id)
            if not isinstance(channel, discord.TextChannel):
                return False
            guild = channel.guild
            owner = guild.get_member(int(owner_id)) or discord.Object(id=int(owner_id))
            overwrites = dict(channel.overwrites)
            overwrites[owner] = discord.PermissionOverwrite(
                view_channel=False, send_messages=False)
            await channel.edit(overwrites=overwrites, reason="Bot modular: ticket cerrado")
            return True
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return False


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
        self._slash_done = False

    async def setup_hook(self) -> None:
        # Recordatorios persistentes (loop propio, aislado del gateway)
        self._scheduler_task = asyncio.create_task(
            ReminderScheduler(self.app).run(), name="reminders")

    async def _sync_slash(self) -> None:
        """Sincroniza slash por servidor (rápido) en el primer on_ready.
        Si falla (p. ej. falta el scope applications.commands al invitar),
        el bot sigue funcionando con comandos por prefijo."""
        if self._slash_done:
            return
        self._slash_done = True
        try:
            if self._tree is None:
                self._register_slash()
            if self.guilds:
                for guild in self.guilds:
                    self._tree.copy_global_to(guild)
                    await self._tree.sync(guild=guild)
                log.info("Slash commands sincronizados en %d servidor(es).", len(self.guilds))
            else:
                await self._tree.sync()
        except Exception:
            log.exception("Falló el registro de slash commands; se sigue con prefijo.")

    async def _run_slash(self, interaction, command: str, args: list[str],
                         raw_args: str = "", *, mentions=None, defer: bool = False,
                         ephemeral: bool = False) -> None:
        """Ejecuta un handler del núcleo como slash: mismas verificaciones
        de permiso/cooldown, respuestas capturadas a la interacción."""
        app = self.app
        if defer:
            try:
                await interaction.response.defer(thinking=True, ephemeral=ephemeral)
            except discord.HTTPException:
                pass
        guild = interaction.guild
        author = mappers.snapshot(
            interaction.user,
            guild_owner_id=guild.owner_id if guild else None)
        synthetic = IncomingMessage(
            message_id=int(interaction.id),
            guild_id=int(guild.id) if guild else None,
            channel_id=int(interaction.channel_id),
            author=author,
            content=raw_args or " ".join(args),
            mentions=mentions or {},
            created_at=float(interaction.created_at.timestamp()),
        )
        try:
            replies = await self.engine.invoke_command(synthetic, command, args, raw_args)
        except Exception:
            log.exception("Error en slash /%s", command)
            replies = ["⚠️ Ocurrió un error ejecutando ese comando."]
        if not replies:
            replies = ["✅ Hecho."]
        flat = [chunk for r in replies for chunk in split_discord_message(r)]
        try:
            if interaction.response.is_done():
                for chunk in flat:
                    await interaction.followup.send(chunk, ephemeral=ephemeral)
            else:
                await interaction.response.send_message(flat[0], ephemeral=ephemeral)
                for chunk in flat[1:]:
                    await interaction.followup.send(chunk, ephemeral=ephemeral)
        except discord.HTTPException:
            log.exception("No pude responder el slash /%s", command)

    def _register_slash(self) -> None:
        """Slash commands completos como adaptador fino: cada comando
        arma (args, menciones) y delega en el handler del núcleo."""
        tree = discord.app_commands.CommandTree(self)
        self._tree = tree
        ac = discord.app_commands

        def member_token(member):
            return (f"<@{member.id}>",
                    {int(member.id): mappers.snapshot(member, guild_owner_id=member.guild.owner_id)})

        def role_token(role):
            return f"<@&{role.id}>"

        @tree.command(name="ping", description="Responde pong")
        async def _ping(interaction: discord.Interaction) -> None:
            await self._run_slash(interaction, "ping", [])

        @tree.command(name="help", description="Lista comandos (o detalle de uno)")
        @ac.describe(comando="Comando a detallar (opcional)")
        async def _help(interaction: discord.Interaction, comando: str = "") -> None:
            await self._run_slash(interaction, "help", [comando] if comando else [])

        @tree.command(name="status", description="Estado del bot, la IA y la base de datos")
        async def _status(interaction: discord.Interaction) -> None:
            await self._run_slash(interaction, "status", [])

        @tree.command(name="serverinfo", description="Info básica del servidor")
        @ac.guild_only()
        async def _serverinfo(interaction: discord.Interaction) -> None:
            await self._run_slash(interaction, "serverinfo", [])

        @tree.command(name="userinfo", description="Info de un usuario")
        @ac.guild_only()
        @ac.describe(usuario="Usuario (por defecto vos)")
        async def _userinfo(interaction: discord.Interaction,
                            usuario: discord.Member = None) -> None:
            if usuario is None:
                await self._run_slash(interaction, "userinfo", [])
            else:
                token, mentions = member_token(usuario)
                await self._run_slash(interaction, "userinfo", [token], mentions=mentions)

        @tree.command(name="roll", description="Tira dados (ej: 2d6)")
        @ac.describe(expresion="Ej: 2d6 (por defecto 1d20)")
        async def _roll(interaction: discord.Interaction, expresion: str = "") -> None:
            await self._run_slash(interaction, "roll", [expresion] if expresion else [])

        async def _chat_impl(interaction: discord.Interaction, texto: str) -> None:
            await self._run_slash(interaction, "chat", texto.split(),
                                  raw_args=texto, defer=True)

        tree.command(name="chat", description="Pregunta a la IA (si está activada)")(
            ac.describe(texto="Tu pregunta")(_chat_impl))
        tree.command(name="ask", description="Pregunta a la IA (alias de /chat)")(
            ac.describe(texto="Tu pregunta")(_chat_impl))

        @tree.command(name="summarize", description="Resume un texto")
        @ac.describe(texto="Texto a resumir")
        async def _summarize(interaction: discord.Interaction, texto: str = "") -> None:
            await self._run_slash(interaction, "summarize", texto.split() if texto else [],
                                  raw_args=texto, defer=True)

        @tree.command(name="explain", description="Explica un texto de forma simple")
        @ac.describe(texto="Texto a explicar")
        async def _explain(interaction: discord.Interaction, texto: str = "") -> None:
            await self._run_slash(interaction, "explain", texto.split() if texto else [],
                                  raw_args=texto, defer=True)

        # -- moderación (la verificación de permisos también va en el núcleo) --
        @tree.command(name="warn", description="Advierte a un usuario")
        @ac.guild_only()
        @ac.default_permissions(moderate_members=True)
        @ac.describe(usuario="A quién advertir", motivo="Motivo (opcional)")
        async def _warn(interaction: discord.Interaction, usuario: discord.Member,
                        motivo: str = "") -> None:
            token, mentions = member_token(usuario)
            await self._run_slash(interaction, "warn", [token] + motivo.split(),
                                  mentions=mentions, ephemeral=True)

        @tree.command(name="warnings", description="Lista advertencias de un usuario")
        @ac.guild_only()
        @ac.default_permissions(moderate_members=True)
        async def _warnings(interaction: discord.Interaction, usuario: discord.Member) -> None:
            token, mentions = member_token(usuario)
            await self._run_slash(interaction, "warnings", [token],
                                  mentions=mentions, ephemeral=True)

        @tree.command(name="clearwarn", description="Borra advertencias de un usuario")
        @ac.guild_only()
        @ac.default_permissions(moderate_members=True)
        async def _clearwarn(interaction: discord.Interaction, usuario: discord.Member) -> None:
            token, mentions = member_token(usuario)
            await self._run_slash(interaction, "clearwarn", [token],
                                  mentions=mentions, ephemeral=True)

        @tree.command(name="kick", description="Expulsa a un usuario")
        @ac.guild_only()
        @ac.default_permissions(kick_members=True)
        @ac.describe(usuario="A quién expulsar", motivo="Motivo (opcional)")
        async def _kick(interaction: discord.Interaction, usuario: discord.Member,
                        motivo: str = "") -> None:
            token, mentions = member_token(usuario)
            await self._run_slash(interaction, "kick", [token] + motivo.split(),
                                  mentions=mentions, ephemeral=True)

        @tree.command(name="ban", description="Banea a un usuario")
        @ac.guild_only()
        @ac.default_permissions(ban_members=True)
        @ac.describe(usuario="A quién banear", motivo="Motivo (opcional)")
        async def _ban(interaction: discord.Interaction, usuario: discord.Member,
                       motivo: str = "") -> None:
            token, mentions = member_token(usuario)
            await self._run_slash(interaction, "ban", [token] + motivo.split(),
                                  mentions=mentions, ephemeral=True)

        @tree.command(name="unban", description="Desbanea a un usuario por ID")
        @ac.guild_only()
        @ac.default_permissions(ban_members=True)
        @ac.describe(usuario="Usuario baneado a liberar")
        async def _unban(interaction: discord.Interaction, usuario: discord.User) -> None:
            await self._run_slash(interaction, "unban", [f"<@{usuario.id}>"],
                                  ephemeral=True)

        @tree.command(name="timeout", description="Silencia temporalmente a un usuario")
        @ac.guild_only()
        @ac.default_permissions(moderate_members=True)
        @ac.describe(usuario="A quién silenciar", duracion="Ej: 10m, 1h30m",
                     motivo="Motivo (opcional)")
        async def _timeout(interaction: discord.Interaction, usuario: discord.Member,
                           duracion: str = "10m", motivo: str = "") -> None:
            token, mentions = member_token(usuario)
            await self._run_slash(interaction, "timeout",
                                  [token, duracion] + motivo.split(),
                                  mentions=mentions, ephemeral=True)

        @tree.command(name="clear", description="Borra mensajes recientes del canal")
        @ac.guild_only()
        @ac.default_permissions(manage_messages=True)
        @ac.describe(cantidad="Cuántos borrar (1-100)")
        async def _clear(interaction: discord.Interaction, cantidad: int = 10) -> None:
            await self._run_slash(interaction, "clear", [str(cantidad)], ephemeral=True)

        # -- roles ----------------------------------------------------------------
        @tree.command(name="roles", description="Lista roles auto-asignables")
        @ac.guild_only()
        async def _roles(interaction: discord.Interaction) -> None:
            await self._run_slash(interaction, "roles", [])

        @tree.command(name="iam", description="Recibe un rol auto-asignable")
        @ac.guild_only()
        async def _iam(interaction: discord.Interaction, rol: discord.Role) -> None:
            await self._run_slash(interaction, "iam", [role_token(rol)])

        @tree.command(name="uniam", description="Quita un rol auto-asignable")
        @ac.guild_only()
        async def _uniam(interaction: discord.Interaction, rol: discord.Role) -> None:
            await self._run_slash(interaction, "uniam", [role_token(rol)])

        @tree.command(name="rrole_add", description="Asocia un rol a una reacción (staff)")
        @ac.guild_only()
        @ac.default_permissions(manage_roles=True)
        @ac.describe(mensaje_id="ID del mensaje (en este canal)", emoji="Emoji de reacción",
                     rol="Rol a dar al reaccionar")
        async def _rrole_add(interaction: discord.Interaction, mensaje_id: str,
                             emoji: str, rol: discord.Role) -> None:
            await self._run_slash(interaction, "rrole",
                                  ["add", mensaje_id, emoji, role_token(rol)],
                                  ephemeral=True)

        @tree.command(name="rrole_remove", description="Quita un rol por reacción (staff)")
        @ac.guild_only()
        @ac.default_permissions(manage_roles=True)
        @ac.describe(mensaje_id="ID del mensaje (en este canal)", emoji="Emoji de reacción")
        async def _rrole_remove(interaction: discord.Interaction, mensaje_id: str,
                                emoji: str) -> None:
            await self._run_slash(interaction, "rrole",
                                  ["remove", mensaje_id, emoji], ephemeral=True)

        @tree.command(name="rroles", description="Lista roles por reacción")
        @ac.guild_only()
        @ac.describe(mensaje_id="Filtrar por mensaje (opcional)")
        async def _rroles(interaction: discord.Interaction, mensaje_id: str = "") -> None:
            await self._run_slash(interaction, "rroles",
                                  [mensaje_id] if mensaje_id else [])

        # -- encuestas y recordatorios ---------------------------------------------
        @tree.command(name="poll", description="Crea una encuesta")
        @ac.describe(pregunta="La pregunta", opciones="Opciones separadas por |")
        async def _poll(interaction: discord.Interaction, pregunta: str,
                        opciones: str) -> None:
            raw = f"{pregunta} | {opciones}"
            await self._run_slash(interaction, "poll", raw.split(), raw_args=raw)

        @tree.command(name="vote", description="Vota en la encuesta del canal")
        @ac.describe(numero="Número de opción")
        async def _vote(interaction: discord.Interaction, numero: int) -> None:
            await self._run_slash(interaction, "vote", [str(numero)])

        @tree.command(name="pollclose", description="Cierra la encuesta del canal")
        async def _pollclose(interaction: discord.Interaction) -> None:
            await self._run_slash(interaction, "pollclose", [])

        @tree.command(name="remind", description="Crea un recordatorio")
        @ac.describe(duracion="Ej: 10m, 1h30m (un número pelado = minutos)",
                     mensaje="Qué recordarte")
        async def _remind(interaction: discord.Interaction, duracion: str,
                          mensaje: str) -> None:
            raw = f"{duracion} {mensaje}"
            await self._run_slash(interaction, "remind", raw.split(), raw_args=raw)

        @tree.command(name="reminders", description="Tus recordatorios pendientes")
        async def _reminders(interaction: discord.Interaction) -> None:
            await self._run_slash(interaction, "reminders", [])

        # -- tickets ------------------------------------------------------------------
        @tree.command(name="ticket", description="Abre tu ticket de soporte")
        @ac.guild_only()
        @ac.describe(tema="Tema del ticket (opcional)")
        async def _ticket(interaction: discord.Interaction, tema: str = "") -> None:
            await self._run_slash(interaction, "ticket", tema.split() if tema else [],
                                  raw_args=tema)

        @tree.command(name="ticket_close", description="Cierra el ticket de este canal")
        @ac.guild_only()
        @ac.describe(motivo="Motivo del cierre (opcional)")
        async def _ticket_close(interaction: discord.Interaction, motivo: str = "") -> None:
            await self._run_slash(interaction, "ticket",
                                  ["close"] + motivo.split(), ephemeral=True)

        @tree.command(name="tickets", description="Lista tickets abiertos (staff)")
        @ac.guild_only()
        @ac.default_permissions(moderate_members=True)
        async def _tickets(interaction: discord.Interaction) -> None:
            await self._run_slash(interaction, "tickets", [], ephemeral=True)

        # -- configuración del servidor --------------------------------------------------
        @tree.command(name="config", description="Muestra la configuración del servidor")
        @ac.guild_only()
        @ac.default_permissions(manage_guild=True)
        async def _config(interaction: discord.Interaction) -> None:
            await self._run_slash(interaction, "config", [], ephemeral=True)

        @tree.command(name="set", description="Configura una opción del servidor")
        @ac.guild_only()
        @ac.default_permissions(manage_guild=True)
        @ac.describe(clave="Clave (ver /config)", valor="Nuevo valor")
        async def _set(interaction: discord.Interaction, clave: str, valor: str) -> None:
            await self._run_slash(interaction, "set", [clave] + valor.split(),
                                  raw_args=f"{clave} {valor}", ephemeral=True)

        @tree.command(name="unset", description="Borra una opción del servidor")
        @ac.guild_only()
        @ac.default_permissions(manage_guild=True)
        @ac.describe(clave="Clave a borrar")
        async def _unset(interaction: discord.Interaction, clave: str) -> None:
            await self._run_slash(interaction, "unset", [clave], ephemeral=True)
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
        if self.app.config.discord.slash_commands:
            await self._sync_slash()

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


    async def _reaction(self, payload, added: bool) -> None:
        guild = self.get_guild(payload.guild_id)
        if guild is None:
            return
        member = payload.member or guild.get_member(payload.user_id)
        snap = mappers.snapshot(member, guild_owner_id=guild.owner_id) if member else None
        kwargs = dict(guild_id=int(payload.guild_id), user_id=int(payload.user_id),
                      channel_id=int(payload.channel_id),
                      message_id=int(payload.message_id),
                      emoji=str(payload.emoji), member=snap)
        if added:
            await self.engine.handle_reaction_add(**kwargs)
        else:
            await self.engine.handle_reaction_remove(**kwargs)

    async def on_raw_reaction_add(self, payload) -> None:
        try:
            await self._reaction(payload, True)
        except Exception:
            log.exception("Error en on_raw_reaction_add")

    async def on_raw_reaction_remove(self, payload) -> None:
        try:
            await self._reaction(payload, False)
        except Exception:
            log.exception("Error en on_raw_reaction_remove")


def create_client(app) -> BotClient:
    return BotClient(app)
