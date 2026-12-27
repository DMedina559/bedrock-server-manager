"""Injectable plugin file-storage hooks for plugin credentials."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PluginFileStorage:
    """Callbacks providing scoped plugin file I/O and settings pruning."""

    read_content: Callable[..., Any]
    stat_file: Callable[..., Any]
    write_content: Callable[..., Any]
    delete_file: Callable[..., Any]
    prune_dropped_fields: Callable[..., Any]


_plugin_file_storage: PluginFileStorage | None = None


def register_plugin_file_storage(storage: PluginFileStorage | None) -> None:
    """Register the host's scoped plugin file storage implementation."""
    global _plugin_file_storage
    _plugin_file_storage = storage


def get_plugin_file_storage() -> PluginFileStorage:
    """Return the registered plugin file storage implementation."""
    if _plugin_file_storage is None:
        raise RuntimeError(
            "Plugin file storage is not registered; import plugins.files first."
        )
    return _plugin_file_storage
