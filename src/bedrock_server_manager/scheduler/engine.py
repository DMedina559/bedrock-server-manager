"""Durable daily schedules with timezone, catch-up, and backup status lookup."""

import hashlib
import json
from datetime import datetime, timedelta, timezone

from ..backups.kernel.protocols import register_default_schedule_status_provider
from ..foundation.timezones import resolve_timezone


def signature(config):
    """Return a deterministic 16-char digest of a schedule configuration."""
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]


def _parse_run_at(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing run_at timestamp for one-shot schedule")
    raw = value.strip()
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def occurrences(config, name_or_moment=None, moment=None):
    """Compute UTC scheduled occurrence instants around ``moment``.

    Supports both ``occurrences(config, moment)`` and the legacy 3-argument
    ``occurrences(config, name, moment)`` calling shape.
    """
    if config.get("schedule_kind") == "once":
        return [_parse_run_at(config.get("run_at"))]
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
    moment = moment or datetime.now(timezone.utc)

    def _next_slot(cfg: dict) -> datetime | None:
        if not cfg.get("enabled", False):
            return None
        try:
            future_slots = [slot for slot in occurrences(cfg, moment) if slot > moment]
            return future_slots[0] if future_slots else None
        except (ValueError, KeyError):
            return None

    ranked = []
    for cfg, rec in matching:
        next_slot = _next_slot(cfg)
        ranked.append(
            (
                not cfg.get("enabled", False),
                next_slot is None,
                next_slot or datetime.max.replace(tzinfo=timezone.utc),
                cfg.get("time", ""),
                cfg.get("timezone", ""),
                cfg,
                rec,
                next_slot,
            )
        )
    ranked.sort(key=lambda item: item[:5])
    _, _, _, _, _, config, record, next_slot = ranked[0]
    return {
        "enabled": config["enabled"],
        "timezone": config["timezone"],
        "time": config["time"],
        "next_run_at": next_slot.isoformat() if next_slot is not None else None,
        "last_status": record.get("status"),
        "last_success_at": record.get("last_success_at"),
        "last_error": record.get("error"),
        "attempts": record.get("attempts", 0),
    }


register_default_schedule_status_provider(status)
