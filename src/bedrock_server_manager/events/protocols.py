"""Injectable policies and contracts for the event and operation subsystem."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from .operations import OperationSnapshot


class OperationConflictPolicy(Protocol):
    """Decide whether a starting operation conflicts with any running operation."""

    def find_conflict(
        self,
        running: Iterable[OperationSnapshot],
        *,
        name: str,
        server_name: str | None,
        sequence_id: str,
    ) -> OperationSnapshot | None:
        """Return the conflicting active operation snapshot, or ``None`` if allowed."""
        ...


class GuardedOperationConflictPolicy:
    """Reject concurrent guarded operations targeting the same resource key.

    Nested operations within the same ``sequence_id`` are permitted.
    """

    def __init__(self, guarded_names: Collection[str]) -> None:
        self.guarded_names = frozenset(guarded_names)

    def find_conflict(
        self,
        running: Iterable[OperationSnapshot],
        *,
        name: str,
        server_name: str | None,
        sequence_id: str,
    ) -> OperationSnapshot | None:
        if server_name is None or name not in self.guarded_names:
            return None
        for snapshot in running:
            if (
                snapshot.server_name == server_name
                and snapshot.name in self.guarded_names
                and snapshot.sequence_id != sequence_id
            ):
                return snapshot
        return None
