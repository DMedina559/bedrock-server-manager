"""Service coordinating BSM Marketplace sources, catalog caching, and installation."""

from __future__ import annotations

import logging
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import __version__ as BSM_VERSION
from ..error import UserInputError
from ..plugins.installer import install_uploaded_plugin
from ..utils.threads import run_in_thread
from ..web.middleware.upload_limit import DEFAULT_PLUGIN_UPLOAD_BYTES
from .credentials import (
    delete_source_token,
    load_source_token,
    save_source_token,
)
from .models import CatalogPluginEntry, ItemKind, SourceMode, SourceType
from .providers import (
    GitHubSourceProvider,
    HttpCatalogSourceProvider,
    LocalSourceProvider,
    MarketplaceSourceProvider,
)
from .security import is_update_available, is_version_compatible

if TYPE_CHECKING:
    from ..context import AppContext
    from ..db.models import MarketplaceInstallation, MarketplaceSource

logger = logging.getLogger(__name__)

DEFAULT_CATALOG_CACHE_TTL_SECONDS = 900  # 15 minutes


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _source_to_dict(source: "MarketplaceSource") -> dict[str, Any]:
    cached = source.cached_catalog if isinstance(source.cached_catalog, list) else []
    synced = _as_utc(source.last_synced_at)
    return {
        "id": source.id,
        "name": source.name,
        "source_type": source.source_type,
        "mode": source.mode,
        "location": source.location,
        "ref": source.ref,
        "enabled": bool(source.enabled),
        "allow_insecure": bool(getattr(source, "allow_insecure", False)),
        "has_credentials": bool(source.has_credentials),
        "plugin_count": len(cached),
        "last_synced_at": synced.isoformat() if synced else None,
        "last_error": source.last_error,
    }


def _installation_to_dict(inst: "MarketplaceInstallation") -> dict[str, Any]:
    installed_at = _as_utc(inst.installed_at)
    updated_at = _as_utc(inst.updated_at)
    return {
        "plugin_name": inst.plugin_name,
        "source_id": inst.source_id,
        "source_name": inst.source_name,
        "source_plugin_id": inst.source_plugin_id,
        "installed_version": inst.installed_version,
        "installed_ref": inst.installed_ref,
        "sha256": inst.sha256,
        "installed_at": installed_at.isoformat() if installed_at else None,
        "updated_at": updated_at.isoformat() if updated_at else None,
    }


class MarketplaceService:
    """Manage BSM Marketplace sources, cached catalogs, and item installs/upgrades."""

    def __init__(
        self,
        app_context: "AppContext",
        *,
        providers: dict[str, MarketplaceSourceProvider] | None = None,
        cache_ttl_seconds: int = DEFAULT_CATALOG_CACHE_TTL_SECONDS,
    ):
        self.app_context = app_context
        self.cache_ttl_seconds = cache_ttl_seconds
        self._providers: dict[str, MarketplaceSourceProvider] = {}
        if providers is not None:
            for provider in providers.values():
                self.register_provider(provider)
        else:
            self.register_provider(LocalSourceProvider())
            self.register_provider(GitHubSourceProvider())
            self.register_provider(HttpCatalogSourceProvider())

    def register_provider(self, provider: MarketplaceSourceProvider) -> None:
        """Register a source provider by its ``source_type`` key."""
        self._providers[provider.source_type] = provider

    def get_provider(self, source_type: str) -> MarketplaceSourceProvider:
        """Return the registered provider for ``source_type``."""
        provider = self._providers.get(source_type)
        if provider is None:
            raise UserInputError(f"Unsupported plugin source type '{source_type}'.")
        return provider

    @property
    def _config_dir(self) -> str:
        return self.app_context.settings.config_dir

    async def list_sources(self) -> list[dict[str, Any]]:
        """Return all configured plugin sources without exposing secrets."""
        async with self.app_context.storage.transaction() as session:
            sources = await self.app_context.storage.marketplace_repo.list_sources(
                session
            )
            return [_source_to_dict(s) for s in sources]

    async def get_source(self, source_id: str) -> dict[str, Any]:
        """Return metadata for a single configured plugin source."""
        async with self.app_context.storage.transaction() as session:
            source = await self.app_context.storage.marketplace_repo.get_source(
                session, source_id
            )
            payload = _source_to_dict(source) if source is not None else None
        if payload is None:
            raise FileNotFoundError(f"Plugin source '{source_id}' not found.")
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
        """Validate, persist, and optionally sync a new plugin source."""
        cleaned_name = name.strip()
        if not cleaned_name:
            raise UserInputError("Plugin source name cannot be empty.")
        provider = self.get_provider(source_type)
        effective_insecure = (
            bool(allow_insecure) if source_type == "http_catalog" else False
        )
        normalized_location = provider.validate_location(
            location, mode, allow_insecure=effective_insecure
        )
        cleaned_ref = ref.strip() if isinstance(ref, str) and ref.strip() else None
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
            raise FileExistsError(
                f"A BSM Marketplace source named '{cleaned_name}' already exists."
            )

        prefetched_catalog: list[dict[str, Any]] | None = None
        prefetched_etag: str | None = None
        prefetched_at: datetime | None = None
        if sync_immediately and enabled:
            from ..db.models import MarketplaceSource

            probe_source = MarketplaceSource(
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
            try:
                fetch_result = await provider.fetch_catalog(
                    probe_source, token=cleaned_token, etag=None
                )
            except UserInputError:
                raise
            except Exception as error:
                raise UserInputError(
                    f"Could not validate BSM Marketplace source '{cleaned_name}': {error}"
                ) from error
            prefetched_catalog = [
                entry.model_dump(mode="json") for entry in fetch_result.entries
            ]
            prefetched_etag = fetch_result.etag
            prefetched_at = datetime.now(timezone.utc)

        source_id: str | None = None
        async with self.app_context.storage.write_lock:
            async with self.app_context.storage.transaction() as session:
                existing = (
                    await self.app_context.storage.marketplace_repo.get_source_by_name(
                        session, cleaned_name
                    )
                )
                if existing is None:
                    record = (
                        await self.app_context.storage.marketplace_repo.create_source(
                            session,
                            name=cleaned_name,
                            source_type=source_type,
                            mode=mode,
                            location=normalized_location,
                            ref=cleaned_ref,
                            enabled=enabled,
                            allow_insecure=effective_insecure,
                            has_credentials=has_token,
                        )
                    )
                    source_id = record.id
                    if prefetched_catalog is not None:
                        await self.app_context.storage.marketplace_repo.save_sync_state(
                            session,
                            source_id,
                            etag=prefetched_etag,
                            cached_catalog=prefetched_catalog,
                            last_synced_at=prefetched_at,
                            last_error=None,
                        )

        if source_id is None:
            raise FileExistsError(
                f"A BSM Marketplace source named '{cleaned_name}' already exists."
            )

        if has_token and cleaned_token is not None:
            try:
                await run_in_thread(
                    save_source_token, self._config_dir, source_id, cleaned_token
                )
            except BaseException:
                # Roll back DB row if private credential write fails.
                async with self.app_context.storage.write_lock:
                    async with self.app_context.storage.transaction() as session:
                        await self.app_context.storage.marketplace_repo.delete_source(
                            session, source_id
                        )
                raise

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
        """Update an existing plugin source and its optional authentication token."""
        not_found = False
        name_conflict: str | None = None
        async with self.app_context.storage.write_lock:
            async with self.app_context.storage.transaction() as session:
                repo = self.app_context.storage.marketplace_repo
                existing = await repo.get_source(session, source_id)
                if existing is None:
                    not_found = True
                else:
                    cleaned_name = None
                    if name is not None:
                        cleaned_name = name.strip()
                        if not cleaned_name:
                            raise UserInputError("Plugin source name cannot be empty.")
                        if cleaned_name != existing.name:
                            collision = await repo.get_source_by_name(
                                session, cleaned_name
                            )
                            if collision is not None:
                                name_conflict = cleaned_name

                    if name_conflict is None:
                        effective_mode: SourceMode = (
                            mode
                            if mode is not None
                            else ("repo" if existing.mode == "repo" else "catalog")
                        )
                        effective_insecure = (
                            bool(allow_insecure)
                            if allow_insecure is not None
                            else bool(getattr(existing, "allow_insecure", False))
                        )
                        if existing.source_type != "http_catalog":
                            effective_insecure = False
                        normalized_location = None
                        if location is not None or allow_insecure is not None:
                            provider = self.get_provider(existing.source_type)
                            normalized_location = provider.validate_location(
                                location if location is not None else existing.location,
                                effective_mode,
                                allow_insecure=effective_insecure,
                            )

                        cleaned_ref = (
                            ref.strip()
                            if isinstance(ref, str) and ref.strip()
                            else None
                        )
                        if ref is not None and not cleaned_ref:
                            clear_ref = True

                        has_creds: bool | None = None
                        if clear_token:
                            has_creds = False
                        elif token is not None and token.strip():
                            has_creds = True

                        cache_invalidated = (
                            (
                                normalized_location is not None
                                and normalized_location != existing.location
                            )
                            or (mode is not None and mode != existing.mode)
                            or clear_ref
                            or (cleaned_ref is not None and cleaned_ref != existing.ref)
                        )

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
                                effective_insecure
                                if allow_insecure is not None
                                else None
                            ),
                            has_credentials=has_creds,
                            clear_cache=cache_invalidated,
                        )

        if not_found:
            raise FileNotFoundError(f"Plugin source '{source_id}' not found.")
        if name_conflict is not None:
            raise FileExistsError(
                f"A plugin source named '{name_conflict}' already exists."
            )

        if clear_token:
            await run_in_thread(delete_source_token, self._config_dir, source_id)
        elif token is not None and token.strip():
            await run_in_thread(save_source_token, self._config_dir, source_id, token)

        return await self.get_source(source_id)

    async def delete_source(self, source_id: str) -> None:
        """Delete a configured plugin source and its stored credentials."""
        async with self.app_context.storage.write_lock:
            async with self.app_context.storage.transaction() as session:
                deleted = await self.app_context.storage.marketplace_repo.delete_source(
                    session, source_id
                )
        if not deleted:
            raise FileNotFoundError(f"Plugin source '{source_id}' not found.")
        await run_in_thread(delete_source_token, self._config_dir, source_id)

    def _is_cache_fresh(self, source: "MarketplaceSource") -> bool:
        synced = _as_utc(source.last_synced_at)
        if synced is None or source.cached_catalog is None:
            return False
        age = datetime.now(timezone.utc) - synced
        return age < timedelta(seconds=self.cache_ttl_seconds)

    async def sync_source(
        self, source_id: str, *, force: bool = False
    ) -> dict[str, Any]:
        """Refresh a source's cached catalog metadata."""
        cached_response: dict[str, Any] | None = None
        source_snapshot = None
        etag: str | None = None
        async with self.app_context.storage.transaction() as session:
            source = await self.app_context.storage.marketplace_repo.get_source(
                session, source_id
            )
            if source is not None:
                if not force and self._is_cache_fresh(source):
                    cached_response = _source_to_dict(source)
                else:
                    etag = None if force else source.etag
                    source_snapshot = source
        if cached_response is not None:
            return cached_response
        if source_snapshot is None:
            raise FileNotFoundError(f"Plugin source '{source_id}' not found.")
        provider = self.get_provider(source_snapshot.source_type)

        token = await run_in_thread(load_source_token, self._config_dir, source_id)
        now = datetime.now(timezone.utc)
        try:
            result = await provider.fetch_catalog(
                source_snapshot, token=token, etag=etag
            )
        except Exception as error:
            error_msg = str(error) or type(error).__name__
            async with self.app_context.storage.write_lock:
                async with self.app_context.storage.transaction() as session:
                    await self.app_context.storage.marketplace_repo.save_sync_state(
                        session,
                        source_id,
                        etag=etag,
                        cached_catalog=None,
                        last_synced_at=None,
                        last_error=error_msg,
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
            raise FileNotFoundError(f"Plugin source '{source_id}' not found.")
        return updated_payload

    async def sync_all_sources(self, *, force: bool = False) -> list[dict[str, Any]]:
        """Sync all enabled plugin sources, isolating per-source failures."""
        sources = await self.list_sources()
        results: list[dict[str, Any]] = []
        for source in sources:
            if not source["enabled"]:
                results.append(source)
                continue
            try:
                results.append(await self.sync_source(source["id"], force=force))
            except Exception as error:
                logger.warning(
                    "Failed to sync plugin source '%s': %s", source["name"], error
                )
                try:
                    results.append(await self.get_source(source["id"]))
                except FileNotFoundError:
                    pass
        return results

    async def list_installations(self) -> dict[str, dict[str, Any]]:
        """Return a mapping of ``plugin_name`` -> installation provenance dict."""
        async with self.app_context.storage.transaction() as session:
            rows = await self.app_context.storage.marketplace_repo.list_installations(
                session
            )
            return {row.plugin_name: _installation_to_dict(row) for row in rows}

    async def get_marketplace_catalog(
        self,
        *,
        source_id: str | None = None,
        search: str | None = None,
        kind: ItemKind | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Return aggregated marketplace plugins enriched with install/update state."""
        if refresh:
            if source_id:
                await self.sync_source(source_id, force=True)
            else:
                await self.sync_all_sources(force=True)
        else:
            # Lazily sync enabled sources that have never been synced or are stale.
            async with self.app_context.storage.transaction() as session:
                all_sources = (
                    await self.app_context.storage.marketplace_repo.list_sources(
                        session
                    )
                )
            for src in all_sources:
                if source_id and src.id != source_id:
                    continue
                if src.enabled and not self._is_cache_fresh(src):
                    try:
                        await self.sync_source(src.id, force=False)
                    except Exception as error:
                        logger.warning(
                            "Lazy sync failed for plugin source '%s': %s",
                            src.name,
                            error,
                        )

        async with self.app_context.storage.transaction() as session:
            repo = self.app_context.storage.marketplace_repo
            sources = await repo.list_sources(session)
            installations = {
                row.plugin_name: row for row in await repo.list_installations(session)
            }

        discovered_plugins = self.app_context.plugin_manager.plugin_config
        themes_dir_raw = self.app_context.settings.get("paths.themes")
        installed_themes: set[str] = set()
        if isinstance(themes_dir_raw, str) and themes_dir_raw.strip():
            themes_path = Path(themes_dir_raw)
            if themes_path.is_dir():
                installed_themes = {
                    p.stem
                    for p in themes_path.iterdir()
                    if p.is_file() and p.suffix.lower() == ".css"
                }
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
                    inst = installations.get(f"theme:{entry.plugin_id}")
                    is_installed = entry.plugin_id in installed_themes
                    installed_enabled = is_installed
                    installed_version = inst.installed_version if inst else None
                    has_settings = False
                    has_credentials = False
                else:
                    inst = installations.get(entry.plugin_id)
                    installed_cfg = discovered_plugins.get(entry.plugin_id)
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
                            plugin_service.get_settings(entry.plugin_id)
                            or (
                                entry.plugin_id in plugin_service.settings_models
                                and plugin_service.settings_models[
                                    entry.plugin_id
                                ].model_fields
                            )
                        )
                    )
                    has_credentials = bool(
                        is_installed
                        and entry.plugin_id in plugin_service.credentials_models
                        and plugin_service.credentials_models[
                            entry.plugin_id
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
                compatible = is_version_compatible(BSM_VERSION, entry.min_bsm_version)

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
            "bsm_version": BSM_VERSION,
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
    ) -> dict[str, Any]:
        """Download, validate, and install a plugin or theme from a configured source."""
        async with self.app_context.storage.transaction() as session:
            source = await self.app_context.storage.marketplace_repo.get_source(
                session, source_id
            )
            if source is not None and not source.enabled:
                raise UserInputError(
                    f"Plugin source '{source.name}' is disabled. Enable it before installing."
                )
            needs_sync = source is not None and source.cached_catalog is None
        if source is None:
            raise FileNotFoundError(f"Plugin source '{source_id}' not found.")

        if needs_sync:
            await self.sync_source(source_id, force=True)

        target_entry: CatalogPluginEntry | None = None
        source_snapshot = None
        async with self.app_context.storage.transaction() as session:
            source = await self.app_context.storage.marketplace_repo.get_source(
                session, source_id
            )
            if source is not None:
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
                        target_entry = candidate
                        break
                source_snapshot = source
        if source_snapshot is None:
            raise FileNotFoundError(f"Plugin source '{source_id}' not found.")
        if target_entry is None:
            raise FileNotFoundError(
                f"Item '{plugin_id}' not found in source '{source_snapshot.name}'."
            )

        if not force and not is_version_compatible(
            BSM_VERSION, target_entry.min_bsm_version
        ):
            raise UserInputError(
                f"Item '{plugin_id}' requires BSM >= {target_entry.min_bsm_version} "
                f"(current: {BSM_VERSION}). Pass force=true to install anyway."
            )

        provider = self.get_provider(source_snapshot.source_type)
        token = await run_in_thread(load_source_token, self._config_dir, source_id)
        max_bytes = int(
            self.app_context.settings.get(
                (
                    "web.max_theme_upload_bytes"
                    if target_entry.kind == "theme"
                    else "web.max_plugin_upload_bytes"
                ),
                DEFAULT_PLUGIN_UPLOAD_BYTES,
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
                from ..core.files import atomic_stream_file, resolve_contained_path
                from ..web.routers.themes import (
                    _get_themes_dir,
                    normalize_theme_filename,
                    validate_theme_css,
                )

                theme_name, safe_filename = normalize_theme_filename(artifact.filename)
                themes_dir = _get_themes_dir(self.app_context)

                def _install_theme() -> None:
                    themes_dir.mkdir(parents=True, exist_ok=True)
                    dest = resolve_contained_path(
                        themes_dir,
                        safe_filename,
                        single_segment=True,
                        reject_symlink=True,
                    )
                    if not overwrite and dest.exists():
                        raise FileExistsError(
                            f"Custom theme '{theme_name}' already exists. "
                            "Pass overwrite=true to replace it."
                        )
                    with artifact.path.open("rb") as fh:
                        atomic_stream_file(
                            fh,
                            dest,
                            validate=validate_theme_css,
                            max_bytes=max_bytes,
                            overwrite=overwrite,
                        )

                await run_in_thread(_install_theme)
                async with self.app_context.storage.write_lock:
                    async with self.app_context.storage.transaction() as session:
                        await self.app_context.storage.marketplace_repo.upsert_installation(
                            session,
                            plugin_name=f"theme:{theme_name}",
                            source_id=source_snapshot.id,
                            source_name=source_snapshot.name,
                            source_plugin_id=target_entry.plugin_id,
                            installed_version=target_entry.version,
                            installed_ref=artifact.resolved_ref,
                            sha256=artifact.sha256,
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
                    "source_name": source_snapshot.name,
                    "source_plugin_id": target_entry.plugin_id,
                    "sha256": artifact.sha256,
                }

            with artifact.path.open("rb") as fh:
                upload_result = await install_uploaded_plugin(
                    self.app_context.plugin_manager,
                    fh,
                    artifact.filename,
                    overwrite=overwrite,
                    max_bytes=max_bytes,
                )
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

        async with self.app_context.storage.write_lock:
            async with self.app_context.storage.transaction() as session:
                await self.app_context.storage.marketplace_repo.upsert_installation(
                    session,
                    plugin_name=upload_result.plugin_name,
                    source_id=source_snapshot.id,
                    source_name=source_snapshot.name,
                    source_plugin_id=target_entry.plugin_id,
                    installed_version=upload_result.version or target_entry.version,
                    installed_ref=artifact.resolved_ref,
                    sha256=artifact.sha256,
                )

        enabled_state = bool(upload_result.enabled)
        if enable and not enabled_state:
            await self.app_context.plugin_manager.enable_plugin(
                upload_result.plugin_name, load_immediately=True
            )
            enabled_state = True

        return {
            **upload_result.model_dump(mode="json"),
            "kind": "plugin",
            "enabled": enabled_state,
            "source_id": source_snapshot.id,
            "source_name": source_snapshot.name,
            "source_plugin_id": target_entry.plugin_id,
            "sha256": artifact.sha256,
        }

    async def upgrade_plugin(
        self,
        plugin_name: str,
        *,
        kind: ItemKind | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Upgrade a tracked plugin or theme from its configured source."""
        resolved_kind: ItemKind = kind or "plugin"
        async with self.app_context.storage.transaction() as session:
            repo = self.app_context.storage.marketplace_repo
            if kind == "theme":
                inst = await repo.get_installation(session, f"theme:{plugin_name}")
            elif kind == "plugin":
                inst = await repo.get_installation(session, plugin_name)
            else:
                inst = await repo.get_installation(session, plugin_name)
                if inst is None:
                    inst = await repo.get_installation(session, f"theme:{plugin_name}")
                    if inst is not None:
                        resolved_kind = "theme"
        if inst is None:
            raise FileNotFoundError(
                f"Item '{plugin_name}' was not installed from a tracked marketplace source."
            )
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
