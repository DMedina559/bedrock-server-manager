"""Durable daily schedules with timezone, catch-up, and backup status lookup."""

import hashlib
import json
from datetime import datetime, timedelta, timezone

from ..backups.kernel.protocols import register_default_schedule_status_provider
from ..foundation.timezones import resolve_timezone


def signature(config):
    """Return a deterministic 16-char digest of a schedule configuration."""
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]


def occurrences(config, name_or_moment=None, moment=None):
    """Compute UTC scheduled occurrence instants around ``moment``.

    Supports both ``occurrences(config, moment)`` and the legacy 3-argument
    ``occurrences(config, name, moment)`` calling shape.
    """
    if moment is None:
        if isinstance(name_or_moment, datetime):
            moment = name_or_moment
        else:
            moment = datetime.now(timezone.utc)
    zone = resolve_timezone(config["timezone"])
    local = moment.astimezone(zone)
    hour, minute = map(int, config["time"].split(":"))
    slots = []
    for delta in range(-8, 9):
        date = (local + timedelta(days=delta)).date()
        if date.weekday() not in config["weekdays"]:
            continue
        # On a repeated hour, use the first occurrence. A missing hour shifts forward.
        wall = datetime(
            date.year, date.month, date.day, hour, minute, tzinfo=zone, fold=0
        )
        slots.append(wall.astimezone(timezone.utc))
    return sorted(slots)


def _targets_server(config: dict, server_name: str) -> bool:
    targets = config.get("targets")
    if isinstance(targets, dict):
        servers = targets.get("servers")
        if isinstance(servers, list):
            return server_name in servers
    return False


def status(backups, value=None, moment=None):
    """Return backup schedule status summary for a single server."""
    del value
    state = getattr(backups.server, "state", None)
    records = getattr(getattr(state, "scheduler", None), "records", {}) or {}
    server_name = backups.server.server_name
    matching = [
        (config, record)
        for config, record in records.values()
        if _targets_server(config, server_name)
        and config.get("task") == "backup:create"
    ]
    if not matching:
        return None
    # Prefer an enabled schedule if multiple exist (deterministic tiebreaker).
    matching.sort(
        key=lambda item: (
            not item[0].get("enabled", False),
            item[0].get("time", ""),
            item[0].get("timezone", ""),
        )
    )
    config, record = matching[0]
    moment = moment or datetime.now(timezone.utc)
    try:
        future = [slot for slot in occurrences(config, moment) if slot > moment]
    except (ValueError, KeyError):
        future = []
    return {
        "enabled": config["enabled"],
        "timezone": config["timezone"],
        "time": config["time"],
        "next_run_at": future[0].isoformat() if future and config["enabled"] else None,
        "last_status": record.get("status"),
        "last_success_at": record.get("last_success_at"),
        "last_error": record.get("error"),
        "attempts": record.get("attempts", 0),
    }


register_default_schedule_status_provider(status)
