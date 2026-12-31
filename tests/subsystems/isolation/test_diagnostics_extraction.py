"""Drag-and-drop extraction test for Diagnostics with pluggable health evaluators."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

DIAGNOSTICS_FILES = (
    "foundation/errors.py",
    "foundation/logging.py",
    "error.py",
    "db/protocols.py",
    "events/models.py",
    "events/protocols.py",
    "events/serialization.py",
    "events/operations.py",
    "diagnostics/models.py",
    "diagnostics/protocols.py",
    "diagnostics/health.py",
    "diagnostics/activity.py",
    "diagnostics/sampling.py",
    "diagnostics/service.py",
)


def test_diagnostics_with_custom_evaluator_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=DIAGNOSTICS_FILES,
        script="""
        import asyncio

        from vendored_app.diagnostics.models import (
            DiagnosticFinding,
            DiagnosticHistory,
            DiagnosticIssue,
            DiagnosticOptions,
            DiagnosticRuns,
            PersistenceDiagnostics,
            PluginValues,
        )
        from vendored_app.diagnostics.service import Diagnostics

        class _FakeHistory:
            dropped = 0

            def start(self) -> None:
                pass

            def enqueue(self, record) -> None:
                pass

            async def read(self, **kwargs):
                return DiagnosticHistory(available=True, records=[])

            async def runs(self, *, current_instance: str, limit: int = 20):
                return DiagnosticRuns(available=True, runs=[])

            def snapshot(self):
                return PersistenceDiagnostics(
                    queued=0,
                    queue_limit=100,
                    dropped=0,
                    write_failures=0,
                    accepting=True,
                    history_limit=100,
                    retention_days=7,
                )

            async def close(self) -> None:
                pass

        async def main() -> None:
            diag = Diagnostics(
                _FakeHistory(),
                DiagnosticOptions(),
                app_version="1.0.0-custom",
                frontend_version="0.0.0",
            )

            async def queue_provider():
                return PluginValues(values={"depth": 42})

            def queue_evaluator(section):
                if section.data and section.data.values.get("depth", 0) > 10:
                    return [
                        DiagnosticFinding(
                            subsystem=section.name,
                            owner=section.owner,
                            issue=DiagnosticIssue(
                                code="queue_backlog",
                                severity="warning",
                                message="Queue depth exceeded threshold",
                            ),
                        )
                    ]
                return []

            diag.register("queue", queue_provider, evaluator=queue_evaluator)
            snap = await diag.snapshot()
            assert snap.environment.backend_version == "1.0.0-custom"
            assert snap.summary.status == "degraded"
            assert any(f.issue.code == "queue_backlog" for f in snap.summary.findings)

            # A faulty plugin evaluator must not crash snapshot() and is cleaned up by remove_owner().
            def broken_evaluator(_section):
                raise RuntimeError("boom")

            diag.register("ext:broken", queue_provider, owner="ext", evaluator=broken_evaluator)
            snap2 = await diag.snapshot()
            assert any(f.issue.code == "evaluator_failed" for f in snap2.summary.findings)
            diag.remove_owner("ext")
            snap3 = await diag.snapshot()
            assert not any(f.issue.code == "evaluator_failed" for f in snap3.summary.findings)

        asyncio.run(main())
        """,
    )
