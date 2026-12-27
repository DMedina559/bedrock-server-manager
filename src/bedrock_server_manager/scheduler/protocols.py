"""Injectable persistence protocols for the scheduler subsystem."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, List, Protocol


class ScheduleRepositoryProtocol(Protocol):
    """Durable schedule state and run-history storage boundary."""

    async def list(self) -> list[tuple[str, dict[str, Any], dict[str, Any]]]: ...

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

    async def state(self, name: str, value: dict[str, Any] | None = None) -> Any: ...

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

    async def history(self, name: str, limit: int = 20) -> List[dict[str, Any]]: ...

    async def histories(
        self, names: Any, limit: int = 20
    ) -> dict[str, List[dict[str, Any]]]: ...

    async def recover(self) -> None: ...


class TaskExecutorProtocol(Protocol):
    """Injectable task execution boundary for running scheduled jobs."""

    async def execute(
        self,
        task_name: str,
        target_name: str,
        *,
        options: dict[str, Any],
        execution_context: dict[str, Any] | None = None,
    ) -> Any: ...
