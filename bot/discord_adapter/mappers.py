"""Conversión duck-typed Member/Message → snapshots del núcleo.

Sin importar discord: alcanza con atributos, y los tests pueden usar
fakes. `permissions` usa `guild_permissions` (efectivos en el servidor).
"""
from __future__ import annotations

from ..core.models import IncomingMessage, MemberSnapshot

_PERMISSION_FLAGS = (
    "administrator", "manage_guild", "manage_roles", "kick_members",
    "ban_members", "moderate_members", "manage_messages",
)


def snapshot(member, *, guild_owner_id: int | None = None) -> MemberSnapshot:
    perms_obj = getattr(member, "guild_permissions", None) \
        or getattr(member, "permissions", None)
    perms = {flag for flag in _PERMISSION_FLAGS
             if perms_obj is not None and getattr(perms_obj, flag, False)}
    if guild_owner_id is not None and getattr(member, "id", None) == guild_owner_id:
        perms.add("administrator")
    guild = getattr(member, "guild", None)
    default_role_id = getattr(guild, "id", None)
    role_ids = frozenset(
        r.id for r in getattr(member, "roles", []) if r.id != default_role_id)
    top = getattr(member, "top_role", None)
    return MemberSnapshot(
        user_id=int(member.id),
        name=str(getattr(member, "display_name", None) or member),
        permissions=frozenset(perms),
        role_ids=role_ids,
        highest_role_position=int(getattr(top, "position", 0) or 0),
        is_bot=bool(getattr(member, "bot", False)),
    )


def incoming(message, *, bot_user_id: int, replied_content: str | None = None,
             replied_author: str | None = None) -> IncomingMessage:
    guild = getattr(message, "guild", None)
    author = message.author
    mentions: dict[int, MemberSnapshot] = {}
    for u in getattr(message, "mentions", []) or []:
        if getattr(u, "id", None) is not None and u.id != bot_user_id:
            mentions[int(u.id)] = snapshot(u, guild_owner_id=getattr(guild, "id", None) and getattr(guild, "owner_id", None))
    mentions_bot = any(getattr(u, "id", None) == bot_user_id
                       for u in (getattr(message, "mentions", []) or []))
    if not mentions_bot:
        # Mención por ID crudo en el contenido (bot no cacheado)
        mentions_bot = f"<@{bot_user_id}>" in (message.content or "") \
            or f"<@!{bot_user_id}>" in (message.content or "")
    reply_to_bot = False
    ref = getattr(message, "reference", None)
    resolved = getattr(ref, "resolved", None) if ref else None
    if resolved is not None:
        reply_to_bot = getattr(getattr(resolved, "author", None), "id", None) == bot_user_id
    return IncomingMessage(
        message_id=int(message.id),
        guild_id=int(guild.id) if guild else None,
        channel_id=int(message.channel.id),
        author=snapshot(author, guild_owner_id=getattr(guild, "owner_id", None)),
        content=str(message.content or ""),
        mentions_bot=bool(mentions_bot),
        reply_to_bot=reply_to_bot,
        replied_content=replied_content,
        replied_author_name=replied_author,
        mentions=mentions,
        created_at=float(getattr(message.created_at, "timestamp", lambda: 0.0)()),
    )
