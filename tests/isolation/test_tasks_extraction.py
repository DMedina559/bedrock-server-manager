"""Drag-and-drop extraction test for TaskManager failure and cancellation handling."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

TASKS_FILES = (
    "foundation/errors.py",
    "foundation/progress.py",
    "foundation/concurrency.py",
    "foundation/logging.py",
    "foundation/revision.py",
    "permissions.py",
    "error.py",
    "db/protocols.py",
    "events/bus.py",
    "events/context.py",
    "events/control.py",
    "events/models.py",
    "events/operations.py",
    "events/protocols.py",
    "events/publisher.py",
    "events/registry.py",
    "events/serialization.py",
    "diagnostics/models.py",
    "services/lifecycle.py",
    "models/common.py",
    "models/tasks.py",
    "services/tasks/protocols.py",
    "services/tasks/task_service.py",
)


def test_task_manager_failure_handling_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=TASKS_FILES,
        script="""
        import asyncio

        from vendored_app.services.tasks.task_service import TaskManager

        async def main() -> None:
            # 1. Default fallback without any registered error formatter.
            mgr = TaskManager(connection_manager=None, max_workers=2)

            async def explode() -> None:
                raise RuntimeError("sensitive internal detail")

            task_id = await mgr.run_task(explode, username="alice")
            for _ in range(100):
                snap = await mgr.get_task(task_id)
                if snap is not None and snap.status not in {"queued", "running"}:
                    break
                await asyncio.sleep(0.01)

            snap = await mgr.get_task(task_id)
            assert snap is not None
            assert snap.status == "failed"
            assert snap.error is not None
            assert snap.error.code == "internal_error"
            assert "sensitive" not in snap.error.message
            assert task_id not in mgr.futures

            # 2. Custom error formatter that raises must still finalize the task.
            def broken_formatter(_err: Exception):
                raise ValueError("formatter exploded")

            mgr2 = TaskManager(
                connection_manager=None,
                max_workers=2,
                error_formatter=broken_formatter,
            )
            task_id2 = await mgr2.run_task(explode, username="bob")
            for _ in range(100):
                snap2 = await mgr2.get_task(task_id2)
                if snap2 is not None and snap2.status not in {"queued", "running"}:
                    break
                await asyncio.sleep(0.01)

            snap2 = await mgr2.get_task(task_id2)
            assert snap2 is not None
            assert snap2.status == "failed"
            assert snap2.error is not None
            assert snap2.error.code == "internal_error"

            await mgr.shutdown()
            await mgr2.shutdown()

        asyncio.run(main())
        """,
    )
