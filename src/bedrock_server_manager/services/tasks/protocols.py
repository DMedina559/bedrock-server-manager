"""Injectable notification, access, and diagnostic protocols for background tasks."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class CapturedTaskAccess:
    """Authorization metadata and start-time revalidation hook for a managed task."""

    server_id: str | None = None
    token_id: str | None = None
    owner_id: str | None = None
    permissions: tuple[str, ...] = ()
    revalidate: Callable[[], Awaitable[None]] | None = None


TaskAccessCapture = Callable[[dict[str, Any]], Awaitable[CapturedTaskAccess | None]]

_default_access_capture: TaskAccessCapture | None = None


def register_default_task_access_capture(capture: TaskAccessCapture | None) -> None:
    """Register the host's default task-access capture hook."""
    global _default_access_capture
    _default_access_capture = capture


def get_default_task_access_capture() -> TaskAccessCapture | None:
    """Return the registered default task-access capture hook, if any."""
    return _default_access_capture


class TaskNotifier(Protocol):
    """Deliver task state updates to an authenticated user session."""

    async def send_to_user(self, username: str, message: dict[str, Any]) -> Any: ...


class TaskDiagnosticRecorder(Protocol):
    """Record completed or failed background task outcomes."""

    def record_task(
        self,
        task_id: str,
        record: Any,
        *,
        started: float,
        owner: str | None,
        name: str = "background_task",
        correlation_id: str | None = None,
    ) -> Any: ...
