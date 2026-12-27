"""Drag-and-drop extraction test for Scheduler executing a job without AppContext."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

SCHEDULER_FILES = (
    "foundation/errors.py",
    "foundation/progress.py",
    "foundation/concurrency.py",
    "foundation/logging.py",
    "foundation/serialization.py",
    "foundation/timezones.py",
    "error.py",
    "backups/kernel/contents.py",
    "backups/kernel/protocols.py",
    "events/bus.py",
    "events/context.py",
    "events/control.py",
    "events/models.py",
    "events/operations.py",
    "events/protocols.py",
    "events/publisher.py",
    "events/registry.py",
    "events/serialization.py",
    "scheduler/protocols.py",
    "scheduler/engine.py",
    "scheduler/runner.py",
    "scheduler/tasks.py",
    "scheduler/service.py",
)


def test_scheduler_executes_job_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=SCHEDULER_FILES,
        script="""
        import asyncio
        from contextlib import asynccontextmanager
        from types import SimpleNamespace
        from pydantic import BaseModel

        from vendored_app.scheduler.service import Scheduler
        from vendored_app.scheduler.tasks import TaskRegistry

        class CleanupOptions(BaseModel):
            dry_run: bool = False

        class _FakeRepo:
            def __init__(self) -> None:
                self.runs: list[tuple[str, str, str]] = []
                self.recovered = False

            async def list(self):
                return []

            async def recover(self) -> None:
                self.recovered = True

            async def run(self, name, slot, *, run_id, status, correlation_id=None, error=None):
                self.runs.append((name, slot, status))

        class _FakeExecutor:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str, dict]] = []

            async def execute(self, task_name, target_name, *, options, execution_context=None):
                self.calls.append((task_name, target_name, options))

        async def main() -> None:
            repo = _FakeRepo()
            executor = _FakeExecutor()
            registry = TaskRegistry(context=None)
            locks_acquired: list[str] = []

            @asynccontextmanager
            async def fake_lock(target_name: str):
                locks_acquired.append(target_name)
                yield

            async def noop_handler(**kwargs):
                pass

            registry.register(
                "custom:cleanup",
                noop_handler,
                owner="custom",
                options_model=CleanupOptions,
                manage_server_lock=True,
            )

            # 1. Fails closed when manage_server_lock=True and no lock_provider or operation_lock.
            strict_scheduler = Scheduler(
                context=None,
                repository=repo,
                task_registry=registry,
                register_builtins=False,
                target_resolver=lambda name: SimpleNamespace(server_name=name),
                task_executor=executor,
            )
            try:
                await strict_scheduler.execute(
                    "sched-strict",
                    {"task": "custom:cleanup", "server_name": "worker-1", "options": {"dry_run": True}},
                    strict_scheduler._resolve_target("worker-1"),
                    "2026-12-26T00:00:00+00:00",
                )
            except RuntimeError as exc:
                assert "operation lock" in str(exc)
            else:
                raise AssertionError("Expected RuntimeError when lock is missing")

            # 2. Succeeds with injected lock_provider and typed Pydantic options_model.
            repo.runs.clear()
            scheduler = Scheduler(
                context=None,
                repository=repo,
                task_registry=registry,
                register_builtins=False,
                target_resolver=lambda name: SimpleNamespace(server_name=name),
                task_executor=executor,
                lock_provider=fake_lock,
            )

            target = scheduler._resolve_target("worker-1")
            await scheduler.execute(
                "sched-1",
                {"task": "custom:cleanup", "server_name": "worker-1", "options": {"dry_run": True}},
                target,
                "2026-12-26T00:00:00+00:00",
            )
            assert locks_acquired == ["worker-1"]
            assert executor.calls == [("custom:cleanup", "worker-1", {"dry_run": True})]
            assert repo.runs == [
                ("sched-1", "2026-12-26T00:00:00+00:00", "running"),
                ("sched-1", "2026-12-26T00:00:00+00:00", "completed"),
            ]

            # 3. Standalone background worker loop starts, recovers, ticks, and shuts down (SA-11).
            runtime_events: list[dict] = []
            ready = False
            bg_scheduler = Scheduler(
                context=None,
                repository=repo,
                task_registry=registry,
                register_builtins=False,
                target_resolver=lambda name: SimpleNamespace(server_name=name),
                target_enumerator=lambda: ["worker-1"],
                readiness_check=lambda: ready,
                runtime_observer=runtime_events.append,
                task_executor=executor,
                lock_provider=fake_lock,
                poll_interval_seconds=0.05,
            )
            bg_scheduler.start()
            await asyncio.sleep(0.05)
            assert not repo.recovered
            ready = True
            for _ in range(50):
                if repo.recovered and bg_scheduler.last_tick_at is not None:
                    break
                await asyncio.sleep(0.02)
            assert repo.recovered
            assert bg_scheduler.check_health()
            await bg_scheduler.shutdown()
            assert runtime_events and runtime_events[-1]["running"] is False

        asyncio.run(main())
        """,
    )
