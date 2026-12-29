"""Keep synchronous workers owned until their execution actually finishes."""

import asyncio
import concurrent.futures
import inspect
import logging
import threading
import time
from dataclasses import dataclass
from typing import IO, Any, Callable, TypedDict, TypeVar

from .progress import report_stage

Result = TypeVar("Result")
logger = logging.getLogger(__name__)


@dataclass
class _Worker:
    submitted_at: float
    started_at: float | None = None
    cancelled_at: float | None = None


_workers: dict[asyncio.Task, _Worker] = {}
_workers_lock = threading.Lock()


class WorkerSnapshot(TypedDict):
    running: int
    queued: int
    draining: int
    oldest_draining_seconds: float | None


def check_cancellation(cancellation_event: threading.Event | None) -> None:
    """Stop a cooperative worker before its next unit of filesystem work."""
    if cancellation_event is not None and cancellation_event.is_set():
        raise InterruptedError("Worker cancellation requested.")


def copy_stream(
    source: IO[bytes],
    target: IO[bytes],
    cancellation_event: threading.Event | None = None,
    *,
    on_chunk: Callable[[bytes], None] | None = None,
) -> None:
    """Copy in bounded chunks and check cancellation between reads and writes."""
    while True:
        check_cancellation(cancellation_event)
        chunk = source.read(1024 * 1024)
        if not chunk:
            break
        check_cancellation(cancellation_event)
        target.write(chunk)
        if on_chunk is not None:
            on_chunk(chunk)


def worker_snapshot() -> WorkerSnapshot:
    """Return metadata-only pressure for workers owned by the current loop."""
    loop = asyncio.get_running_loop()
    with _workers_lock:
        snapshot = list(_workers.items())
    workers = [record for task, record in snapshot if task.get_loop() is loop]
    draining = [record for record in workers if record.cancelled_at is not None]
    return {
        "running": sum(record.started_at is not None for record in workers),
        "queued": sum(record.started_at is None for record in workers),
        "draining": len(draining),
        "oldest_draining_seconds": max(
            (
                max(0, time.monotonic() - record.cancelled_at)
                for record in draining
                if record.cancelled_at is not None
            ),
            default=None,
        ),
    }


async def run_in_thread(
    target: Callable[..., Result], *args: Any, **kwargs: Any
) -> Result:
    cancellation_event = threading.Event()
    try:
        signature = inspect.signature(target)
        parameter = signature.parameters.get("cancellation_event")
        if (
            parameter is not None
            and parameter.kind != inspect.Parameter.POSITIONAL_ONLY
        ):
            supplied = signature.bind_partial(*args, **kwargs).arguments
            if "cancellation_event" not in supplied:
                kwargs["cancellation_event"] = cancellation_event
            elif isinstance(supplied["cancellation_event"], threading.Event):
                cancellation_event = supplied["cancellation_event"]
    except (TypeError, ValueError):
        pass
    record = _Worker(submitted_at=time.monotonic())
    worker_name = getattr(target, "__qualname__", type(target).__name__)

    def invoke() -> Result:
        record.started_at = time.monotonic()
        return target(*args, **kwargs)

    worker = asyncio.create_task(asyncio.to_thread(invoke))
    with _workers_lock:
        _workers[worker] = record

    def _cleanup_worker(task: asyncio.Task) -> None:
        with _workers_lock:
            _workers.pop(task, None)

    worker.add_done_callback(_cleanup_worker)
    try:
        await asyncio.wait({worker})
        return worker.result()
    except asyncio.CancelledError:
        record.cancelled_at = time.monotonic()
        cancellation_event.set()
        logger.warning(
            "Worker cancellation requested: %s; waiting for worker to stop",
            worker_name,
        )
        while not worker.done():
            try:
                await asyncio.wait({worker})
            except asyncio.CancelledError:
                continue
        if not worker.cancelled():
            error = worker.exception()
            if error is not None and not isinstance(error, InterruptedError):
                logger.warning(
                    "Worker failed while draining after cancellation: %s",
                    worker_name,
                    exc_info=(type(error), error, error.__traceback__),
                )
        logger.debug(
            "Worker drained after cancellation: %s (%.3f seconds)",
            worker_name,
            time.monotonic() - record.cancelled_at,
        )
        raise


def run_async(coro: Any) -> Any:
    """Run a coroutine from synchronous CLI code.

    The legacy active-loop path blocks its caller and uses another event loop.
    Async consumers must await their coroutine directly; loop-bound application
    resources must remain on their owning loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            return executor.submit(lambda: asyncio.run(coro)).result()


class ReentrantAsyncLock:
    """A re-entrant lock for asyncio tasks to prevent deadlocks when re-entering locked operations."""

    def __init__(self) -> None:
        self._lock: asyncio.Lock | None = None
        self._owner: Any = None
        self._count = 0
        self._waiting = 0
        self._created_loop: asyncio.AbstractEventLoop | None = None

    def _get_lock(self) -> asyncio.Lock:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if self._lock is None:
            self._lock = asyncio.Lock()
            self._created_loop = loop
        elif loop is not None:
            owner_loop = None
            if self._owner is not None and hasattr(self._owner, "get_loop"):
                try:
                    owner_loop = self._owner.get_loop()
                except Exception:
                    pass

            lock_loop = getattr(self._lock, "_loop", None)

            if (
                self._created_loop is not loop
                or (self._created_loop is not None and self._created_loop.is_closed())
                or (
                    lock_loop is not None
                    and (lock_loop is not loop or lock_loop.is_closed())
                )
                or (
                    owner_loop is not None
                    and (owner_loop is not loop or owner_loop.is_closed())
                )
            ):
                self._lock = asyncio.Lock()
                self._created_loop = loop
                self._owner = None
                self._count = 0
                self._waiting = 0

        return self._lock

    async def acquire(self, timeout: float | None = None) -> bool:
        lock = self._get_lock()
        me = asyncio.current_task()
        if me is not None and self._owner == me:
            self._count += 1
            return True

        started = time.monotonic()
        contended = lock.locked()
        if contended:
            logger.debug("Waiting for operation lock (timeout_seconds=%s)", timeout)
            await report_stage("Waiting for another operation")
        self._waiting += 1
        try:
            if timeout is not None:
                async with asyncio.timeout(timeout):
                    await lock.acquire()
            else:
                await lock.acquire()
        except TimeoutError:
            logger.warning(
                "Operation lock timed out after %.3f seconds",
                time.monotonic() - started,
            )
            raise
        finally:
            self._waiting -= 1

        if contended:
            logger.debug(
                "Operation lock acquired after %.3f seconds", time.monotonic() - started
            )
        self._owner = me
        self._count = 1
        return True

    def release(self) -> None:
        lock = self._get_lock()
        me = asyncio.current_task()
        if me is None or self._owner != me:
            raise RuntimeError(
                "Cannot release un-acquired lock or lock owned by another task"
            )
        self._count -= 1
        if self._count == 0:
            self._owner = None
            lock.release()

    @property
    def waiting(self) -> int:
        return self._waiting

    def locked(self) -> bool:
        lock = self._get_lock()
        return bool(lock.locked())

    async def __aenter__(self) -> "ReentrantAsyncLock":
        await self.acquire()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()
