"""Injectable host protocols for the marketplace subsystem."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol


class ArtifactHandlerProtocol(Protocol):
    """Install, validate, and inspect downloaded marketplace artifacts for one item kind."""

    def validate_id(self, item_id: str) -> str: ...

    async def install(
        self,
        *,
        host: Any,
        artifact_path: Path,
        filename: str,
        overwrite: bool,
        max_bytes: int,
    ) -> Any: ...

    async def list_installed(self, host: Any) -> Any: ...


class MarketplaceHostProtocol(Protocol):
    """Minimal host surface required by :class:`~.service.MarketplaceService`."""

    @property
    def storage(self) -> Any: ...

    @property
    def settings(self) -> Any: ...

    @property
    def plugin_manager(self) -> Any: ...

    @property
    def plugin_service(self) -> Any: ...


ConnectivityChecker = Callable[[], Awaitable[bool]]


class SourceCredentialStoreProtocol(Protocol):
    """Persist and retrieve per-source authentication tokens."""

    def load_token(self, config_dir: str, source_id: str) -> str | None: ...

    def save_token(self, config_dir: str, source_id: str, token: str) -> None: ...

    def delete_token(self, config_dir: str, source_id: str) -> None: ...
