"""Injectable host protocols for the plugin runtime subsystem."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Protocol


class PluginPermissionHost(Protocol):
    """Minimal host surface required to check granted plugin permissions."""

    @property
    def plugin_manager(self) -> Any: ...


PluginRouteValidator = Callable[[Iterable[Any], Iterable[Any], Any], None]
