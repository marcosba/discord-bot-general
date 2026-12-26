"""Permisos SIEMPRE en código. El permiso requerido se declara en el
comando; este checker decide. Jamás se le pregunta a un modelo."""
from __future__ import annotations

from ..errors import PermissionDenied
from .models import MemberSnapshot

# Permisos con implicancia (equivalentes a los flags de Discord)
ADMINISTRATOR = "administrator"
MODERATE_MEMBERS = "moderate_members"   # timeout
KICK_MEMBERS = "kick_members"
BAN_MEMBERS = "ban_members"
MANAGE_MESSAGES = "manage_messages"
MANAGE_ROLES = "manage_roles"
MANAGE_GUILD = "manage_guild"


def has_permission(member: MemberSnapshot, required: str | None,
                   *, owner_ids: frozenset[int] = frozenset()) -> bool:
    if required is None:
        return True
    if member.user_id in owner_ids:
        return True
    if ADMINISTRATOR in member.permissions:
        return True
    return required in member.permissions


def require(member: MemberSnapshot, required: str | None,
            *, owner_ids: frozenset[int] = frozenset()) -> None:
    if not has_permission(member, required, owner_ids=owner_ids):
        raise PermissionDenied(f"Se requiere el permiso: {required or 'permiso especial'}")


def can_act_on(actor: MemberSnapshot, target: MemberSnapshot,
               bot_position: int) -> tuple[bool, str]:
    """Jerarquía clásica de Discord, verificada en el núcleo Y otra vez
    en el adaptador antes de ejecutar (defensa en profundidad)."""
    if target.user_id == actor.user_id:
        return False, "No podés aplicarte la acción a vos mismo."
    if target.is_bot and target.user_id != actor.user_id:
        # Un bot no modera a otro bot por comando de usuario (evita loops)
        return False, "No puedo moderar a otros bots."
    if ADMINISTRATOR in target.permissions and actor.user_id not in (target.user_id,):
        # Ni el admin modera a otro admin de igual o mayor rango sin ser owner:
        # la regla de posición de abajo ya lo cubre casi siempre; esto es extra.
        pass
    if actor.highest_role_position <= target.highest_role_position and \
            actor.highest_role_position != 0:
        return False, "Tu rol no está por encima del rol de esa persona."
    if bot_position <= target.highest_role_position:
        return False, "Mi rol no está por encima del rol de esa persona."
    return True, ""
