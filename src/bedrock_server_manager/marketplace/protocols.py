"""Injectable host protocols for the marketplace subsystem."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, JsonValue

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from ..db.models import MarketplaceInstallation, MarketplaceSource


class ArtifactHandlerProtocol(Protocol):
    """Install, validate, and inspect downloaded marketplace artifacts for one item kind."""

    def validate_id(self, item_id: str) -> str: ...

    async def install(
        self,
        *,
        host: MarketplaceHostProtocol,
        artifact_path: Path,
        filename: str,
        overwrite: bool,
        max_bytes: int,
    ) -> Any: ...

    async def list_installed(self, host: MarketplaceHostProtocol) -> Any: ...


class MarketplaceRepositoryProtocol(Protocol):
    """Domain operations required by marketplace source and provenance management."""

    async def list_sources(self, session: AsyncSession) -> list[MarketplaceSource]: ...

    async def get_source(
        self, session: AsyncSession, source_id: str
    ) -> MarketplaceSource | None: ...

    async def get_source_by_name(
        self, session: AsyncSession, name: str
    ) -> MarketplaceSource | None: ...

    async def create_source(
        self,
        session: AsyncSession,
        *,
        name: str,
        source_type: str,
        mode: str,
        location: str,
        ref: str | None = None,
        enabled: bool = True,
        allow_insecure: bool = False,
        has_credentials: bool = False,
        source_id: str | None = None,
        credential_revision: str | None = None,
    ) -> MarketplaceSource: ...

    async def update_source(
        self,
        session: AsyncSession,
        source_id: str,
        *,
        name: str | None = None,
        mode: str | None = None,
        location: str | None = None,
        ref: str | None = None,
        clear_ref: bool = False,
        enabled: bool | None = None,
        allow_insecure: bool | None = None,
        has_credentials: bool | None = None,
        clear_cache: bool = False,
        credential_revision: str | None = None,
    ) -> MarketplaceSource | None: ...

    async def save_sync_state(
        self,
        session: AsyncSession,
        source_id: str,
        *,
        etag: str | None,
        cached_catalog: list[dict[str, JsonValue]] | None,
        last_synced_at: datetime | None,
        last_error: str | None,
        update_etag: bool = True,
    ) -> MarketplaceSource | None: ...

    async def delete_source(self, session: AsyncSession, source_id: str) -> bool: ...

    async def list_installations(
        self, session: AsyncSession
    ) -> list[MarketplaceInstallation]: ...

    async def get_installation(
        self, session: AsyncSession, plugin_name: str
    ) -> MarketplaceInstallation | None: ...

    async def upsert_installation(
        self,
        session: AsyncSession,
        *,
        plugin_name: str,
        source_id: str | None,
        source_name: str | None,
        source_plugin_id: str,
        installed_version: str | None,
        installed_ref: str | None,
        sha256: str | None,
    ) -> MarketplaceInstallation: ...

    async def update_installation_source_name(
        self, session: AsyncSession, source_id: str, source_name: str
    ) -> int: ...

    async def delete_installation(
        self, session: AsyncSession, plugin_name: str
    ) -> bool: ...


class MarketplaceStorageProtocol(Protocol):
    """Host storage transaction and repository surface."""

    @property
    def marketplace_repo(self) -> MarketplaceRepositoryProtocol: ...

    @property
    def write_lock(self) -> AbstractAsyncContextManager[Any]: ...

    def transaction(
        self, *, durable: bool = False
    ) -> AbstractAsyncContextManager[AsyncSession]: ...


class MarketplaceSettingsProtocol(Protocol):
    """Read-only host configuration consumed by marketplace."""

    @property
    def config_dir(self) -> str: ...

    def get(self, key: str, default: Any = None) -> Any: ...


class PluginCompatibilityProtocol(Protocol):
    """Compatibility verdict consumed by catalog and install flows."""

    @property
    def status(self) -> str: ...

    @property
    def reason(self) -> str | None: ...

    @property
    def compatible(self) -> bool: ...


class MarketplacePluginManagerProtocol(Protocol):
    """Plugin metadata and enablement used by marketplace."""

    @property
    def plugin_config(self) -> Mapping[str, dict[str, Any]]: ...

    def check_api_version_compatibility(
        self, declared: object
    ) -> PluginCompatibilityProtocol: ...

    async def enable_plugin(
        self, plugin_name: str, load_immediately: bool = True
    ) -> bool: ...


class MarketplacePluginServiceProtocol(Protocol):
    """Read-only settings and credential schema discovery."""

    @property
    def settings_models(self) -> Mapping[str, type[BaseModel]]: ...

    @property
    def credentials_models(self) -> Mapping[str, type[BaseModel]]: ...

    def get_settings(self, name: str) -> dict: ...


class MarketplaceHostProtocol(Protocol):
    """Minimal host surface required by :class:`~.service.MarketplaceService`."""

    @property
    def storage(self) -> MarketplaceStorageProtocol: ...

    @property
    def settings(self) -> MarketplaceSettingsProtocol: ...

    @property
    def plugin_manager(self) -> MarketplacePluginManagerProtocol: ...

    @property
    def plugin_service(self) -> MarketplacePluginServiceProtocol: ...


ConnectivityChecker = Callable[[], Awaitable[bool]]


class SourceCredentialStoreProtocol(Protocol):
    """Persist and retrieve per-source authentication tokens."""

    def load_token(self, config_dir: str, source_id: str) -> str | None: ...

    def save_token(self, config_dir: str, source_id: str, token: str) -> None: ...

    def delete_token(self, config_dir: str, source_id: str) -> None: ...
