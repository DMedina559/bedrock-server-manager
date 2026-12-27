"""Drag-and-drop extraction test for the generic events & operations engine."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

EVENTS_FILES = (
    "foundation/errors.py",
    "error.py",
    "events/bus.py",
    "events/context.py",
    "events/control.py",
    "events/models.py",
    "events/operations.py",
    "events/protocols.py",
    "events/publisher.py",
    "events/registry.py",
    "events/serialization.py",
)


def test_events_engine_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=EVENTS_FILES,
        script="""
        import asyncio
        from pydantic import BaseModel

        from vendored_app.error import OperationConflictError
        from vendored_app.events.bus import EventBus
        from vendored_app.events.models import EventDefinition
        from vendored_app.events.operations import OperationService, detached_operations
        from vendored_app.events.protocols import GuardedOperationConflictPolicy
        from vendored_app.events.registry import EventRegistry

        class AssetCreated(BaseModel):
            asset_id: str
            kind: str

        async def main() -> None:
            registry = EventRegistry()
            registry.register(
                EventDefinition(
                    name="asset.created",
                    description="Emitted when an asset is created",
                    public=True,
                ),
                payload_model=AssetCreated,
            )
            ops = OperationService(
                max_sequences=2,
                conflict_policy=GuardedOperationConflictPolicy({"asset.create"}),
            )
            bus = EventBus(registry=registry, operations=ops)

            received: list[str] = []

            async def on_asset(*, asset_id: str, kind: str) -> None:
                received.append(f"{asset_id}:{kind}")

            bus.subscribe(
                "asset.created",
                on_asset,
                owner="custom-app",
            )

            with ops.scope("asset.create", server_name="asset-1"):
                # A detached concurrent operation on the same target is rejected.
                with detached_operations():
                    try:
                        with ops.scope("asset.create", server_name="asset-1"):
                            pass
                    except OperationConflictError:
                        pass
                    else:
                        raise AssertionError("Expected OperationConflictError")

                record = await bus.emit(
                    "asset.created",
                    {"asset_id": "asset-1", "kind": "mesh"},
                )
                assert record.status == "completed"
                assert len(record.listeners) == 1
                assert record.listeners[0].status == "completed"

            # Slot is free after exiting the operation.
            with ops.scope("asset.create", server_name="asset-1"):
                pass

            assert received == ["asset-1:mesh"]

        asyncio.run(main())
        """,
    )
