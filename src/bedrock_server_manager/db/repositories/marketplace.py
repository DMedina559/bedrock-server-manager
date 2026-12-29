"""Repository for BSM Marketplace sources and installation provenance."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, cast
from uuid import uuid4

from pydantic import JsonValue
from sqlalchemy import delete, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MarketplaceInstallation, MarketplaceSource


class MarketplaceRepository:
    """Handle database persistence for BSM Marketplace sources and install provenance."""

    async def list_sources(self, session: AsyncSession) -> list[MarketplaceSource]:
        """Return all configured marketplace sources ordered by name."""
        result = await session.execute(
            select(MarketplaceSource).order_by(MarketplaceSource.name.asc())
        )
        return list(result.scalars().all())

    async def get_source(
        self, session: AsyncSession, source_id: str
    ) -> MarketplaceSource | None:
        """Return a single marketplace source by its primary key."""
        result = await session.execute(
            select(MarketplaceSource).filter(MarketplaceSource.id == source_id)
        )
        return cast(MarketplaceSource | None, result.scalars().first())

    async def get_source_by_name(
        self, session: AsyncSession, name: str
    ) -> MarketplaceSource | None:
        """Return a single marketplace source by unique display name."""
        result = await session.execute(
            select(MarketplaceSource).filter(MarketplaceSource.name == name)
        )
        return cast(MarketplaceSource | None, result.scalars().first())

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
    ) -> MarketplaceSource:
        """Insert and return a new marketplace source row."""
        now = datetime.now(timezone.utc)
        record = MarketplaceSource(
            id=source_id or uuid4().hex,
            name=name,
            source_type=source_type,
            mode=mode,
            location=location,
            ref=ref,
            enabled=enabled,
            allow_insecure=allow_insecure,
            has_credentials=has_credentials,
            credential_revision=credential_revision,
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        await session.flush()
        return record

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
    ) -> MarketplaceSource | None:
        """Update mutable fields on a marketplace source and return the updated row."""
        record = await self.get_source(session, source_id)
        if record is None:
            return None
        if name is not None:
            record.name = name
        if mode is not None:
            record.mode = mode
        if location is not None:
            record.location = location
        if clear_ref:
            record.ref = None
        elif ref is not None:
            record.ref = ref
        if enabled is not None:
            record.enabled = enabled
        if allow_insecure is not None:
            record.allow_insecure = allow_insecure
        if has_credentials is not None:
            record.has_credentials = has_credentials
        if credential_revision is not None:
            record.credential_revision = credential_revision
        if clear_cache:
            record.etag = None
            record.cached_catalog = None
            record.last_synced_at = None
            record.last_error = None
        record.updated_at = datetime.now(timezone.utc)
        await session.flush()
        return record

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
    ) -> MarketplaceSource | None:
        """Persist refreshed catalog metadata, ETag, and sync status for a source."""
        record = await self.get_source(session, source_id)
        if record is None:
            return None
        if update_etag:
            record.etag = etag
        if cached_catalog is not None:
            record.cached_catalog = cached_catalog
        if last_synced_at is not None:
            record.last_synced_at = last_synced_at
        record.last_error = last_error
        record.updated_at = datetime.now(timezone.utc)
        await session.flush()
        return record

    async def delete_source(self, session: AsyncSession, source_id: str) -> bool:
        """Delete a marketplace source by ID and return whether a row was removed."""
        res = cast(
            CursorResult[Any],
            await session.execute(
                delete(MarketplaceSource).filter(MarketplaceSource.id == source_id)
            ),
        )
        return bool(res.rowcount)

    async def list_installations(
        self, session: AsyncSession
    ) -> list[MarketplaceInstallation]:
        """Return all tracked marketplace installation provenance records."""
        result = await session.execute(
            select(MarketplaceInstallation).order_by(
                MarketplaceInstallation.plugin_name.asc()
            )
        )
        return list(result.scalars().all())

    async def get_installation(
        self, session: AsyncSession, plugin_name: str
    ) -> MarketplaceInstallation | None:
        """Return installation provenance for a single item."""
        result = await session.execute(
            select(MarketplaceInstallation).filter(
                MarketplaceInstallation.plugin_name == plugin_name
            )
        )
        return cast(MarketplaceInstallation | None, result.scalars().first())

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
    ) -> MarketplaceInstallation:
        """Insert or update source provenance for an installed marketplace item."""
        now = datetime.now(timezone.utc)
        record = await self.get_installation(session, plugin_name)
        if record is None:
            record = MarketplaceInstallation(
                plugin_name=plugin_name,
                source_id=source_id,
                source_name=source_name,
                source_plugin_id=source_plugin_id,
                installed_version=installed_version,
                installed_ref=installed_ref,
                sha256=sha256,
                installed_at=now,
                updated_at=now,
            )
            session.add(record)
        else:
            record.source_id = source_id
            record.source_name = source_name
            record.source_plugin_id = source_plugin_id
            record.installed_version = installed_version
            record.installed_ref = installed_ref
            record.sha256 = sha256
            record.updated_at = now
        await session.flush()
        return record

    async def update_installation_source_name(
        self, session: AsyncSession, source_id: str, source_name: str
    ) -> int:
        """Propagate a source rename to tracked installation provenance rows."""
        res = cast(
            CursorResult[Any],
            await session.execute(
                update(MarketplaceInstallation)
                .where(MarketplaceInstallation.source_id == source_id)
                .values(source_name=source_name)
            ),
        )
        return int(res.rowcount or 0)

    async def delete_installation(
        self, session: AsyncSession, plugin_name: str
    ) -> bool:
        """Remove tracked source provenance for a deleted marketplace item."""
        res = cast(
            CursorResult[Any],
            await session.execute(
                delete(MarketplaceInstallation).filter(
                    MarketplaceInstallation.plugin_name == plugin_name
                )
            ),
        )
        return bool(res.rowcount)
