"""Core exports load lazily so core.files stays isolated."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from . import system as system
    from .bedrock_process_manager import BedrockProcessManager as BedrockProcessManager
    from .bedrock_server import BedrockServer as BedrockServer
    from .downloader import BedrockDownloader as BedrockDownloader
    from .downloader import prune_old_downloads as prune_old_downloads

_EXPORTS: dict[str, tuple[str, str]] = {
    "BedrockProcessManager": (".bedrock_process_manager", "BedrockProcessManager"),
    "BedrockServer": (".bedrock_server", "BedrockServer"),
    "BedrockDownloader": (".downloader", "BedrockDownloader"),
    "prune_old_downloads": (".downloader", "prune_old_downloads"),
}


def __getattr__(name: str) -> Any:
    if name == "system":
        value = import_module(".system", __name__)
    elif name in _EXPORTS:
        module_name, attr_name = _EXPORTS[name]
        value = getattr(import_module(module_name, __name__), attr_name)
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()[name] = value
    return value


__all__ = [
    "BedrockServer",
    "BedrockDownloader",
    "prune_old_downloads",
    "BedrockProcessManager",
    "system",
]
