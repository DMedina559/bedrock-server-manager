"""Minecraft Bedrock Edition server domain package (lazy exports)."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .downloader import BedrockDownloader
    from .process_manager import BedrockProcessManager
    from .server_instance import BedrockServer

_EXPORTS: dict[str, tuple[str, str]] = {
    "BedrockDownloader": (".downloader", "BedrockDownloader"),
    "BedrockProcessManager": (".process_manager", "BedrockProcessManager"),
    "BedrockServer": (".server_instance", "BedrockServer"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "BedrockDownloader",
    "BedrockProcessManager",
    "BedrockServer",
]
