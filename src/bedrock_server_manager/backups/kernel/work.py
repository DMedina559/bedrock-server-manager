"""Bounded, transport-independent progress and timing for backup workers."""

import asyncio
import inspect
import logging
import threading
import time
from collections import defaultdict
from contextlib import contextmanager

from ...foundation.concurrency import check_cancellation, run_in_thread
from ...foundation.progress import report_stage

logger = logging.getLogger(__name__)


async def backup_worker(target, *args, **kwargs):
    """Bridge a worker's coarse stages to its existing managed task."""
    loop = asyncio.get_running_loop()

    def stage(message):
        try:
            asyncio.run_coroutine_threadsafe(report_stage(message), loop).result(
                timeout=5.0
            )
        except (TimeoutError, RuntimeError, asyncio.CancelledError):
            logger.debug("Skipping backup stage progress update: %s", message)

    if "stage_callback" in inspect.signature(target).parameters:
        kwargs.setdefault("stage_callback", stage)
    started = time.monotonic()
    try:
        return await run_in_thread(target, *args, **kwargs)
    finally:
        logger.debug(
            "Backup worker finished: operation=%s duration_ms=%.3f",
            getattr(target, "__name__", type(target).__name__),
            (time.monotonic() - started) * 1000,
        )


def tree_paths(root, cancellation_event=None):
    """Check cancellation while enumerating large trees, before collecting them."""
    check_cancellation(cancellation_event)
    yield root
    if root.is_dir():
        for path in root.rglob("*"):
            check_cancellation(cancellation_event)
            yield path


class FileWork:
    """Aggregate filesystem timings and throttle metadata-only progress updates."""

    def __init__(self, operation, stage_callback=None, *, workers: int = 1):
        self.operation = operation
        self.stage_callback = stage_callback
        self.workers = max(1, int(workers))
        self.started = time.perf_counter()
        self._clock = time.monotonic
        self.last_progress = self._clock()
        self.timings: defaultdict[str, float] = defaultdict(float)
        self.files = 0
        self.bytes = 0
        self._lock = threading.Lock()

    @contextmanager
    def phase(self, name):
        started = time.perf_counter()
        try:
            yield
        finally:
            elapsed = time.perf_counter() - started
            with self._lock:
                self.timings[name] += elapsed

    def record_file(
        self,
        *,
        bytes_count: int = 0,
        files_count: int = 1,
        timings: dict[str, float] | None = None,
    ) -> None:
        """Thread-safely merge completed file counts and phase timings."""
        message = None
        with self._lock:
            self.files += files_count
            self.bytes += bytes_count
            if timings:
                for name, value in timings.items():
                    self.timings[name] += value
            if self.stage_callback is not None:
                moment = self._clock()
                if moment - self.last_progress >= 1:
                    message = (
                        f"{self.operation} ({self.files} files; {self.bytes} bytes)"
                    )
                    self.last_progress = moment
        if message is not None and self.stage_callback is not None:
            self.stage_callback(message)

    def progress(self, force=False):
        if self.stage_callback is None:
            return
        message = None
        with self._lock:
            moment = self._clock()
            if force or moment - self.last_progress >= 1:
                message = f"{self.operation} ({self.files} files; {self.bytes} bytes)"
                self.last_progress = moment
        if message is not None:
            self.stage_callback(message)

    def finish(self, status):
        total = time.perf_counter() - self.started
        with self._lock:
            timings_snapshot = dict(self.timings)
            files = self.files
            bytes_total = self.bytes
        phases = " ".join(
            f"{name}_ms={value * 1000:.3f}"
            for name, value in sorted(timings_snapshot.items())
        )
        worker_info = f" workers={self.workers}" if self.workers > 1 else ""
        logger.debug(
            "Backup file work: operation=%s status=%s%s files=%d bytes=%d %s other_ms=%.3f total_ms=%.3f",
            self.operation,
            status,
            worker_info,
            files,
            bytes_total,
            phases,
            max(0.0, total - sum(timings_snapshot.values())) * 1000,
            total * 1000,
        )
