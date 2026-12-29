"""Service coordinating BSM Marketplace sources, catalog caching, and installation."""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import uuid4

from ..error import (
    ConfigurationError,
    InternetConnectivityError,
    OperationConflictError,
    ResourceNotFoundError,
    UserInputError,
)
from ..filesystem.operations import (
    DEFAULT_PLUGIN_UPLOAD_BYTES,
    DEFAULT_THEME_UPLOAD_BYTES,
)
from ..foundation.concurrency import run_in_thread
from ..processes import base as system_base
from .credentials import (
    CredentialMutation,
    delete_source_token,
    load_source_token,
    read_credential_journals,
    remove_credential_journal,
    save_source_token,
    write_credential_journal,
)
from .helpers import (  # noqa: F401
    DEFAULT_CATALOG_CACHE_TTL_SECONDS,
    DEFAULT_MARKETPLACE_SOURCE_NAME,
    DEFAULT_MARKETPLACE_SOURCE_REPO,
    MAX_CONCURRENT_SOURCE_SYNCS,
    _as_utc,
    _credential_scope_key,
    _installation_to_dict,
    _is_default_source,
    _source_matches_snapshot,
    _source_to_dict,
)
from .models import (
    CatalogPluginEntry,
    ItemKind,
    SourceMode,
    SourceSnapshot,
    SourceType,
)
from .protocols import (
    ArtifactHandlerProtocol,
    ConnectivityChecker,
    MarketplaceHostProtocol,
    SourceCredentialStoreProtocol,
)
from .providers.base import MarketplaceSourceProvider
from .security import is_update_available, is_version_compatible, validate_git_ref

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from ..db.models import MarketplaceInstallation, MarketplaceSource

logger = logging.getLogger(__name__)


_MutationResult = TypeVar("_MutationResult")


async def _finish_source_mutation(
    mutation: Coroutine[Any, Any, _MutationResult],
) -> _MutationResult:
    """Drain a source mutation before releasing its lock on caller cancellation.

    A mutation that has begun either commits or performs its compensation.
    """
    task = asyncio.create_task(mutation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.wait({task})
            except asyncio.CancelledError:
                continue
        if not task.cancelled():
            error = task.exception()
            if error is not None:
                logger.error(
                    "Source mutation failed while draining after cancellation.",
                    exc_info=(type(error), error, error.__traceback__),
                )
        raise


class _DefaultSourceCredentialStore:
    def load_token(self, config_dir: str, source_id: str) -> str | None:
        return load_source_token(config_dir, source_id)

    def save_token(self, config_dir: str, source_id: str, token: str) -> None:
        save_source_token(config_dir, source_id, token)

    def delete_token(self, config_dir: str, source_id: str) -> None:
        delete_source_token(config_dir, source_id)


class MarketplaceService:
    """Manage BSM Marketplace sources, cached catalogs, and item installs/upgrades."""

    def __init__(
        self,
        app_context: MarketplaceHostProtocol,
        *,
        providers: dict[str, MarketplaceSourceProvider] | None = None,
        cache_ttl_seconds: int = DEFAULT_CATALOG_CACHE_TTL_SECONDS,
        app_version: str | None = None,
        connectivity_check: ConnectivityChecker | None = None,
        credential_store: SourceCredentialStoreProtocol | None = None,
        artifact_handlers: dict[str, ArtifactHandlerProtocol] | None = None,
    ):
        self.app_context = app_context
        self.cache_ttl_seconds = cache_ttl_seconds
        if app_version is not None:
            self.app_version = app_version
        else:
            from .. import __version__ as bsm_version

            self.app_version = bsm_version
        self._connectivity_check = connectivity_check
        self._durable_credentials = credential_store is None
        self._credential_store: SourceCredentialStoreProtocol = (
            credential_store
            if credential_store is not None
            else _DefaultSourceCredentialStore()
        )
        self._artifact_handlers: dict[str, ArtifactHandlerProtocol] = (
            dict(artifact_handlers) if artifact_handlers is not None else {}
        )
        self._providers: dict[str, MarketplaceSourceProvider] = {}
        self._source_locks: dict[str, asyncio.Lock] = {}
        self._theme_install_lock = asyncio.Lock()
        self._plugin_install_lock = asyncio.Lock()
        self._handler_locks: dict[str, asyncio.Lock] = {}
        self._seed_lock = asyncio.Lock()
        self._default_source_checked = False
        if providers is not None:
            for provider in providers.values():
                self.register_provider(provider)
        else:
            from .providers import (
                GitHubSourceProvider,
                HttpCatalogSourceProvider,
                LocalSourceProvider,
            )

            self.register_provider(LocalSourceProvider())
            self.register_provider(GitHubSourceProvider())
            self.register_provider(HttpCatalogSourceProvider())

    @property
    def theme_lock(self) -> asyncio.Lock:
        """Shared lock serializing theme file writes, deletes, and provenance updates."""
        return self._theme_install_lock

    @property
    def plugin_lock(self) -> asyncio.Lock:
        """Shared lock serializing plugin installs, uploads, deletes, and provenance updates."""
        return self._plugin_install_lock

    def register_handler(self, kind: str, handler: ArtifactHandlerProtocol) -> None:
        """Register an artifact handler for ``kind`` (e.g. ``plugin``, ``theme``, or custom)."""
        normalized = kind.strip().lower()
        if not normalized:
            raise UserInputError("Artifact handler kind must be non-empty.")
        self._artifact_handlers[normalized] = handler

    def get_handler(self, kind: str) -> ArtifactHandlerProtocol | None:
        """Return the registered artifact handler for ``kind``, if any."""
        return self._artifact_handlers.get(kind.strip().lower())

    @property
    def registered_kinds(self) -> tuple[str, ...]:
        """Return all artifact kinds registered on this marketplace instance."""
        return tuple(self._artifact_handlers)

    def _handler_lock(self, kind: str) -> asyncio.Lock:
        normalized = kind.strip().lower()
        if normalized == "theme":
            return self._theme_install_lock
        if normalized == "plugin":
            return self._plugin_install_lock
        lock = self._handler_locks.get(normalized)
        if lock is None:
            lock = asyncio.Lock()
            self._handler_locks[normalized] = lock
        return lock

    def validate_item_id(self, kind: str, item_id: str) -> str:
        """Validate ``item_id`` using the registered handler for ``kind``."""
        handler = self.get_handler(kind)
        if handler is not None:
            return handler.validate_id(item_id)
        from .catalog import validate_item_id as _default_validate_item_id

        normalized = kind.strip().lower()
        if normalized not in ("plugin", "theme"):
            raise UserInputError(f"Unsupported artifact kind '{kind}'.")
        return _default_validate_item_id(item_id, normalized)

    def parse_catalog_manifest(
        self,
        payload: Any,
        *,
        default_kind: str = "plugin",
        extra_sections: tuple[tuple[str, str], ...] = (),
    ) -> list[dict[str, Any]]:
        """Parse and validate a catalog manifest across built-in and registered custom kinds."""
        from .catalog import extract_extensible_manifest_items

        parsed: list[dict[str, Any]] = []
        for raw, section_kind in extract_extensible_manifest_items(
            payload, default_kind=default_kind, extra_sections=extra_sections
        ):
            item_kind = str(raw.get("kind") or section_kind).strip().lower()
            raw_id = str(raw.get("id") or raw.get("plugin_id") or "").strip()
            validated_id = self.validate_item_id(item_kind, raw_id)
            parsed.append({**raw, "id": validated_id, "kind": item_kind})
        return parsed

    async def list_installed_for_kind(self, kind: str) -> Any:
        """List installed artifacts for any registered ``kind``."""
        handler = self.get_handler(kind)
        if handler is None:
            raise OperationConflictError(
                f"No artifact handler is registered for kind '{kind}'."
            )
        return await handler.list_installed(self.app_context)

    async def install_artifact(
        self,
        kind: str,
        *,
        item_id: str,
        artifact_path: Path,
        filename: str,
        overwrite: bool = False,
        max_bytes: int = DEFAULT_PLUGIN_UPLOAD_BYTES,
    ) -> Any:
        """Validate and install a staged artifact through the handler registered for ``kind``."""
        handler = self.get_handler(kind)
        if handler is None:
            raise OperationConflictError(
                f"No artifact handler is registered for kind '{kind}'."
            )
        handler.validate_id(item_id)
        async with self._handler_lock(kind):
            return await handler.install(
                host=self.app_context,
                artifact_path=artifact_path,
                filename=filename,
                overwrite=overwrite,
                max_bytes=max_bytes,
            )

    def _source_lock(self, source_id: str) -> asyncio.Lock:
        lock = self._source_locks.get(source_id)
        if lock is None:
            lock = asyncio.Lock()
            self._source_locks[source_id] = lock
        return lock

    def register_provider(self, provider: MarketplaceSourceProvider) -> None:
        """Register a source provider by its ``source_type`` key."""
        self._providers[provider.source_type] = provider

    def get_provider(self, source_type: str) -> MarketplaceSourceProvider:
        """Return the registered provider for ``source_type``."""
        provider = self._providers.get(source_type)
        if provider is None:
            raise UserInputError(
                f"Unsupported marketplace source type '{source_type}'."
            )
        return provider

    @property
    def _config_dir(self) -> str:
        return str(self.app_context.settings.config_dir)

    async def _check_connectivity(self) -> None:
        if self._connectivity_check is not None:
            ok = await self._connectivity_check()
            if not ok:
                raise InternetConnectivityError("Internet connectivity check failed.")
            return
        await system_base.check_internet_connectivity()

    def _requires_internet(
        self, source_type: str, *, allow_insecure: bool = False
    ) -> bool:
        """Return True when contacting ``source_type`` requires public internet access."""
        if source_type == "local":
            return False
        if source_type == "http_catalog" and allow_insecure:
            return False
        provider = self._providers.get(source_type)
        if provider is not None and getattr(provider, "allow_insecure_local", False):
            return False
        return True

    async def _ensure_internet_connectivity(
        self, source_type: str, *, allow_insecure: bool = False
    ) -> None:
        """Probe internet connectivity before remote marketplace operations."""
        if not self._requires_internet(source_type, allow_insecure=allow_insecure):
            return
        await self._check_connectivity()

    async def _apply_token(self, source_id: str, token: str | None) -> None:
        if token is None:
            await run_in_thread(
                self._credential_store.delete_token, self._config_dir, source_id
            )
        else:
            await run_in_thread(
                self._credential_store.save_token, self._config_dir, source_id, token
            )

    async def _recover_credential(
        self, source_id: str, mutation: CredentialMutation
    ) -> None:
        async with self.app_context.storage.transaction() as session:
            record = await self.app_context.storage.marketplace_repo.get_source(
                session, source_id
            )
            state = (
                record is not None,
                record.credential_revision if record is not None else None,
            )
        if state == (mutation.next_exists, mutation.next_revision):
            token = mutation.next_token
        elif state == (mutation.previous_exists, mutation.previous_revision):
            token = mutation.previous_token
        else:
            raise ConfigurationError(
                "Marketplace credential transaction does not match database state."
            )
        await self._apply_token(source_id, token)
        await run_in_thread(remove_credential_journal, self._config_dir, source_id)

    async def _recover_credentials_locked(self) -> None:
        if self._durable_credentials:
            journals = await run_in_thread(read_credential_journals, self._config_dir)
            for source_id, mutation in journals.items():
                await self._recover_credential(source_id, mutation)

    async def recover_credentials(self) -> None:
        """Resolve incomplete credential transactions before sources can be used."""
        if self._durable_credentials:
            async with self.app_context.storage.write_lock:
                await self._recover_credentials_locked()

    @asynccontextmanager
    async def _source_transaction(
        self,
    ) -> AsyncIterator[
        tuple[
            AsyncSession,
            Callable[
                [str, MarketplaceSource | None, bool, str | None, str | None],
                Awaitable[None],
            ],
        ]
    ]:
        """Serialize metadata commit and credential journal finalization."""
        async with self.app_context.storage.write_lock:
            await self._recover_credentials_locked()
            pending: tuple[str, CredentialMutation] | None = None

            async def stage(
                source_id: str,
                previous: MarketplaceSource | None,
                next_exists: bool,
                next_revision: str | None,
                token: str | None,
            ) -> None:
                nonlocal pending
                previous_token = await run_in_thread(
                    self._credential_store.load_token, self._config_dir, source_id
                )
                mutation = CredentialMutation(
                    previous_exists=previous is not None,
                    previous_revision=(
                        previous.credential_revision if previous is not None else None
                    ),
                    previous_token=previous_token,
                    next_exists=next_exists,
                    next_revision=next_revision,
                    next_token=token,
                )
                if self._durable_credentials:
                    await run_in_thread(
                        write_credential_journal, self._config_dir, source_id, mutation
                    )
                pending = (source_id, mutation)
                await self._apply_token(source_id, token)

            try:
                storage = self.app_context.storage
                transaction = (
                    storage.transaction(durable=True)
                    if self._durable_credentials
                    else storage.transaction()
                )
                async with transaction as session:
                    yield session, stage
            except BaseException:
                if pending is not None:
                    source_id, mutation = pending
                    try:
                        if self._durable_credentials:
                            await self._recover_credential(source_id, mutation)
                        else:
                            await self._apply_token(source_id, mutation.previous_token)
                    except Exception:
                        logger.exception(
                            "Failed to recover marketplace credential transaction for source '%s'.",
                            source_id,
                        )
                raise
            else:
                if pending is not None and self._durable_credentials:
                    await run_in_thread(
                        remove_credential_journal, self._config_dir, pending[0]
                    )

    async def ensure_default_source(self) -> bool:
        """Ensure the built-in ``DMedina559/bsm-market`` source exists unless disabled in settings."""
        await self.recover_credentials()
        if self._default_source_checked:
            return False
        async with self._seed_lock:
            if self._default_source_checked:
                return False
            if not self.app_context.settings.get(
                "marketplace.seed_default_source", True
            ):
                self._default_source_checked = True
                return False

            created = False
            async with self.app_context.storage.write_lock:
                async with self.app_context.storage.transaction() as session:
                    repo = self.app_context.storage.marketplace_repo
                    existing = await repo.list_sources(session)
                    already_present = any(
                        src.name == DEFAULT_MARKETPLACE_SOURCE_NAME
                        or _is_default_source(src)
                        for src in existing
                    )
                    if not already_present:
                        await repo.create_source(
                            session,
                            name=DEFAULT_MARKETPLACE_SOURCE_NAME,
                            source_type="github",
                            mode="catalog",
                            location=DEFAULT_MARKETPLACE_SOURCE_REPO,
                            ref=None,
                            enabled=True,
                            allow_insecure=False,
                            has_credentials=False,
                        )
                        created = True

            self._default_source_checked = True
            return created

    async def list_sources(self) -> list[dict[str, Any]]:
        """Return all configured marketplace sources without exposing secrets."""
        await self.ensure_default_source()
        async with self.app_context.storage.transaction() as session:
            sources = await self.app_context.storage.marketplace_repo.list_sources(
                session
            )
            return [_source_to_dict(s) for s in sources]

    async def get_source(self, source_id: str) -> dict[str, Any]:
        """Return metadata for a single configured marketplace source."""
        await self.recover_credentials()
        async with self.app_context.storage.transaction() as session:
            source = await self.app_context.storage.marketplace_repo.get_source(
                session, source_id
            )
            payload = _source_to_dict(source) if source is not None else None
        if payload is None:
            raise ResourceNotFoundError(f"Marketplace source '{source_id}' not found.")
        return payload

    async def create_source(
        self,
        *,
        name: str,
        source_type: SourceType,
        mode: SourceMode,
        location: str,
        ref: str | None = None,
        enabled: bool = True,
        allow_insecure: bool = False,
        token: str | None = None,
        sync_immediately: bool = True,
    ) -> dict[str, Any]:
        """Validate, persist, and optionally sync a new marketplace source."""
        await self.recover_credentials()
        cleaned_name = name.strip()
        if not cleaned_name:
            raise UserInputError("Marketplace source name cannot be empty.")
        provider = self.get_provider(source_type)
        effective_insecure = (
            bool(allow_insecure) if source_type == "http_catalog" else False
        )
        normalized_location = await run_in_thread(
            provider.validate_location,
            location,
            mode,
            allow_insecure=effective_insecure,
        )
        cleaned_ref = ref.strip() if isinstance(ref, str) and ref.strip() else None
        if cleaned_ref is not None and source_type == "github":
            cleaned_ref = validate_git_ref(cleaned_ref)
        cleaned_token = (
            token.strip() if isinstance(token, str) and token.strip() else None
        )
        has_token = bool(cleaned_token)

        async with self.app_context.storage.transaction() as session:
            existing = (
                await self.app_context.storage.marketplace_repo.get_source_by_name(
                    session, cleaned_name
                )
            )
        if existing is not None:
            raise OperationConflictError(
                f"A BSM Marketplace source named '{cleaned_name}' already exists."
            )

        prefetched_catalog: list[dict[str, Any]] | None = None
        prefetched_etag: str | None = None
        prefetched_at: datetime | None = None
        if sync_immediately and enabled:
            await self._ensure_internet_connectivity(
                source_type, allow_insecure=effective_insecure
            )
            probe_snapshot = SourceSnapshot(
                id="__probe__",
                name=cleaned_name,
                source_type=source_type,
                mode=mode,
                location=normalized_location,
                ref=cleaned_ref,
                enabled=enabled,
                allow_insecure=effective_insecure,
                has_credentials=has_token,
            )
            fetch_result = await provider.fetch_catalog(
                probe_snapshot, token=cleaned_token, etag=None
            )
            prefetched_catalog = [
                entry.model_dump(mode="json") for entry in fetch_result.entries
            ]
            prefetched_etag = fetch_result.etag
            prefetched_at = datetime.now(timezone.utc)

        async def persist() -> str:
            async with self._source_transaction() as (session, stage):
                repo = self.app_context.storage.marketplace_repo
                existing = await repo.get_source_by_name(session, cleaned_name)
                if existing is not None:
                    raise OperationConflictError(
                        f"A BSM Marketplace source named '{cleaned_name}' already exists."
                    )
                revision = uuid4().hex if cleaned_token is not None else None
                record = await repo.create_source(
                    session,
                    name=cleaned_name,
                    source_type=source_type,
                    mode=mode,
                    location=normalized_location,
                    ref=cleaned_ref,
                    enabled=enabled,
                    allow_insecure=effective_insecure,
                    has_credentials=has_token,
                    credential_revision=revision,
                )
                source_id: str = record.id
                if prefetched_catalog is not None:
                    await repo.save_sync_state(
                        session,
                        source_id,
                        etag=prefetched_etag,
                        cached_catalog=prefetched_catalog,
                        last_synced_at=prefetched_at,
                        last_error=None,
                    )
                if cleaned_token is not None:
                    await stage(source_id, None, True, revision, cleaned_token)
            return source_id

        source_id = await _finish_source_mutation(persist())
        return await self.get_source(source_id)

    async def update_source(
        self,
        source_id: str,
        *,
        name: str | None = None,
        mode: SourceMode | None = None,
        location: str | None = None,
        ref: str | None = None,
        clear_ref: bool = False,
        enabled: bool | None = None,
        allow_insecure: bool | None = None,
        token: str | None = None,
        clear_token: bool = False,
    ) -> dict[str, Any]:
        """Update an existing marketplace source and its optional authentication token."""
        if clear_token and token is not None and token.strip():
            raise UserInputError("Cannot provide both 'token' and 'clear_token=true'.")
        if clear_ref and ref is not None and ref.strip():
            raise UserInputError("Cannot provide both 'ref' and 'clear_ref=true'.")

        async with self._source_lock(source_id):
            await self.recover_credentials()
            async with self.app_context.storage.transaction() as session:
                existing = await self.app_context.storage.marketplace_repo.get_source(
                    session, source_id
                )
                snapshot = (
                    SourceSnapshot.from_orm(existing) if existing is not None else None
                )
            if snapshot is None:
                raise ResourceNotFoundError(
                    f"Marketplace source '{source_id}' not found."
                )

            cleaned_name: str | None = None
            if name is not None:
                cleaned_name = name.strip()
                if not cleaned_name:
                    raise UserInputError("Marketplace source name cannot be empty.")

            effective_mode: SourceMode = mode if mode is not None else snapshot.mode
            effective_insecure = (
                bool(allow_insecure)
                if allow_insecure is not None
                else snapshot.allow_insecure
            )
            if snapshot.source_type != "http_catalog":
                effective_insecure = False

            normalized_location: str | None = None
            if (
                location is not None
                or allow_insecure is not None
                or (mode is not None and mode != snapshot.mode)
            ):
                provider = self.get_provider(snapshot.source_type)
                normalized_location = await run_in_thread(
                    provider.validate_location,
                    location if location is not None else snapshot.location,
                    effective_mode,
                    allow_insecure=effective_insecure,
                )

            if _is_default_source(snapshot):
                if (
                    normalized_location is not None
                    and normalized_location.lower() != snapshot.location.lower()
                ):
                    raise UserInputError(
                        "The default BSM Marketplace repository cannot be changed. "
                        "Disable it or add a new source instead."
                    )
                if mode is not None and mode != snapshot.mode:
                    raise UserInputError(
                        "The default BSM Marketplace source mode cannot be changed."
                    )

            cleaned_ref = ref.strip() if isinstance(ref, str) and ref.strip() else None
            if ref is not None and not cleaned_ref:
                clear_ref = True
            if cleaned_ref is not None and snapshot.source_type == "github":
                cleaned_ref = validate_git_ref(cleaned_ref)

            has_creds: bool | None = None
            cleaned_token = (
                token.strip() if isinstance(token, str) and token.strip() else None
            )
            if (
                normalized_location is not None
                and snapshot.has_credentials
                and not clear_token
                and cleaned_token is None
            ):
                old_scope = _credential_scope_key(
                    snapshot.source_type, snapshot.location
                )
                new_scope = _credential_scope_key(
                    snapshot.source_type, normalized_location
                )
                if old_scope is not None and new_scope != old_scope:
                    raise UserInputError(
                        "Changing an authenticated source's repository or origin requires "
                        "clearing ('clear_token=true') or replacing the stored token."
                    )
            if clear_token:
                has_creds = False
            elif cleaned_token is not None:
                has_creds = True

            async def persist() -> None:
                token_changed = clear_token or cleaned_token is not None
                async with self._source_transaction() as (session, stage):
                    repo = self.app_context.storage.marketplace_repo
                    current = await repo.get_source(session, source_id)
                    if current is None:
                        raise ResourceNotFoundError(
                            f"Marketplace source '{source_id}' not found."
                        )
                    if cleaned_name is not None and cleaned_name != current.name:
                        collision = await repo.get_source_by_name(session, cleaned_name)
                        if collision is not None:
                            raise OperationConflictError(
                                f"A BSM Marketplace source named '{cleaned_name}' already exists."
                            )
                    previous_name = current.name
                    cache_invalidated = (
                        (
                            normalized_location is not None
                            and normalized_location != current.location
                        )
                        or (mode is not None and mode != current.mode)
                        or clear_ref
                        or (cleaned_ref is not None and cleaned_ref != current.ref)
                        or (
                            allow_insecure is not None
                            and effective_insecure != current.allow_insecure
                        )
                        or token_changed
                    )
                    revision = uuid4().hex if token_changed else None
                    if token_changed:
                        await stage(source_id, current, True, revision, cleaned_token)
                    await repo.update_source(
                        session,
                        source_id,
                        name=cleaned_name,
                        mode=mode,
                        location=normalized_location,
                        ref=cleaned_ref,
                        clear_ref=clear_ref,
                        enabled=enabled,
                        allow_insecure=(
                            effective_insecure if allow_insecure is not None else None
                        ),
                        has_credentials=has_creds,
                        clear_cache=cache_invalidated,
                        credential_revision=revision,
                    )
                    if cleaned_name is not None and cleaned_name != previous_name:
                        await repo.update_installation_source_name(
                            session, source_id, cleaned_name
                        )

            await _finish_source_mutation(persist())
            return await self.get_source(source_id)

    async def delete_source(self, source_id: str) -> None:
        """Delete a configured marketplace source and its stored credentials."""
        lock = self._source_lock(source_id)
        async with lock:
            await self.recover_credentials()

            async def persist() -> None:
                async with self._source_transaction() as (session, stage):
                    repo = self.app_context.storage.marketplace_repo
                    existing = await repo.get_source(session, source_id)
                    if existing is None:
                        raise ResourceNotFoundError(
                            f"Marketplace source '{source_id}' not found."
                        )
                    if _is_default_source(existing):
                        raise UserInputError(
                            "The default BSM Marketplace source cannot be deleted. Disable it instead."
                        )
                    await stage(source_id, existing, False, None, None)
                    await repo.delete_source(session, source_id)

            await _finish_source_mutation(persist())
        if self._source_locks.get(source_id) is lock and not lock.locked():
            self._source_locks.pop(source_id, None)

    def _is_cache_fresh(self, source: "MarketplaceSource") -> bool:
        synced = _as_utc(source.last_synced_at)
        if synced is None or source.cached_catalog is None:
            return False
        age = datetime.now(timezone.utc) - synced
        return age < timedelta(seconds=self.cache_ttl_seconds)

    async def sync_source(
        self,
        source_id: str,
        *,
        force: bool = False,
        _skip_connectivity_check: bool = False,
    ) -> dict[str, Any]:
        """Refresh a source's cached catalog metadata."""
        async with self._source_lock(source_id):
            await self.recover_credentials()
            cached_response: dict[str, Any] | None = None
            source_snapshot: SourceSnapshot | None = None
            request_etag: str | None = None
            async with self.app_context.storage.transaction() as session:
                source = await self.app_context.storage.marketplace_repo.get_source(
                    session, source_id
                )
                if source is not None:
                    if not force and self._is_cache_fresh(source):
                        cached_response = _source_to_dict(source)
                    else:
                        request_etag = None if force else source.etag
                        source_snapshot = SourceSnapshot.from_orm(source)
            if cached_response is not None:
                return cached_response
            if source_snapshot is None:
                raise ResourceNotFoundError(
                    f"Marketplace source '{source_id}' not found."
                )
            provider = self.get_provider(source_snapshot.source_type)

            token = await run_in_thread(
                self._credential_store.load_token, self._config_dir, source_id
            )
            now = datetime.now(timezone.utc)
            try:
                if not _skip_connectivity_check:
                    await self._ensure_internet_connectivity(
                        source_snapshot.source_type,
                        allow_insecure=source_snapshot.allow_insecure,
                    )
                result = await provider.fetch_catalog(
                    source_snapshot, token=token, etag=request_etag
                )
            except Exception as error:
                error_msg = str(error) or type(error).__name__
                async with self.app_context.storage.write_lock:
                    async with self.app_context.storage.transaction() as session:
                        await self.app_context.storage.marketplace_repo.save_sync_state(
                            session,
                            source_id,
                            etag=None,
                            cached_catalog=None,
                            last_synced_at=None,
                            last_error=error_msg,
                            update_etag=False,
                        )
                raise

            serialized = (
                None
                if result.not_modified
                else [entry.model_dump(mode="json") for entry in result.entries]
            )
            async with self.app_context.storage.write_lock:
                async with self.app_context.storage.transaction() as session:
                    updated = (
                        await self.app_context.storage.marketplace_repo.save_sync_state(
                            session,
                            source_id,
                            etag=result.etag,
                            cached_catalog=serialized,
                            last_synced_at=now,
                            last_error=None,
                        )
                    )
                    updated_payload = (
                        _source_to_dict(updated) if updated is not None else None
                    )
            if updated_payload is None:
                raise ResourceNotFoundError(
                    f"Marketplace source '{source_id}' not found."
                )
            return updated_payload

    async def sync_all_sources(self, *, force: bool = False) -> list[dict[str, Any]]:
        """Sync all enabled marketplace sources concurrently, isolating per-source failures."""
        sources = await self.list_sources()
        enabled_remote = [
            src
            for src in sources
            if src["enabled"]
            and self._requires_internet(
                src["source_type"],
                allow_insecure=bool(src.get("allow_insecure", False)),
            )
        ]
        internet_error: str | None = None
        if enabled_remote:
            try:
                await self._check_connectivity()
            except InternetConnectivityError as error:
                internet_error = str(error) or "No internet connectivity."
                logger.warning(
                    "Skipping remote marketplace sync; internet connectivity check failed: %s",
                    internet_error,
                )

        semaphore = asyncio.Semaphore(MAX_CONCURRENT_SOURCE_SYNCS)

        async def _sync_one(source: dict[str, Any]) -> dict[str, Any] | None:
            if not source["enabled"]:
                return source
            if internet_error is not None and self._requires_internet(
                source["source_type"],
                allow_insecure=bool(source.get("allow_insecure", False)),
            ):
                async with self._source_lock(source["id"]):
                    async with self.app_context.storage.write_lock:
                        async with self.app_context.storage.transaction() as session:
                            await self.app_context.storage.marketplace_repo.save_sync_state(
                                session,
                                source["id"],
                                etag=None,
                                cached_catalog=None,
                                last_synced_at=None,
                                last_error=internet_error,
                                update_etag=False,
                            )
                try:
                    return await self.get_source(source["id"])
                except ResourceNotFoundError:
                    return None
            async with semaphore:
                try:
                    return await self.sync_source(
                        source["id"], force=force, _skip_connectivity_check=True
                    )
                except Exception as error:
                    logger.warning(
                        "Failed to sync marketplace source '%s': %s",
                        source["name"],
                        error,
                    )
                    try:
                        return await self.get_source(source["id"])
                    except ResourceNotFoundError:
                        return None

        synced = await asyncio.gather(*(_sync_one(src) for src in sources))
        return [item for item in synced if item is not None]

    async def list_installations(self) -> dict[str, dict[str, Any]]:
        """Return a mapping of ``plugin_name`` -> installation provenance dict."""
        async with self.app_context.storage.transaction() as session:
            rows = await self.app_context.storage.marketplace_repo.list_installations(
                session
            )
            return {row.plugin_name: _installation_to_dict(row) for row in rows}

    @staticmethod
    def _installation_record_key(kind: ItemKind, item_id: str) -> str:
        return item_id if kind == "plugin" else f"{kind}:{item_id}"

    async def get_marketplace_catalog(
        self,
        *,
        source_id: str | None = None,
        search: str | None = None,
        kind: ItemKind | None = None,
        allowed_kinds: frozenset[str] | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Return aggregated marketplace items enriched with install/update state."""
        await self.ensure_default_source()
        sources: list["MarketplaceSource"] | None = None
        installations_list: list["MarketplaceInstallation"] | None = None

        if refresh:
            if source_id:
                await self.sync_source(source_id, force=True)
            else:
                await self.sync_all_sources(force=True)
        else:
            # Lazily sync enabled sources that have never been synced or are stale.
            async with self.app_context.storage.transaction() as session:
                repo = self.app_context.storage.marketplace_repo
                all_sources = await repo.list_sources(session)
                stale = [
                    src
                    for src in all_sources
                    if (not source_id or src.id == source_id)
                    and src.enabled
                    and not self._is_cache_fresh(src)
                ]
                if not stale:
                    sources = all_sources
                    installations_list = await repo.list_installations(session)

            if stale:
                stale_remote = [
                    src
                    for src in stale
                    if self._requires_internet(
                        src.source_type,
                        allow_insecure=bool(getattr(src, "allow_insecure", False)),
                    )
                ]
                internet_error: str | None = None
                if stale_remote:
                    try:
                        await self._check_connectivity()
                    except InternetConnectivityError as error:
                        internet_error = str(error) or "No internet connectivity."
                        logger.warning(
                            "Skipping lazy remote marketplace sync; internet connectivity check failed: %s",
                            internet_error,
                        )

                semaphore = asyncio.Semaphore(MAX_CONCURRENT_SOURCE_SYNCS)

                async def _lazy_sync(src: "MarketplaceSource") -> None:
                    if internet_error is not None and self._requires_internet(
                        src.source_type,
                        allow_insecure=bool(getattr(src, "allow_insecure", False)),
                    ):
                        async with self._source_lock(src.id):
                            async with self.app_context.storage.write_lock:
                                async with (
                                    self.app_context.storage.transaction() as session
                                ):
                                    await self.app_context.storage.marketplace_repo.save_sync_state(
                                        session,
                                        src.id,
                                        etag=None,
                                        cached_catalog=None,
                                        last_synced_at=None,
                                        last_error=internet_error,
                                        update_etag=False,
                                    )
                        return
                    async with semaphore:
                        try:
                            await self.sync_source(
                                src.id, force=False, _skip_connectivity_check=True
                            )
                        except Exception as error:
                            logger.warning(
                                "Lazy sync failed for marketplace source '%s': %s",
                                src.name,
                                error,
                            )

                await asyncio.gather(*(_lazy_sync(src) for src in stale))

        if sources is None or installations_list is None:
            async with self.app_context.storage.transaction() as session:
                repo = self.app_context.storage.marketplace_repo
                sources = await repo.list_sources(session)
                installations_list = await repo.list_installations(session)

        installations = {row.plugin_name: row for row in installations_list}
        installations_by_source_key: dict[
            tuple[str, ItemKind, str], "MarketplaceInstallation"
        ] = {}
        for row in installations_list:
            if row.source_id:
                row_kind: ItemKind = (
                    row.plugin_name.split(":", 1)[0]
                    if ":" in row.plugin_name
                    else "plugin"
                )
                installations_by_source_key[
                    (row.source_id, row_kind, row.source_plugin_id)
                ] = row

        plugin_handler = self._artifact_handlers.get("plugin")
        discovered_plugins = (
            await plugin_handler.list_installed(self.app_context)
            if plugin_handler is not None
            else getattr(
                getattr(self.app_context, "plugin_manager", None), "plugin_config", {}
            )
        )
        theme_handler = self._artifact_handlers.get("theme")
        installed_themes = (
            await theme_handler.list_installed(self.app_context)
            if theme_handler is not None
            else {}
        )
        custom_installed_by_kind: dict[str, Any] = {}
        search_lower = search.strip().lower() if search and search.strip() else None

        items: list[dict[str, Any]] = []
        source_summaries: list[dict[str, Any]] = []
        for src in sources:
            if source_id and src.id != source_id:
                continue
            source_summaries.append(_source_to_dict(src))
            if not src.enabled:
                continue
            raw_entries = (
                src.cached_catalog if isinstance(src.cached_catalog, list) else []
            )
            for raw in raw_entries:
                try:
                    entry = CatalogPluginEntry.model_validate(raw)
                except Exception:
                    continue

                if allowed_kinds is not None and entry.kind not in allowed_kinds:
                    continue
                if kind is not None and entry.kind != kind:
                    continue

                if search_lower:
                    haystack = " ".join(
                        [
                            entry.kind,
                            entry.plugin_id,
                            entry.name,
                            entry.description,
                            entry.author,
                            entry.license or "",
                            " ".join(entry.categories),
                            " ".join(entry.tags),
                        ]
                    ).lower()
                    if search_lower not in haystack:
                        continue

                if entry.kind == "theme":
                    inst = installations.get(
                        f"theme:{entry.plugin_id}"
                    ) or installations_by_source_key.get(
                        (src.id, "theme", entry.plugin_id)
                    )
                    resolved_theme_name = (
                        inst.plugin_name[len("theme:") :]
                        if inst is not None and inst.plugin_name.startswith("theme:")
                        else entry.plugin_id
                    )
                    is_installed = resolved_theme_name in installed_themes
                    installed_enabled = is_installed
                    installed_version = inst.installed_version if inst else None
                    has_settings = False
                    has_credentials = False
                elif entry.kind != "plugin":
                    record_key = self._installation_record_key(
                        entry.kind, entry.plugin_id
                    )
                    inst = installations.get(
                        record_key
                    ) or installations_by_source_key.get(
                        (src.id, entry.kind, entry.plugin_id)
                    )
                    prefix = f"{entry.kind}:"
                    resolved_item_id = (
                        inst.plugin_name[len(prefix) :]
                        if inst is not None and inst.plugin_name.startswith(prefix)
                        else entry.plugin_id
                    )
                    handler = self._artifact_handlers.get(entry.kind)
                    if entry.kind not in custom_installed_by_kind:
                        custom_installed_by_kind[entry.kind] = (
                            await handler.list_installed(self.app_context)
                            if handler is not None
                            else {}
                        )
                    installed_map = custom_installed_by_kind[entry.kind]
                    if isinstance(installed_map, dict):
                        installed_cfg = installed_map.get(resolved_item_id)
                        is_installed = installed_cfg is not None
                        installed_enabled = bool(
                            installed_cfg.get("enabled", True)
                            if isinstance(installed_cfg, dict)
                            else installed_cfg
                        )
                        installed_version = (
                            inst.installed_version if inst else None
                        ) or (
                            str(installed_cfg.get("version"))
                            if isinstance(installed_cfg, dict)
                            and installed_cfg.get("version")
                            else None
                        )
                    else:
                        is_installed = resolved_item_id in installed_map
                        installed_enabled = is_installed
                        installed_version = inst.installed_version if inst else None
                    has_settings = False
                    has_credentials = False
                else:
                    inst = installations.get(
                        entry.plugin_id
                    ) or installations_by_source_key.get(
                        (src.id, "plugin", entry.plugin_id)
                    )
                    resolved_plugin_name = (
                        inst.plugin_name if inst is not None else entry.plugin_id
                    )
                    installed_cfg = discovered_plugins.get(resolved_plugin_name)
                    is_installed = installed_cfg is not None
                    installed_enabled = bool(
                        installed_cfg.get("enabled", False)
                        if isinstance(installed_cfg, dict)
                        else installed_cfg
                    )
                    plugin_service = self.app_context.plugin_service
                    has_settings = bool(
                        is_installed
                        and (
                            plugin_service.get_settings(resolved_plugin_name)
                            or (
                                resolved_plugin_name in plugin_service.settings_models
                                and plugin_service.settings_models[
                                    resolved_plugin_name
                                ].model_fields
                            )
                        )
                    )
                    has_credentials = bool(
                        is_installed
                        and resolved_plugin_name in plugin_service.credentials_models
                        and plugin_service.credentials_models[
                            resolved_plugin_name
                        ].model_fields
                    )
                    installed_version = (inst.installed_version if inst else None) or (
                        str(installed_cfg.get("version"))
                        if isinstance(installed_cfg, dict)
                        and installed_cfg.get("version")
                        else None
                    )
                installed_from_this_source = bool(
                    inst is not None and inst.source_id == src.id
                )
                update_avail = bool(
                    is_installed
                    and is_update_available(
                        installed_version,
                        entry.version,
                        installed_ref=inst.installed_ref if inst else None,
                        available_ref=entry.ref,
                    )
                )
                bsm_compatible = is_version_compatible(
                    self.app_version, entry.min_bsm_version
                )
                api_compat_status = "compatible"
                api_compat_message: str | None = None
                plugin_api_ok = True
                if entry.kind == "plugin":
                    if entry.plugin_api_version is not None:
                        checker = getattr(
                            self.app_context.plugin_manager,
                            "check_api_version_compatibility",
                            None,
                        )
                        if callable(checker):
                            compat = checker(entry.plugin_api_version)
                            api_compat_status = compat.status
                            api_compat_message = compat.reason
                            plugin_api_ok = compat.compatible
                        else:
                            api_compat_status = "unknown"
                    else:
                        api_compat_status = "unknown"
                compatible = bsm_compatible and plugin_api_ok

                items.append(
                    {
                        "kind": entry.kind,
                        "source_id": src.id,
                        "source_name": src.name,
                        "source_type": src.source_type,
                        "plugin_id": entry.plugin_id,
                        "name": entry.name,
                        "version": entry.version,
                        "description": entry.description,
                        "author": entry.author,
                        "artifact_type": entry.artifact_type,
                        "ref": entry.ref,
                        "sha256": entry.sha256,
                        "min_bsm_version": entry.min_bsm_version,
                        "plugin_api_version": entry.plugin_api_version,
                        "api_compatibility": api_compat_status,
                        "api_compatibility_message": api_compat_message,
                        "compatible": compatible,
                        "permissions": entry.permissions,
                        "homepage": entry.homepage,
                        "repository": entry.repository,
                        "license": entry.license,
                        "license_url": entry.license_url,
                        "categories": entry.categories,
                        "tags": entry.tags,
                        "release_notes": entry.release_notes,
                        "preview_colors": entry.preview_colors,
                        "installed": is_installed,
                        "installed_version": installed_version,
                        "installed_enabled": installed_enabled,
                        "installed_from_this_source": installed_from_this_source,
                        "update_available": update_avail,
                        "has_settings": has_settings,
                        "has_credentials": has_credentials,
                    }
                )

        return {
            "bsm_version": self.app_version,
            "sources": source_summaries,
            "plugins": items,
        }

    async def install_from_source(
        self,
        source_id: str,
        plugin_id: str,
        *,
        kind: ItemKind | None = None,
        overwrite: bool = False,
        force: bool = False,
        enable: bool = False,
        authorize_kind: Callable[[ItemKind], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Download, validate, and install a plugin or theme from a configured source."""
        await self.recover_credentials()
        if kind is not None and authorize_kind is not None:
            await authorize_kind(kind)

        async with self.app_context.storage.transaction() as session:
            source = await self.app_context.storage.marketplace_repo.get_source(
                session, source_id
            )
            if source is not None and not source.enabled:
                raise UserInputError(
                    f"Marketplace source '{source.name}' is disabled. Enable it before installing."
                )
            needs_sync = source is not None and source.cached_catalog is None
        if source is None:
            raise ResourceNotFoundError(f"Marketplace source '{source_id}' not found.")

        if needs_sync:
            await self.sync_source(source_id, force=True)

        matches: list[CatalogPluginEntry] = []
        source_snapshot: SourceSnapshot | None = None
        token: str | None = None
        async with self._source_lock(source_id):
            await self.recover_credentials()
            async with self.app_context.storage.transaction() as session:
                source = await self.app_context.storage.marketplace_repo.get_source(
                    session, source_id
                )
                if source is not None:
                    if not source.enabled:
                        raise UserInputError(
                            f"Marketplace source '{source.name}' is disabled. Enable it before installing."
                        )
                    raw_entries = (
                        source.cached_catalog
                        if isinstance(source.cached_catalog, list)
                        else []
                    )
                    for raw in raw_entries:
                        try:
                            candidate = CatalogPluginEntry.model_validate(raw)
                        except Exception:
                            continue
                        if candidate.plugin_id == plugin_id and (
                            kind is None or candidate.kind == kind
                        ):
                            matches.append(candidate)
                    source_snapshot = SourceSnapshot.from_orm(source)
            if source_snapshot is not None:
                token = await run_in_thread(
                    self._credential_store.load_token, self._config_dir, source_id
                )
        if source_snapshot is None:
            raise ResourceNotFoundError(f"Marketplace source '{source_id}' not found.")
        if not matches:
            raise ResourceNotFoundError(
                f"Item '{plugin_id}' not found in source '{source_snapshot.name}'."
            )
        if kind is None and len({m.kind for m in matches}) > 1:
            raise UserInputError(
                f"Item '{plugin_id}' matches both a plugin and a theme in source '{source_snapshot.name}'. "
                "Specify 'kind' ('plugin' or 'theme') to disambiguate."
            )
        target_entry = matches[0]

        if kind is None and authorize_kind is not None:
            await authorize_kind(target_entry.kind)

        if not force and not is_version_compatible(
            self.app_version, target_entry.min_bsm_version
        ):
            raise UserInputError(
                f"Item '{plugin_id}' requires BSM >= {target_entry.min_bsm_version} "
                f"(current: {self.app_version}). Pass force=true to install anyway."
            )

        if (
            target_entry.kind == "plugin"
            and target_entry.plugin_api_version is not None
        ):
            checker = getattr(
                self.app_context.plugin_manager,
                "check_api_version_compatibility",
                None,
            )
            if callable(checker):
                api_compat = checker(target_entry.plugin_api_version)
                if not api_compat.compatible:
                    raise UserInputError(
                        api_compat.reason
                        or (
                            f"Plugin '{plugin_id}' declares incompatible Plugin API "
                            f"'{target_entry.plugin_api_version}'."
                        )
                    )

        provider = self.get_provider(source_snapshot.source_type)
        await self._ensure_internet_connectivity(
            source_snapshot.source_type,
            allow_insecure=source_snapshot.allow_insecure,
        )
        if target_entry.kind == "theme":
            max_bytes = int(
                self.app_context.settings.get(
                    "web.max_theme_upload_bytes", DEFAULT_THEME_UPLOAD_BYTES
                )
            )
        else:
            max_bytes = int(
                self.app_context.settings.get(
                    "web.max_plugin_upload_bytes", DEFAULT_PLUGIN_UPLOAD_BYTES
                )
            )

        staging_dir = Path(tempfile.mkdtemp(prefix="bsm-source-dl-"))
        try:
            artifact = await provider.download_artifact(
                source_snapshot,
                target_entry,
                staging_dir,
                token=token,
                max_bytes=max_bytes,
            )
            if target_entry.kind == "theme":
                theme_handler = self._artifact_handlers.get("theme")
                if theme_handler is None:
                    raise OperationConflictError(
                        "No theme artifact handler is registered for this marketplace."
                    )

                async with self._theme_install_lock:
                    theme_name = await theme_handler.install(
                        host=self.app_context,
                        artifact_path=artifact.path,
                        filename=artifact.filename,
                        overwrite=overwrite,
                        max_bytes=max_bytes,
                    )
                    recorded_source_name = source_snapshot.name
                    async with self.app_context.storage.write_lock:
                        async with self.app_context.storage.transaction() as session:
                            repo = self.app_context.storage.marketplace_repo
                            current_source = await repo.get_source(
                                session, source_snapshot.id
                            )
                            if _source_matches_snapshot(
                                current_source, source_snapshot
                            ):
                                assert current_source is not None
                                recorded_source_name = current_source.name
                                await repo.upsert_installation(
                                    session,
                                    plugin_name=f"theme:{theme_name}",
                                    source_id=source_snapshot.id,
                                    source_name=recorded_source_name,
                                    source_plugin_id=target_entry.plugin_id,
                                    installed_version=target_entry.version,
                                    installed_ref=artifact.resolved_ref,
                                    sha256=artifact.sha256,
                                )
                            else:
                                await repo.delete_installation(
                                    session, f"theme:{theme_name}"
                                )
                return {
                    "status": "success",
                    "kind": "theme",
                    "plugin_name": theme_name,
                    "plugin_type": "theme",
                    "source": "user",
                    "overrides_builtin": False,
                    "version": target_entry.version,
                    "author": target_entry.author,
                    "description": target_entry.description,
                    "permissions": [],
                    "enabled": True,
                    "message": f"Installed theme '{theme_name}' v{target_entry.version}.",
                    "source_id": source_snapshot.id,
                    "source_name": recorded_source_name,
                    "source_plugin_id": target_entry.plugin_id,
                    "sha256": artifact.sha256,
                }

            if target_entry.kind not in {"plugin", "theme"}:
                handler = self.get_handler(target_entry.kind)
                if handler is None:
                    raise OperationConflictError(
                        f"No artifact handler is registered for kind '{target_entry.kind}'."
                    )
                handler.validate_id(target_entry.plugin_id)
                async with self._handler_lock(target_entry.kind):
                    custom_result = await handler.install(
                        host=self.app_context,
                        artifact_path=artifact.path,
                        filename=artifact.filename,
                        overwrite=overwrite,
                        max_bytes=max_bytes,
                    )
                    if isinstance(custom_result, dict):
                        result_payload = dict(custom_result)
                        installed_id = str(
                            custom_result.get("item_id")
                            or custom_result.get("plugin_name")
                            or target_entry.plugin_id
                        )
                    elif hasattr(custom_result, "model_dump"):
                        result_payload = custom_result.model_dump(mode="json")
                        installed_id = str(
                            result_payload.get("item_id")
                            or result_payload.get("plugin_name")
                            or target_entry.plugin_id
                        )
                    elif isinstance(custom_result, str) and custom_result.strip():
                        result_payload = {"item_id": custom_result.strip()}
                        installed_id = custom_result.strip()
                    else:
                        result_payload = {}
                        installed_id = str(
                            getattr(custom_result, "item_id", None)
                            or getattr(custom_result, "plugin_name", None)
                            or target_entry.plugin_id
                        )
                    recorded_source_name = source_snapshot.name
                    async with self.app_context.storage.write_lock:
                        async with self.app_context.storage.transaction() as session:
                            repo = self.app_context.storage.marketplace_repo
                            current_source = await repo.get_source(
                                session, source_snapshot.id
                            )
                            if _source_matches_snapshot(
                                current_source, source_snapshot
                            ):
                                assert current_source is not None
                                recorded_source_name = current_source.name
                                await repo.upsert_installation(
                                    session,
                                    plugin_name=self._installation_record_key(
                                        target_entry.kind, installed_id
                                    ),
                                    source_id=source_snapshot.id,
                                    source_name=recorded_source_name,
                                    source_plugin_id=target_entry.plugin_id,
                                    installed_version=target_entry.version,
                                    installed_ref=artifact.resolved_ref,
                                    sha256=artifact.sha256,
                                )
                            else:
                                await repo.delete_installation(
                                    session,
                                    self._installation_record_key(
                                        target_entry.kind, installed_id
                                    ),
                                )
                return {
                    **result_payload,
                    "status": "success",
                    "kind": target_entry.kind,
                    "item_id": installed_id,
                    "plugin_name": installed_id,
                    "version": target_entry.version,
                    "author": target_entry.author,
                    "description": target_entry.description,
                    "source_id": source_snapshot.id,
                    "source_name": recorded_source_name,
                    "source_plugin_id": target_entry.plugin_id,
                    "sha256": artifact.sha256,
                }

            recorded_source_name = source_snapshot.name
            plugin_handler = self._artifact_handlers.get("plugin")
            if plugin_handler is None:
                raise OperationConflictError(
                    "No plugin artifact handler is registered for this marketplace."
                )
            async with self._plugin_install_lock:
                upload_result = await plugin_handler.install(
                    host=self.app_context,
                    artifact_path=artifact.path,
                    filename=artifact.filename,
                    overwrite=overwrite,
                    max_bytes=max_bytes,
                )

                async with self.app_context.storage.write_lock:
                    async with self.app_context.storage.transaction() as session:
                        repo = self.app_context.storage.marketplace_repo
                        current_source = await repo.get_source(
                            session, source_snapshot.id
                        )
                        if _source_matches_snapshot(current_source, source_snapshot):
                            assert current_source is not None
                            recorded_source_name = current_source.name
                            await repo.upsert_installation(
                                session,
                                plugin_name=upload_result.plugin_name,
                                source_id=source_snapshot.id,
                                source_name=recorded_source_name,
                                source_plugin_id=target_entry.plugin_id,
                                installed_version=upload_result.version
                                or target_entry.version,
                                installed_ref=artifact.resolved_ref,
                                sha256=artifact.sha256,
                            )
                        else:
                            await repo.delete_installation(
                                session, upload_result.plugin_name
                            )
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

        enabled_state = bool(upload_result.enabled)
        if enable and not enabled_state:
            enabled_ok = await self.app_context.plugin_manager.enable_plugin(
                upload_result.plugin_name, load_immediately=True
            )
            cfg = self.app_context.plugin_manager.plugin_config.get(
                upload_result.plugin_name
            )
            enabled_state = bool(
                enabled_ok
                and (cfg.get("enabled", False) if isinstance(cfg, dict) else cfg)
            )

        return {
            **upload_result.model_dump(mode="json"),
            "kind": "plugin",
            "enabled": enabled_state,
            "source_id": source_snapshot.id,
            "source_name": recorded_source_name,
            "source_plugin_id": target_entry.plugin_id,
            "sha256": artifact.sha256,
        }

    async def upgrade_plugin(
        self,
        plugin_name: str,
        *,
        kind: ItemKind | None = None,
        force: bool = False,
        authorize_kind: Callable[[ItemKind], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Upgrade a tracked plugin or theme from its configured source."""
        if kind is not None and authorize_kind is not None:
            await authorize_kind(kind)

        resolved_kind: ItemKind = kind or "plugin"
        async with self.app_context.storage.transaction() as session:
            repo = self.app_context.storage.marketplace_repo
            if kind is not None:
                inst = await repo.get_installation(
                    session, self._installation_record_key(kind, plugin_name)
                )
            else:
                candidate_kinds = list(
                    dict.fromkeys(("plugin", "theme", *self._artifact_handlers.keys()))
                )
                matches: list[tuple[ItemKind, "MarketplaceInstallation"]] = []
                for candidate_kind in candidate_kinds:
                    found = await repo.get_installation(
                        session,
                        self._installation_record_key(candidate_kind, plugin_name),
                    )
                    if found is not None:
                        matches.append((candidate_kind, found))
                if len(matches) > 1:
                    matched_kinds = ", ".join(f"'{k}'" for k, _ in matches)
                    raise UserInputError(
                        f"Multiple tracked items named '{plugin_name}' exist ({matched_kinds}). "
                        "Specify 'kind' to upgrade."
                    )
                if len(matches) == 1:
                    resolved_kind, inst = matches[0]
                else:
                    inst = None
        if inst is None:
            raise ResourceNotFoundError(
                f"Item '{plugin_name}' was not installed from a tracked marketplace source."
            )

        if kind is None and authorize_kind is not None:
            await authorize_kind(resolved_kind)

        if not inst.source_id:
            raise UserInputError(
                f"Original source '{inst.source_name or 'unknown'}' for '{plugin_name}' no longer exists."
            )
        source_id = inst.source_id
        source_plugin_id = inst.source_plugin_id

        await self.sync_source(source_id, force=True)
        return await self.install_from_source(
            source_id,
            source_plugin_id,
            kind=resolved_kind,
            overwrite=True,
            force=force,
        )
