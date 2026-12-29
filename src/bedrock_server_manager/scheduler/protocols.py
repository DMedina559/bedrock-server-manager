"""Injectable persistence protocols for the scheduler subsystem."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, List, Protocol


class ScheduleRepositoryProtocol(Protocol):
    """Durable schedule state, execution group, and per-target storage boundary."""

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

    async def create_execution_group(
        self,
        schedule_id: str,
        *,
        group_id: str,
        slot: str,
        trigger_type: str,
        execution_mode: str,
        delay_seconds: int,
        max_concurrency: int | None,
        continue_on_failure: bool,
        targets: List[dict[str, Any]],
        status: str = "pending",
        task_name: str | None = None,
        options_snapshot: dict[str, Any] | None = None,
        config_revision: str | None = None,
        correlation_id: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]: ...

    async def get_execution_group(self, group_id: str) -> dict[str, Any] | None: ...

    async def list_execution_groups(
        self,
        schedule_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> List[dict[str, Any]]: ...

    async def recent_execution_groups(
        self,
        names: Any,
        *,
        limit: int = 10,
    ) -> dict[str, List[dict[str, Any]]]: ...

    async def list_active_groups(self) -> List[dict[str, Any]]: ...

    async def has_active_group(
        self,
        schedule_id: str,
        *,
        exclude_group_id: str | None = None,
    ) -> bool: ...

    async def count_pending_groups(self, schedule_id: str) -> int: ...

    async def claim_target_execution(
        self,
        execution_id: str,
        *,
        lease: str,
        lease_expires_at: str,
        now_iso: str,
        correlation_id: str | None = None,
    ) -> dict[str, Any] | None: ...

    async def complete_target_execution(
        self,
        execution_id: str,
        *,
        lease: str | None,
        status: str,
        finished_at: str,
        error: str | None = None,
        next_retry_at: str | None = None,
        decrement_attempt: bool = False,
        next_target_not_before: str | None = None,
        skip_remaining: bool = False,
    ) -> dict[str, Any] | None: ...

    async def reconcile_target_execution(
        self,
        execution_id: str,
        *,
        finished_at: str,
    ) -> dict[str, Any] | None: ...

    async def retry_execution_group(self, group_id: str) -> dict[str, Any]: ...

    async def pause_execution_group(self, group_id: str) -> dict[str, Any]: ...

    async def resume_execution_group(self, group_id: str) -> dict[str, Any]: ...

    async def cancel_execution_group(self, group_id: str) -> dict[str, Any]: ...

    async def recover(self) -> List[dict[str, Any]]: ...


class TaskExecutorProtocol(Protocol):
    """Injectable task execution boundary for running scheduled jobs."""

    async def execute(
        self,
        task_name: str,
        target: Any,
        *,
        options: dict[str, Any],
        execution_context: dict[str, Any] | None = None,
    ) -> Any: ...
