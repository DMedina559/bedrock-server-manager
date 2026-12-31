"""Standalone isolation tests for TaskManager using fake notifier and diagnostics."""

from __future__ import annotations

from typing import Any

from bedrock_server_manager.services.tasks.task_service import TaskManager


class _FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send_to_user(self, username: str, message: dict[str, Any]) -> None:
        self.sent.append((username, message))


class _FakeTaskDiagnostics:
    def __init__(self) -> None:
        self.recorded: list[dict[str, Any]] = []

    def record_task(
        self,
        task_id: str,
        record: Any,
        *,
        started: float,
        owner: str | None = None,
        name: str = "background_task",
        correlation_id: str | None = None,
    ) -> None:
        self.recorded.append(
            {
                "task_id": task_id,
                "status": record.status,
                "owner": owner,
                "name": name,
            }
        )


async def test_task_manager_runs_with_injected_protocols() -> None:
    notifier = _FakeNotifier()
    diag = _FakeTaskDiagnostics()
    manager = TaskManager(notifier, max_workers=2, diagnostics=diag)

    async def _work() -> dict[str, str]:
        return {"status": "ok"}

    task_id = await manager.run_task(_work, username="alice")
    await manager.futures[task_id]
    await manager.shutdown()

    record = await manager.get_task(task_id)
    assert record is not None
    assert record.status == "completed"
    assert any(user == "alice" for user, _ in notifier.sent)
    assert len(diag.recorded) == 1
    assert diag.recorded[0]["status"] == "completed"
