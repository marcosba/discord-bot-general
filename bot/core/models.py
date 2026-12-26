"""Dataclasses puras que separan el núcleo de discord.py.

El adaptador convierte Member/Message reales a estos snapshots; los
handlers y tests solo conocen estas clases.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class MemberSnapshot:
    user_id: int
    name: str
    permissions: frozenset[str] = frozenset()  # deny-by-default
    role_ids: frozenset[int] = frozenset()
    highest_role_position: int = 0
    is_bot: bool = False


@dataclass(frozen=True)
class IncomingMessage:
    message_id: int
    guild_id: int | None
    channel_id: int
    author: MemberSnapshot
    content: str
    mentions_bot: bool = False
    reply_to_bot: bool = False
    # Texto del mensaje respondido (para resumir/explicar), si existe
    replied_content: str | None = None
    replied_author_name: str | None = None
    # Miembros mencionados -> snapshot (resueltos por el adaptador)
    mentions: dict[int, MemberSnapshot] = field(default_factory=dict)
    created_at: float = 0.0


@dataclass
class TargetInfo:
    """Objetivo de una acción de moderación, ya resuelto."""
    member: MemberSnapshot
    reason: str = ""
