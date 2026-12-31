"""Standalone isolation tests for generic state primitives and revision clock."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

import pytest

from bedrock_server_manager.foundation.revision import RevisionClock, StateRevision
from bedrock_server_manager.state.primitives import (
    EntityStateMap,
    PersistentRecord,
    json_equal,
)


class _WidgetRecord(PersistentRecord):
    widget_id: str
    enabled: bool = False
    count: int = 0


@dataclass
class _WidgetStateMap(EntityStateMap[_WidgetRecord]):
    _model_type: ClassVar[type[PersistentRecord]] = _WidgetRecord
    _key_field: ClassVar[str] = "widget_id"


def test_entity_state_map_dirty_tracking_and_isolation() -> None:
    state = _WidgetStateMap()
    record = _WidgetRecord(widget_id="w1", enabled=True, count=2)
    state.set(record)
    assert state.is_dirty is True
    assert state.dirty_keys == {"w1"}

    # Mutating returned snapshot must not mutate stored state.
    snapshot = state.get("w1")
    assert snapshot is not None
    snapshot.count = 99
    fresh = state.get("w1")
    assert fresh is not None and fresh.count == 2

    state.publish(_WidgetRecord(widget_id="w1", enabled=True, count=5))
    assert state.is_dirty is False
    assert state.dirty_keys == set()


def test_json_equal_distinguishes_bool_and_int() -> None:
    assert json_equal({"v": True}, {"v": 1}) is False
    assert json_equal({"a": 1, "b": 2}, {"b": 2, "a": 1}) is True


def test_revision_clock_and_state_revision_validation() -> None:
    clock = RevisionClock()
    first = clock.capture()
    second = clock.capture()
    assert first["epoch"] == second["epoch"]
    assert second["revision"] == first["revision"] + 1

    rev = StateRevision(epoch=first["epoch"], revision=first["revision"])
    assert rev.revision == 1
    with pytest.raises(ValueError):
        StateRevision(epoch=first["epoch"], revision=None)
