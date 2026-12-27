"""Pure source-matching, credential-scope, and serialization helpers for marketplace."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from .models import SourceSnapshot

if TYPE_CHECKING:
    from ..db.models import MarketplaceInstallation, MarketplaceSource

DEFAULT_CATALOG_CACHE_TTL_SECONDS = 900  # 15 minutes
MAX_CONCURRENT_SOURCE_SYNCS = 4
DEFAULT_MARKETPLACE_SOURCE_NAME = "BSM Marketplace"
DEFAULT_MARKETPLACE_SOURCE_REPO = "DMedina559/bsm-market"


def _is_default_source(source: "MarketplaceSource | SourceSnapshot") -> bool:
    """Return True when ``source`` is the built-in official BSM Marketplace catalog."""
    return (
        source.source_type == "github"
        and source.location.strip().lower() == DEFAULT_MARKETPLACE_SOURCE_REPO.lower()
    )


def _source_matches_snapshot(
    current: "MarketplaceSource | None", snapshot: SourceSnapshot
) -> bool:
    """Return True when ``current`` still refers to the same source target as ``snapshot``."""
    return (
        current is not None
        and current.source_type == snapshot.source_type
        and current.mode == snapshot.mode
        and current.location == snapshot.location
    )


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _credential_scope_key(
    source_type: str, location: str
) -> str | tuple[str, str, int] | None:
    """Return the security boundary key to which a source's auth token is bound."""
    if source_type == "github":
        return location.strip().lower()
    if source_type == "http_catalog":
        parsed = urlparse(location.strip())
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if scheme == "https" else 80)
        return (scheme, host, port)
    return None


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
        "is_default": _is_default_source(source),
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
