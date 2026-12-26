"""Injectable host protocols for the marketplace subsystem."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol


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

    def load_token(self, source_id: str) -> str | None: ...

    def save_token(self, source_id: str, token: str) -> None: ...

    def delete_token(self, source_id: str) -> None: ...


class ArtifactInstallerProtocol(Protocol):
    """Install a verified, downloaded marketplace artifact into the host."""

    async def install(
        self,
        artifact_path: Path,
        *,
        item_id: str,
        kind: str,
        overwrite: bool = False,
    ) -> Any: ...
