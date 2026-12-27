"""Injectable host hooks for the backups subsystem."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

OfflineChecker = Callable[[str, str, str], Any]
ServerInstaller = Callable[..., Awaitable[Any]]
ScheduleStatusProvider = Callable[..., dict[str, Any] | None]

_default_offline_checker: OfflineChecker | None = None
_default_schedule_status_provider: ScheduleStatusProvider | None = None


def register_default_offline_checker(checker: OfflineChecker | None) -> None:
    """Register the host's process-offline checker for application backups."""
    global _default_offline_checker
    _default_offline_checker = checker


def get_default_offline_checker() -> OfflineChecker | None:
    """Return the registered default process-offline checker, if any."""
    return _default_offline_checker


def register_default_schedule_status_provider(
    provider: ScheduleStatusProvider | None,
) -> None:
    """Register the host's backup schedule-status projection function."""
    global _default_schedule_status_provider
    _default_schedule_status_provider = provider


def get_default_schedule_status_provider() -> ScheduleStatusProvider | None:
    """Return the registered default backup schedule-status provider, if any."""
    return _default_schedule_status_provider
