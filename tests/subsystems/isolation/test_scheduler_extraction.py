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
    "scheduler/targets.py",
    "scheduler/tasks.py",
    "scheduler/planner.py",
    "scheduler/coordinator.py",
    "scheduler/service.py",
)


def test_scheduler_executes_job_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=SCHEDULER_FILES,
        script="""
        import asyncio
        from contextlib import asynccontextmanager
        from datetime import datetime, timezone
        from types import SimpleNamespace
        from pydantic import BaseModel

        from vendored_app.scheduler.service import Scheduler
        from vendored_app.scheduler.targets import ServerTargetModel
        from vendored_app.scheduler.tasks import TaskRegistry

        class CleanupOptions(BaseModel):
            dry_run: bool = False

        class _FakeRepo:
            def __init__(self) -> None:
                self.recovered = False
                self.entries: dict[str, tuple[dict, dict]] = {}
                self.groups: dict[str, dict] = {}
                self.targets: dict[str, dict] = {}

            async def list(self):
                return [(name, dict(cfg), dict(st)) for name, (cfg, st) in self.entries.items()]

            async def mutate(self, name, callback):
                if name not in self.entries:
                    return None
                cfg, st = self.entries[name]
                result = callback(cfg, st)
                self.entries[name] = (cfg, st)
                return result

            async def recover(self):
                self.recovered = True
                return []

            async def has_active_group(self, schedule_id: str) -> bool:
                return any(
                    g["schedule_id"] == schedule_id and g["status"] in ("pending", "running", "paused")
                    for g in self.groups.values()
                )

            async def count_pending_groups(self, schedule_id: str) -> int:
                return sum(
                    1
                    for g in self.groups.values()
                    if g["schedule_id"] == schedule_id and g["status"] == "pending"
                )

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
                targets,
                status: str = "pending",
                correlation_id: str | None = None,
                error: str | None = None,
                task_name: str | None = None,
                options_snapshot: dict | None = None,
                config_revision: str | None = None,
            ):
                group = {
                    "group_id": group_id,
                    "schedule_id": schedule_id,
                    "slot": slot,
                    "trigger_type": trigger_type,
                    "status": status,
                    "execution_mode": execution_mode,
                    "delay_seconds": delay_seconds,
                    "max_concurrency": max_concurrency,
                    "continue_on_failure": continue_on_failure,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "correlation_id": correlation_id,
                    "error": error,
                    "task_name": task_name,
                    "options_snapshot": options_snapshot,
                    "config_revision": config_revision,
                    "targets": [],
                }
                for t in targets:
                    td = dict(t, group_id=group_id, schedule_id=schedule_id)
                    self.targets[td["execution_id"]] = td
                    group["targets"].append(td)
                self.groups[group_id] = group
                return group

            async def list_active_groups(self):
                return [
                    g for g in self.groups.values() if g["status"] in ("pending", "running", "paused")
                ]

            async def claim_target_execution(
                self, execution_id: str, *, lease: str, lease_expires_at: str, now_iso: str, correlation_id: str | None = None
            ):
                t = self.targets.get(execution_id)
                if t is None or t["status"] not in ("pending", "deferred", "failed", "interrupted"):
                    return None
                t["status"] = "running"
                t["lease"] = lease
                t["attempts"] = int(t.get("attempts", 0)) + 1
                self.groups[t["group_id"]]["status"] = "running"
                return dict(t)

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
            ):
                t = self.targets[execution_id]
                t["status"] = status
                t["finished_at"] = finished_at
                t["error"] = error
                g = self.groups[t["group_id"]]
                if all(item["status"] == "completed" for item in g["targets"]):
                    g["status"] = "completed"
                elif all(item["status"] in ("completed", "failed", "skipped", "cancelled") for item in g["targets"]):
                    g["status"] = "failed"
                return g

        class _FakeExecutor:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str, dict]] = []

            async def execute(self, task_name, target_name, *, options, execution_context=None):
                self.calls.append((task_name, target_name, options))

        async def main() -> None:
            repo = _FakeRepo()
            executor = _FakeExecutor()
            registry = TaskRegistry(context=None)
            try:
                registry.register_api_task("unbound", "custom")
            except RuntimeError as exc:
                assert "No API task binder" in str(exc)
            else:
                raise AssertionError("Missing host binder must fail closed")

            def bind_api_task(registry, name, api_function, **kwargs):
                assert api_function == "custom"
                return registry.register(name, noop_handler, owner=kwargs["owner"])

            locks_acquired: list[str] = []

            @asynccontextmanager
            async def fake_lock(target_name: str):
                locks_acquired.append(target_name)
                yield

            async def noop_handler(**kwargs):
                pass

            registry.configure_api_task_binder(bind_api_task)
            assert registry.register_api_task("host:bound", "custom").name == "host:bound"

            definition = registry.register(
                "custom:cleanup",
                noop_handler,
                owner="custom",
                options_model=CleanupOptions,
                target_model=ServerTargetModel,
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
            sample_group = {
                "group_id": "g-strict",
                "schedule_id": "sched-strict",
                "slot": "2026-12-26T00:00:00+00:00",
                "task_name": "custom:cleanup",
                "options_snapshot": {"dry_run": True},
            }
            sample_target = {
                "execution_id": "e-strict",
                "target_key": "servers:worker-1",
                "target_payload": {"servers": "worker-1"},
                "idempotency_key": "idem-strict",
                "attempts": 1,
                "retry_count": 0,
            }
            try:
                await strict_scheduler._execute_target_unit(
                    sample_group,
                    sample_target,
                    {"task": "custom:cleanup", "targets": {"servers": ["worker-1"]}, "options": {"dry_run": True}},
                    definition,
                )
            except RuntimeError as exc:
                assert "operation lock" in str(exc)
            else:
                raise AssertionError("Expected RuntimeError when lock is missing")

            # 2. Succeeds with injected lock_provider and typed Pydantic options_model.
            scheduler = Scheduler(
                context=None,
                repository=repo,
                task_registry=registry,
                register_builtins=False,
                target_resolver=lambda name: SimpleNamespace(server_name=name),
                task_executor=executor,
                lock_provider=fake_lock,
            )
            await scheduler._execute_target_unit(
                sample_group,
                sample_target,
                {"task": "custom:cleanup", "targets": {"servers": ["worker-1"]}, "options": {"dry_run": True}},
                definition,
            )
            assert locks_acquired == ["worker-1"]
            assert executor.calls == [("custom:cleanup", "worker-1", {"dry_run": True})]

            # 3. Standalone background worker loop recovers and dispatches a persisted execution group.
            executor.calls.clear()
            cfg = {
                "targets": {"servers": ["worker-1"]},
                "task": "custom:cleanup",
                "enabled": True,
                "timezone": "UTC",
                "time": "03:00",
                "weekdays": [0, 1, 2, 3, 4, 5, 6],
                "catch_up": False,
                "options": {"dry_run": True},
                "execution": {"mode": "parallel", "delay_seconds": 0, "max_concurrency": None, "continue_on_failure": True, "overlap_policy": "skip"},
            }
            repo.entries["bg-sched"] = (cfg, {"completed_slots": []})
            plan = scheduler.planner.plan(
                "bg-sched", cfg, definition, slot="manual:isolation-1", trigger_type="manual"
            )
            await repo.create_execution_group(
                "bg-sched",
                group_id=plan.group_id,
                slot=plan.slot,
                trigger_type=plan.trigger_type,
                execution_mode=plan.execution_mode,
                delay_seconds=plan.delay_seconds,
                max_concurrency=plan.max_concurrency,
                continue_on_failure=plan.continue_on_failure,
                targets=[t.to_repo_dict() for t in plan.targets],
                task_name=plan.task_name,
                options_snapshot=plan.options_snapshot,
                config_revision=plan.config_revision,
            )
            runtime_events: list[dict] = []
            ready = False
            std_target = SimpleNamespace(
                server_name="worker-1", operation_lock=asyncio.Lock()
            )
            bg_scheduler = Scheduler(
                context=None,
                repository=repo,
                task_registry=registry,
                register_builtins=False,
                target_resolver=lambda _name: std_target,
                target_enumerator=lambda: ["worker-1"],
                readiness_check=lambda: ready,
                runtime_observer=runtime_events.append,
                task_executor=executor,
                poll_interval_seconds=0.05,
            )
            bg_scheduler.start()
            await asyncio.sleep(0.05)
            assert not repo.recovered
            ready = True
            for _ in range(100):
                if repo.groups[plan.group_id]["status"] == "completed":
                    break
                await asyncio.sleep(0.02)
            assert repo.recovered
            assert repo.groups[plan.group_id]["status"] == "completed"
            assert executor.calls == [("custom:cleanup", "worker-1", {"dry_run": True})]
            assert bg_scheduler.check_health()
            await bg_scheduler.shutdown()
            assert runtime_events and runtime_events[-1]["running"] is False

        asyncio.run(main())
        """,
    )
