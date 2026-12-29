"""Drag-and-drop extraction test for LifecycleManager and bounded stages."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

LIFECYCLE_FILES = ("services/lifecycle.py",)


def test_lifecycle_manager_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=LIFECYCLE_FILES,
        script="""
        import asyncio

        from vendored_app.services.lifecycle import (
            LifecycleManager,
            LifecyclePhase,
            is_application_ready,
        )

        class _FakeDiagnostics:
            def __init__(self) -> None:
                self.stage = None
                self.stage_started_at = None
                self.stage_started_monotonic = None
                self.stage_timeout_seconds = None
                self.records: list[tuple[str, str, BaseException | None]] = []

            def record(self, category, name, *, started, error=None):
                self.records.append((category, name, error))

        async def main() -> None:
            events: list[str] = []
            diag = _FakeDiagnostics()
            mgr = LifecycleManager(diagnostics=diag)

            mgr.register(
                "worker",
                start=lambda: events.append("start:worker"),
                stop=lambda: events.append("stop:worker"),
                depends_on=("events",),
            )
            mgr.register(
                "events",
                start=lambda: events.append("start:events"),
                stop=lambda: events.append("stop:events"),
                depends_on=("storage",),
            )
            mgr.register(
                "storage",
                start=lambda: events.append("start:storage"),
                stop=lambda: events.append("stop:storage"),
            )

            await mgr.start()
            assert mgr.phase == LifecyclePhase.READY
            assert is_application_ready(mgr.phase, state_loaded=True)
            assert events == ["start:storage", "start:events", "start:worker"]

            # Repeated start() and register() while READY are rejected.
            try:
                await mgr.start()
            except RuntimeError:
                pass
            else:
                raise AssertionError("Expected RuntimeError on repeated start()")

            try:
                mgr.register("late")
            except RuntimeError:
                pass
            else:
                raise AssertionError("Expected RuntimeError on register() while READY")

            await mgr.stop()
            assert mgr.phase == LifecyclePhase.STOPPED
            assert events == [
                "start:storage",
                "start:events",
                "start:worker",
                "stop:worker",
                "stop:events",
                "stop:storage",
            ]
            assert len(diag.records) == 6
            assert all(err is None for _, _, err in diag.records)

            # Startup failure rolls back already-started components in reverse order.
            rollback_log: list[str] = []
            failing = LifecycleManager()
            failing.register(
                "db",
                start=lambda: rollback_log.append("start:db"),
                stop=lambda: rollback_log.append("stop:db"),
            )
            failing.register(
                "broken",
                start=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                stop=lambda: rollback_log.append("stop:broken"),
                depends_on=("db",),
            )
            try:
                await failing.start()
            except RuntimeError as exc:
                assert str(exc) == "boom"
            else:
                raise AssertionError("Expected startup failure")
            assert failing.phase == LifecyclePhase.FAILED
            assert rollback_log == ["start:db", "stop:broken", "stop:db"]

            # A failed dependent retains its dependencies, but not unrelated resources.
            stop_log: list[str] = []
            should_fail = True

            def stop_worker():
                if should_fail:
                    raise RuntimeError("still running")
                stop_log.append("worker")

            retained = LifecycleManager()
            retained.register("db", stop=lambda: stop_log.append("db"))
            retained.register("other", stop=lambda: stop_log.append("other"))
            retained.register("worker", stop=stop_worker, depends_on=("db",))
            await retained.start()
            try:
                await retained.stop()
            except RuntimeError:
                pass
            else:
                raise AssertionError("Expected shutdown failure")
            assert retained.started_components == ("db", "worker")
            assert stop_log == ["other"]
            should_fail = False
            await retained.stop()
            assert stop_log == ["other", "worker", "db"]
            assert retained.started_components == ()

            # Dependency cycles are rejected.
            cyclic = LifecycleManager()
            cyclic.register("a", depends_on=("b",))
            cyclic.register("b", depends_on=("a",))
            try:
                cyclic.resolve_start_order()
            except ValueError as exc:
                assert "cycle" in str(exc).lower()
            else:
                raise AssertionError("Expected cycle detection error")

        asyncio.run(main())
        """,
    )
