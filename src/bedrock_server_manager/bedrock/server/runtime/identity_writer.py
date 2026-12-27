"""Application-owned background persistence for player XUID/name identities."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from ....error import ServerProcessError
from ....foundation.logging import RepeatedFailureReporter

if TYPE_CHECKING:
    from ....db.storage import Storage

logger = logging.getLogger(__name__)


class PlayerIdentityWriter:
    """Application-owned pending identities survive individual BDS run shutdown."""

    def __init__(self, storage: "Storage") -> None:
        self.storage = storage
        self.pending: dict[str, str] = {}
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._closing = False
        self.last_error: str | None = None
        self._failures = RepeatedFailureReporter(logger)

    def submit(self, name: str, xuid: str) -> None:
        if self._closing:
            raise ServerProcessError("Identity writer is shutting down.")
        if xuid not in self.pending and len(self.pending) >= 4096:
            raise ServerProcessError(
                "Pending identity capacity exhausted; consult persisted server output."
            )
        self.pending[xuid] = name
        self._wake.set()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._work(), name="player-identities")

    async def flush(self) -> None:
        batch = dict(list(self.pending.items())[:256])
        if not batch:
            return
        await self.storage.save_players(
            [{"xuid": xuid, "name": name} for xuid, name in batch.items()]
        )
        for xuid, name in batch.items():
            if self.pending.get(xuid) == name:
                self.pending.pop(xuid, None)
        self.last_error = None

    async def _work(self) -> None:
        while not self._closing:
            await self._wake.wait()
            self._wake.clear()
            while self.pending and not self._closing:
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
        while self.pending:
            await self.flush()  # Failure propagates; dependencies must remain available.
