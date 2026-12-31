"""Standalone scheduler timezone, DST, target model, and execution planner tests."""

from datetime import datetime, timedelta, timezone

import pytest

from bedrock_server_manager.error import UserInputError
from bedrock_server_manager.scheduler.engine import occurrences
from bedrock_server_manager.scheduler.planner import (
    ExecutionPlanner,
    build_idempotency_key,
    build_target_key,
)
from bedrock_server_manager.scheduler.runner import has_active_lease
from bedrock_server_manager.scheduler.targets import (
    ServerPlayerTargetModel,
    ServerTargetModel,
)
from bedrock_server_manager.scheduler.tasks import TaskDefinition
from bedrock_server_manager.state.settings import ScheduledTask


def test_pacific_schedule_observes_daylight_saving():
    from bedrock_server_manager.scheduler.engine import occurrences

    config = ScheduledTask(
        task="backup:create",
        targets={"servers": ["test"]},
        time="14:42",
        timezone="America/Los_Angeles",
    ).model_dump()
    winter = datetime(2026, 1, 1, tzinfo=timezone.utc)
    summer = datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert {slot.hour for slot in occurrences(config, winter)} == {22}
    assert {slot.hour for slot in occurrences(config, summer)} == {21}


def test_named_timezone_uses_portable_tzdata_when_system_lookup_fails(monkeypatch):
    from zoneinfo import ZoneInfoNotFoundError

    from bedrock_server_manager.foundation import timezones

    def missing(name):
        raise ZoneInfoNotFoundError(name)

    monkeypatch.setattr(timezones, "ZoneInfo", missing)
    timezones.resolve_timezone.cache_clear()
    zone = timezones.resolve_timezone("America/Los_Angeles")
    assert datetime(2026, 1, 1, tzinfo=zone).utcoffset() == timedelta(hours=-8)
    assert datetime(2026, 7, 1, tzinfo=zone).utcoffset() == timedelta(hours=-7)


@pytest.mark.parametrize(
    "day,time,hour", [("2026-03-08", "02:30", 10), ("2026-11-01", "01:30", 8)]
)
def test_dst_gap_and_fold_have_explicit_first_occurrence(day, time, hour):
    config = ScheduledTask(
        task="backup:verify",
        targets={"servers": ["test"]},
        timezone="America/Los_Angeles",
        time=time,
    ).model_dump()
    moment = datetime.fromisoformat(day + "T12:00:00+00:00")
    slots = occurrences(config, moment)
    assert all(a < b for a, b in zip(slots, slots[1:]))
    matches = [slot for slot in slots if slot.date() == moment.date()]
    assert len(matches) == 1 and matches[0].hour == hour and matches[0].minute == 30


async def test_naive_lease_timestamps_do_not_raise():
    assert has_active_lease({"lease": "l1", "lease_expires_at": "2099-01-01T00:00:00"})
    assert has_active_lease({"lease": "l1", "lease_expires_at": 12345})


def test_target_models_enforce_explicit_lists_without_all_selector():
    model = ServerTargetModel(servers=["alpha", "beta", "alpha"])
    assert model.servers == ["alpha", "beta"]

    with pytest.raises(ValueError):
        ServerTargetModel(servers="all")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        ServerTargetModel(servers=[])

    with pytest.raises(ValueError):
        ServerTargetModel(servers=["   "])

    schema = ServerPlayerTargetModel.model_json_schema()
    assert schema["properties"]["servers"]["x-bsm-resource"] == "servers"
    assert schema["properties"]["players"]["x-bsm-resource"] == "players"


def test_execution_planner_fan_out_composite_batch_stagger_and_cap():
    planner = ExecutionPlanner(max_fan_out=4)

    async def noop(**kwargs):
        return None

    composite_def = TaskDefinition(
        name="demo:composite",
        handler=noop,
        target_model=ServerPlayerTargetModel,
        fan_out=True,
    )
    now = datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc)
    plan = planner.plan(
        "s1",
        {
            "targets": {"servers": ["s1", "s2"], "players": ["p1", "p2"]},
            "execution": {"mode": "staggered", "delay_seconds": 30},
        },
        composite_def,
        slot="slot-1",
        now=now,
    )
    assert len(plan.targets) == 4
    assert [t.target_key for t in plan.targets] == [
        "players:p1|servers:s1",
        "players:p2|servers:s1",
        "players:p1|servers:s2",
        "players:p2|servers:s2",
    ]
    assert plan.targets[0].not_before is None
    assert plan.targets[1].not_before == (now + timedelta(seconds=30)).isoformat()
    assert plan.targets[2].not_before == (now + timedelta(seconds=60)).isoformat()
    assert plan.targets[3].not_before == (now + timedelta(seconds=90)).isoformat()

    # Exceeding max_fan_out raises UserInputError
    with pytest.raises(UserInputError, match="exceeding|more than"):
        planner.plan(
            "s1",
            {
                "targets": {"servers": ["s1", "s2", "s3"], "players": ["p1", "p2"]},
                "execution": {"mode": "parallel"},
            },
            composite_def,
            slot="slot-2",
            now=now,
        )

    # Batch mode produces 1 unit with full payload
    batch_def = TaskDefinition(
        name="demo:batch",
        handler=noop,
        target_model=ServerTargetModel,
        fan_out=False,
        execution_modes=("parallel",),
    )
    batch_plan = planner.plan(
        "b1",
        {
            "targets": {"servers": ["s1", "s2"]},
            "execution": {"mode": "parallel"},
        },
        batch_def,
        slot="slot-3",
        now=now,
    )
    assert len(batch_plan.targets) == 1
    assert batch_plan.targets[0].target_key == "batch"
    assert batch_plan.targets[0].target_payload == {"servers": ["s1", "s2"]}

    # Targetless task rejects non-empty targets
    global_def = TaskDefinition(
        name="demo:global",
        handler=noop,
        target_model=None,
        execution_modes=("parallel",),
    )
    with pytest.raises(UserInputError, match="does not accept targets"):
        planner.validate_targets(global_def, {"servers": ["s1"]})


def test_target_key_and_idempotency_key_prevent_type_and_delimiter_collisions():
    k_int = build_target_key({"a": 1})
    k_str = build_target_key({"a": "1"})
    assert k_int != k_str

    k_delim_1 = build_target_key({"a": "x|b:y"})
    k_delim_2 = build_target_key({"a": "x", "b": "y"})
    assert k_delim_1 != k_delim_2

    idem_int = build_idempotency_key("slot-1", k_int, target_payload={"a": 1})
    idem_str = build_idempotency_key("slot-1", k_str, target_payload={"a": "1"})
    assert idem_int != idem_str
    assert len(idem_int) <= 255
