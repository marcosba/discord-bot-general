"""Base de módulos: registrar comandos/hooks sin tocar el núcleo."""
from __future__ import annotations

from typing import TYPE_CHECKING, Awaitable, Callable

from ..core.context import CommandContext

if TYPE_CHECKING:
    from ..context import BotContext

Handler = Callable[[CommandContext], Awaitable[None]]


class Module:
    name: str = ""

    def register(self, app: "BotContext") -> None:
        raise NotImplementedError

    # Helpers ---------------------------------------------------------------
    def command(self, app, name: str, handler: Handler, **kw) -> None:
        app.router.register(name, handler, module=self.name, **kw)

    def hook(self, app, event: str, fn) -> None:
        app.register_hook(event, fn)
