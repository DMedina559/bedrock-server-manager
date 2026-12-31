"""Standalone tests for foundation ReentrantAsyncLock, progress scopes, and run_async."""

import asyncio

import pytest

from bedrock_server_manager.foundation.concurrency import ReentrantAsyncLock


def test_reentrant_async_lock_lifecycle():
    """Test ReentrantAsyncLock re-entrancy, cross-event-loop reset, and unacquired release."""
    lock = ReentrantAsyncLock()
    assert not lock.locked()

    async def run_loop_1():
        with pytest.raises(RuntimeError, match="Cannot release un-acquired lock"):
            lock.release()
        async with lock:
            assert lock.locked()
            async with lock:
                assert lock.locked()
                assert lock._count == 2
            assert lock._count == 1
            assert lock.locked()
        assert not lock.locked()
        assert lock._count == 0
        await lock.acquire()
        assert lock.locked()

    asyncio.run(run_loop_1())

    async def run_loop_2():
        await lock.acquire()
        assert lock.locked()
        lock.release()
        assert not lock.locked()

    asyncio.run(run_loop_2())


async def test_progress_scope_nesting_and_noop():
    from bedrock_server_manager.foundation.progress import progress_scope, report_stage

    # No active reporter is a safe no-op
    await report_stage("ignored")

    outer: list[str] = []
    inner: list[str] = []

    async def record_outer(msg: str) -> None:
        outer.append(msg)

    async def record_inner(msg: str) -> None:
        inner.append(msg)

    with progress_scope(record_outer):
        await report_stage("step1")
        with progress_scope(record_inner):
            await report_stage("step2")
        await report_stage("step3")

    await report_stage("ignored_after")
    assert outer == ["step1", "step3"]
    assert inner == ["step2"]


async def test_run_async_and_reentrant_lock_timeout():
    from bedrock_server_manager.foundation.concurrency import run_in_thread
    from bedrock_server_manager.utils.general import run_async

    async def _sample():
        return "done"

    # Inside a running loop, run_async executes in a dedicated worker thread
    assert run_async(_sample()) == "done"
    # Outside any running loop, run_async runs directly via asyncio.run
    assert await run_in_thread(lambda: run_async(_sample())) == "done"

    # ReentrantAsyncLock raises TimeoutError when contended past timeout
    lock = ReentrantAsyncLock()
    acquired = asyncio.Event()
    release = asyncio.Event()

    async def holder():
        async with lock:
            acquired.set()
            await release.wait()

    holder_task = asyncio.create_task(holder())
    await acquired.wait()
    try:
        with pytest.raises(TimeoutError):
            await lock.acquire(timeout=0.02)
        assert lock.waiting == 0
    finally:
        release.set()
        await holder_task
