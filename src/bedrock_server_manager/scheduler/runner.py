"""Shared scheduler lease helpers, activation cursor, and deferral signal."""

from datetime import datetime, timezone

from .engine import signature

LEASE_TTL_SECONDS = 3600


class DeferredRun(Exception):
    """Contention postpones work without consuming its retry budget."""


def has_active_lease(record, moment=None) -> bool:
    """Return True when a record holds an unexpired execution lease."""
    if not record.get("lease"):
        return False
    expires = record.get("lease_expires_at")
    if not expires:
        return True
    now = moment if moment is not None else datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(expires)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return bool(now < parsed)
    except (ValueError, TypeError):
        return True


def clear_lease(record) -> None:
    """Remove lease token and expiration fields from a schedule state record."""
    record.pop("lease", None)
    record.pop("lease_expires_at", None)


_has_active_lease = has_active_lease


def activation(config, moment=None):
    """Build the initial activation cursor for a saved schedule definition."""
    return {
        "configuration": signature(config),
        "activated_at": (moment or datetime.now(timezone.utc)).isoformat(),
        "status": "waiting" if config["enabled"] else "disabled",
        "attempts": 0,
    }
