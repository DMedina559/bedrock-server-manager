"""Standalone isolation tests for scheduler engine and runner primitives."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bedrock_server_manager.scheduler.engine import occurrences, signature
from bedrock_server_manager.scheduler.runner import (
    activation,
    candidate,
    clear_lease,
    has_active_lease,
)


def test_scheduler_engine_occurrences_and_signature_are_deterministic() -> None:
    config = {
        "enabled": True,
        "time": "04:30",
        "timezone": "UTC",
        "weekdays": [0, 1, 2, 3, 4, 5, 6],
        "catch_up": True,
    }
    moment = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
    slots_a = occurrences(config, moment)
    slots_b = occurrences(config, moment)
    assert slots_a == slots_b
    assert len(slots_a) > 0
    assert signature(config) == signature(dict(config))


def test_scheduler_runner_candidate_respects_active_lease() -> None:
    config = {
        "enabled": True,
        "time": "04:00",
        "timezone": "UTC",
        "weekdays": [0, 1, 2, 3, 4, 5, 6],
        "catch_up": True,
    }
    now = datetime(2026, 12, 26, 4, 15, tzinfo=timezone.utc)
    record = activation(config, moment=now - timedelta(hours=2))
    record["requested_slot"] = now.isoformat()

    assert candidate(config, record, now, name="sched-1") is not None

    record["lease"] = "lease-1"
    record["lease_expires_at"] = (now + timedelta(minutes=30)).isoformat()
    assert has_active_lease(record, moment=now) is True
    assert candidate(config, record, now, name="sched-1") is None

    clear_lease(record)
    assert has_active_lease(record, moment=now) is False


async def test_scheduler_service_accepts_injected_repository_without_app_context() -> (
    None
):
    from bedrock_server_manager.scheduler.service import Scheduler

    class _FakeScheduleRepo:
        async def list(self) -> list[tuple[str, dict, dict]]:
            return [
                (
                    "sched-1",
                    {
                        "targets": {"servers": ["srv-1"]},
                        "task": "demo:task",
                        "enabled": True,
                    },
                    {"status": "waiting"},
                )
            ]

    scheduler = Scheduler(
        context=None,
        repository=_FakeScheduleRepo(),  # type: ignore[arg-type]
        register_builtins=False,
    )
    configs = await scheduler.configurations("srv-1")
    assert list(configs.keys()) == ["sched-1"]
    assert await scheduler.configurations("other") == {}
