"""Injectable history and storage protocols for the diagnostics subsystem."""

from __future__ import annotations

from typing import Literal, Protocol

from .models import (
    DiagnosticHistory,
    DiagnosticRecord,
    DiagnosticRuns,
    PersistenceDiagnostics,
)


class DiagnosticHistoryProtocol(Protocol):
    """Persistence boundary for diagnostic snapshots and failure records."""

    dropped: int

    def start(self) -> None: ...

    def enqueue(self, record: DiagnosticRecord) -> None: ...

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
    ) -> DiagnosticHistory: ...

    async def runs(
        self, *, current_instance: str, limit: int = 20
    ) -> DiagnosticRuns: ...

    def snapshot(self) -> PersistenceDiagnostics: ...

    async def close(self) -> None: ...
