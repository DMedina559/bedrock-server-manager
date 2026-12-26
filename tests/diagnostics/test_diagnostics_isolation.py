"""Standalone isolation tests for Diagnostics using a fake history store."""

from __future__ import annotations

from typing import Literal

from bedrock_server_manager.diagnostics.models import (
    DiagnosticHistory,
    DiagnosticOptions,
    DiagnosticRecord,
    DiagnosticRuns,
    PersistenceDiagnostics,
    PluginValues,
)
from bedrock_server_manager.diagnostics.service import Diagnostics


class _FakeHistoryStore:
    def __init__(self) -> None:
        self.dropped = 0
        self.started = False
        self.closed = False
        self.records: list[DiagnosticRecord] = []

    def start(self) -> None:
        self.started = True

    def enqueue(self, record: DiagnosticRecord) -> None:
        self.records.append(record)

    async def read(
        self,
        *,
        limit: int = 100,
        subsystem: str | None = None,
        instance_id: str | None = None,
        correlation_id: str | None = None,
        owner: str | None = None,
        code: str | None = None,
        outcome: Literal["completed", "failed", "cancelled"] | None = None,
        operation_id: str | None = None,
        cursor: str | None = None,
    ) -> DiagnosticHistory:
        return DiagnosticHistory(
            available=True, truncated=False, records=list(self.records[:limit])
        )

    async def runs(self, *, current_instance: str, limit: int = 20) -> DiagnosticRuns:
        return DiagnosticRuns(available=True, truncated=False, runs=[])

    def snapshot(self) -> PersistenceDiagnostics:
        return PersistenceDiagnostics(
            queued=0,
            queue_limit=256,
            dropped=0,
            write_failures=0,
            accepting=True,
            history_limit=500,
            retention_days=7,
        )

    async def close(self) -> None:
        self.closed = True


async def test_diagnostics_runs_with_fake_history_and_injected_version() -> None:
    history = _FakeHistoryStore()
    service = Diagnostics(
        history=history,
        options=DiagnosticOptions(),
        app_version="9.9.9-test",
        frontend_version="1.0.0-test",
    )

    async def _provider() -> PluginValues:
        return PluginValues(values={"ok": True})

    service.register("plugin:demo:status", _provider, owner="plugin:demo")
    snapshot = await service.snapshot()

    assert snapshot.environment.backend_version == "9.9.9-test"
    assert snapshot.environment.frontend_version == "1.0.0-test"
    section_names = {section.name for section in snapshot.sections}
    assert "plugin:demo:status" in section_names

    await service.close()
    assert history.closed is True
