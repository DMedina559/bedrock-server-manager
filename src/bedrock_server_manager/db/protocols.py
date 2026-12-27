"""Injectable contracts and pure persistence helpers for the db subsystem."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Mapping, Protocol

from pydantic import BaseModel, ConfigDict


@dataclass(frozen=True)
class MigrationConfig:
    """Injectable Alembic migration configuration for :class:`~.database.Database`."""

    alembic_ini_path: Path | str | None = None
    removed_revisions: frozenset[str] = frozenset()
    sentinel_table: str | None = "users"
    removed_revision_formatter: Callable[[str], str] | None = None
    missing_revision_message: str | None = None


class StorageDiagnostics(BaseModel):
    """Owned storage write and reload telemetry without querying the database."""

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        revalidate_instances="always",
    )

    kind: Literal["storage"] = "storage"
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    active: int = 0
    last_success_at: float | None = None
    last_duration_ms: float | None = None
    last_error_type: str | None = None
    lock_wait_ms: float | None = None
    total_lock_wait_ms: float = 0
    max_lock_wait_ms: float = 0
    lock_waiters: int = 0
    reload_attempts: int = 0
    reload_successes: int = 0
    reload_failures: int = 0
    reload_active: bool = False
    last_reload_at: float | None = None
    last_reload_duration_ms: float | None = None
    last_reload_error_type: str | None = None


class StorageDiagnosticObserver(Protocol):
    """Observer hook invoked when storage transactions or reloads fail."""

    def record(
        self,
        subsystem: str,
        operation: str,
        *,
        started: float,
        error: BaseException | None = None,
    ) -> Any: ...


def has_active_lease(record: Mapping[str, Any], moment: datetime | None = None) -> bool:
    """Return True when a schedule state record holds an unexpired execution lease."""
    if not record.get("lease"):
        return False
    expires = record.get("lease_expires_at")
    if not expires:
        return True
    now = moment if moment is not None else datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(expires))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return bool(now < parsed)
    except (ValueError, TypeError):
        return True


def clear_lease(record: dict[str, Any]) -> None:
    """Remove lease token and expiration fields from a schedule state record."""
    record.pop("lease", None)
    record.pop("lease_expires_at", None)


def schedule_signature(config: Mapping[str, Any]) -> str:
    """Compute a deterministic configuration digest for a schedule definition."""
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]


def schedule_activation(
    config: Mapping[str, Any], moment: datetime | None = None
) -> dict[str, Any]:
    """Build the initial persisted schedule state for a configuration."""
    return {
        "configuration": schedule_signature(config),
        "activated_at": (moment or datetime.now(timezone.utc)).isoformat(),
        "status": "waiting" if config["enabled"] else "disabled",
        "attempts": 0,
    }
