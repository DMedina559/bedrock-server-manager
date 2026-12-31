"""Drag-and-drop extraction test for generic state primitives and revision clock."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

STATE_PRIMITIVE_FILES = (
    "state/primitives.py",
    "foundation/revision.py",
)


def test_state_primitives_run_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=STATE_PRIMITIVE_FILES,
        script="""
        from vendored_app.state.primitives import (
            EntityStateMap,
            PersistentRecord,
            json_equal,
        )
        from vendored_app.foundation.revision import RevisionClock, StateRevision

        class DeviceRecord(PersistentRecord):
            device_id: str
            name: str
            online: bool = False

        class DeviceStateMap(EntityStateMap[DeviceRecord]):
            _model_type = DeviceRecord
            _key_field = "device_id"

        clock = RevisionClock()
        first = clock.capture()
        second = clock.capture()
        assert second["revision"] > first["revision"]
        assert second["epoch"] == first["epoch"]

        devices = DeviceStateMap()
        devices.set(DeviceRecord(device_id="dev-1", name="sensor-a", online=True))
        devices.mark_dirty("dev-1")
        assert devices.is_dirty
        assert "dev-1" in devices.dirty_keys
        snap = devices.get("dev-1")
        assert snap is not None and snap.name == "sensor-a"
        assert json_equal({"a": [1, 2]}, {"a": [1, 2]})
        assert not json_equal({"a": 1}, {"a": 2})

        devices.clear_dirty()
        assert not devices.is_dirty
        devices.remove("dev-1")
        assert devices.get("dev-1") is None
        assert devices.count == 0

        rev = StateRevision(**clock.capture())
        assert rev.revision >= second["revision"]
        """,
    )
