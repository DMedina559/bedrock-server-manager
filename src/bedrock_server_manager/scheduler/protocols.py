"""Injectable persistence and execution protocols for the scheduler subsystem."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol


class ScheduleRepositoryProtocol(Protocol):
    """Durable schedule state and run-history storage boundary."""

    async def list(self) -> list[tuple[str, dict[str, Any], dict[str, Any]]]: ...

    async def get(self, name: str) -> tuple[dict[str, Any], dict[str, Any]] | None: ...

    async def save(
        self,
        name: str,
        config: dict[str, Any],
        *,
        initial_state: dict[str, Any] | None = None,
    ) -> None: ...

    async def mutate(
        self,
        name: str,
        callback: Callable[[dict[str, Any], dict[str, Any]], Any],
    ) -> Any: ...

    async def delete(self, name: str) -> None: ...

    async def completed(self, name: str, slot: str) -> bool: ...

    async def run(
        self,
        name: str,
        slot: str,
        *,
        run_id: str,
        status: str,
        correlation_id: str | None = None,
        error: str | None = None,
    ) -> None: ...


class TaskExecutorProtocol(Protocol):
    """Execution boundary for invoking a registered scheduled task."""

    def available(self, task_name: str) -> bool: ...

    async def execute(
        self,
        task_name: str,
        *,
        server_name: str,
        options: dict[str, Any],
    ) -> Any: ...
