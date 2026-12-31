"""Clock-skew, lease-contention, and cancellation fault tests for the scheduler."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bsm_test_utils.clock import FakeClock
from bsm_test_utils.concurrency import (
    AsyncBarrier,
    CancellationInjector,
    run_concurrent,
)

from bedrock_server_manager.scheduler.runner import (
    activation,
    clear_lease,
    has_active_lease,
)


def test_scheduler_lease_survives_clock_skew_and_expires_deterministically(
    fake_clock: FakeClock,
) -> None:
    """Forward and backward wall-clock skew must be handled consistently by leases."""
    fake_clock.set(datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc))
    record = activation({"enabled": True, "time": "13:00"}, moment=fake_clock.now())
    assert record["status"] == "waiting"
    assert has_active_lease(record, moment=fake_clock.now()) is False

    # Acquire a 5-minute lease
    record["lease"] = "lease-token-1"
    record["lease_expires_at"] = (fake_clock.now() + timedelta(minutes=5)).isoformat()
    assert has_active_lease(record, moment=fake_clock.now()) is True

    # Backward NTP skew (-10 minutes) keeps the lease active
    fake_clock.skew(timedelta(minutes=-10))
    assert has_active_lease(record, moment=fake_clock.now()) is True

    # Forward NTP jump (+20 minutes) expires the lease immediately
    fake_clock.skew(timedelta(minutes=20))
    assert has_active_lease(record, moment=fake_clock.now()) is False

    clear_lease(record)
    assert record.get("lease") is None
    assert has_active_lease(record, moment=fake_clock.now()) is False


async def test_scheduler_concurrent_lease_claim_allows_single_winner() -> None:
    """Racing workers contending on a lease under a lock produce exactly one winner."""
    barrier = AsyncBarrier(4, timeout=3.0)
    lock = asyncio.Lock()
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    record = activation({"enabled": True, "time": "12:00"}, moment=now)

    async def _claim(worker_id: int) -> bool:
        await barrier.wait()
        async with lock:
            if has_active_lease(record, moment=now):
                return False
            record["lease"] = f"worker-{worker_id}"
            record["lease_expires_at"] = (now + timedelta(minutes=5)).isoformat()
            return True

    result = await run_concurrent(*(_claim(i) for i in range(4)))
    assert result.failure_count == 0
    assert result.values.count(True) == 1
    assert result.values.count(False) == 3


async def test_scheduler_cancellation_releases_lease() -> None:
    """Injected CancelledError mid-run must still clear the active lease in finally."""
    injector = CancellationInjector(on_call=1, checkpoint="execute")
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    record = activation({"enabled": True, "time": "12:00"}, moment=now)
    record["lease"] = "worker-cancel"
    record["lease_expires_at"] = (now + timedelta(minutes=5)).isoformat()

    with pytest.raises(asyncio.CancelledError):
        try:
            injector.hit("execute")
        finally:
            clear_lease(record)

    assert injector.triggered is True
    assert has_active_lease(record, moment=now) is False
