"""Application-owned background persistence for player identities and activity."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from ....error import ServerProcessError
from ....foundation.logging import RepeatedFailureReporter

if TYPE_CHECKING:
    from ....db.storage import Storage
    from ....state.app_state import AppState

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PendingPlayerActivity:
    """Latest observed identity and activity metadata for a player XUID."""

    name: str
    server_name: str | None = None
    seen_at: datetime | None = None


@dataclass(frozen=True)
class PendingSessionEvent:
    """Ordered connect/disconnect transition awaiting persistence."""

    xuid: str
    name: str
    server_name: str
    action: str
    timestamp: datetime
    reason: str | None = None


class PlayerIdentityWriter:
    """Application-owned pending identities survive individual BDS run shutdown."""

    def __init__(self, storage: "Storage", state: "AppState | None" = None) -> None:
        self.storage = storage
        self.state = state
        self.pending: dict[str, PendingPlayerActivity] = {}
        self.pending_servers: dict[str, datetime] = {}
        self.pending_sessions: deque[PendingSessionEvent] = deque()
        self._wake = asyncio.Event()
        self._flush_lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._closing = False
        self.last_error: str | None = None
        self._failures = RepeatedFailureReporter(logger)

    def submit(
        self,
        name: str,
        xuid: str,
        *,
        server_name: str | None = None,
        seen_at: datetime | None = None,
        action: str | None = None,
        reason: str | None = None,
    ) -> None:
        if self._closing:
            raise ServerProcessError("Identity writer is shutting down.")
        if xuid not in self.pending and len(self.pending) >= 4096:
            raise ServerProcessError(
                "Pending identity capacity exhausted; consult persisted server output."
            )
        observed_at = seen_at or datetime.now(timezone.utc)
        if observed_at.tzinfo is None:
            observed_at = observed_at.replace(tzinfo=timezone.utc)
        else:
            observed_at = observed_at.astimezone(timezone.utc)

        existing = self.pending.get(xuid)
        effective_seen = observed_at
        if (
            existing is not None
            and existing.seen_at is not None
            and existing.seen_at > effective_seen
        ):
            effective_seen = existing.seen_at

        self.pending[xuid] = PendingPlayerActivity(
            name=name,
            server_name=server_name or (existing.server_name if existing else None),
            seen_at=effective_seen,
        )
        if server_name:
            prev_server_ts = self.pending_servers.get(server_name)
            if prev_server_ts is None or observed_at >= prev_server_ts:
                self.pending_servers[server_name] = observed_at
            if action in {"connected", "disconnected"}:
                if len(self.pending_sessions) >= 8192:
                    self.pending_sessions.popleft()
                self.pending_sessions.append(
                    PendingSessionEvent(
                        xuid=xuid,
                        name=name,
                        server_name=server_name,
                        action=action,
                        timestamp=observed_at,
                        reason=reason,
                    )
                )
        self._wake.set()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._work(), name="player-identities")

    async def flush(self) -> None:
        async with self._flush_lock:
            batch = dict(list(self.pending.items())[:256])
            server_batch = dict(self.pending_servers)
            session_batch: list[PendingSessionEvent] = []
            for _ in range(min(256, len(self.pending_sessions))):
                session_batch.append(self.pending_sessions.popleft())
            if not batch and not server_batch and not session_batch:
                return
            try:
                updated_servers = await self.storage.record_player_activity_batch(
                    [
                        {
                            "xuid": xuid,
                            "name": item.name,
                            "server_name": item.server_name,
                            "seen_at": item.seen_at,
                        }
                        for xuid, item in batch.items()
                    ],
                    server_batch,
                    [
                        {
                            "xuid": ev.xuid,
                            "name": ev.name,
                            "server_name": ev.server_name,
                            "action": ev.action,
                            "timestamp": ev.timestamp,
                            "reason": ev.reason,
                        }
                        for ev in session_batch
                    ],
                )
            except BaseException:
                # Re-prepend unpersisted session events within the bounded capacity.
                for ev in reversed(session_batch):
                    if len(self.pending_sessions) < 8192:
                        self.pending_sessions.appendleft(ev)
                raise
            for xuid, item in batch.items():
                if self.pending.get(xuid) == item:
                    self.pending.pop(xuid, None)
            for server_name, ts in server_batch.items():
                if self.pending_servers.get(server_name) == ts:
                    self.pending_servers.pop(server_name, None)
            if self.state is not None and updated_servers:
                for server_name, iso_ts in updated_servers.items():
                    current = self.state.servers.get(server_name)
                    if (
                        current is not None
                        and current.last_player_activity_at != iso_ts
                    ):
                        self.state.servers.publish(
                            current.model_copy(
                                update={"last_player_activity_at": iso_ts}
                            )
                        )
            self.last_error = None

    async def _work(self) -> None:
        while not self._closing:
            await self._wake.wait()
            self._wake.clear()
            while (
                self.pending or self.pending_servers or self.pending_sessions
            ) and not self._closing:
                try:
                    await self.flush()
                    self._failures.recover("player identity persistence")
                except Exception as error:
                    self.last_error = type(error).__name__
                    self._failures.report(
                        "player identity persistence",
                        "Player identity persistence unavailable (%s): %s; retaining pending records.",
                        error,
                    )
                    await asyncio.sleep(1)
                else:
                    await asyncio.sleep(0)

    async def shutdown(self) -> None:
        self._closing = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        while self.pending or self.pending_servers or self.pending_sessions:
            await self.flush()  # Failure propagates; dependencies must remain available.
