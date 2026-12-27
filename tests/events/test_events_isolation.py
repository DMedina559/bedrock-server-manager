"""Standalone isolation tests for the events and operations subsystem."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from bedrock_server_manager.error import OperationConflictError
from bedrock_server_manager.events.bus import EventBus
from bedrock_server_manager.events.models import (
    DeliveryResult,
    EventDefinition,
    EventEnvelope,
)
from bedrock_server_manager.events.operations import OperationService
from bedrock_server_manager.events.protocols import GuardedOperationConflictPolicy
from bedrock_server_manager.events.registry import EventRegistry
from bedrock_server_manager.events.websocket import attach_websocket_observer


class _DemoPayload(BaseModel):
    widget_id: str
    count: int


class _FakeTopicPublisher:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []

    async def broadcast_to_topic(
        self, topic: str, message: dict[str, Any]
    ) -> DeliveryResult:
        self.published.append((topic, message))
        return DeliveryResult(targeted=1, sent=1)


async def test_event_bus_runs_with_injected_empty_registry_and_custom_policy() -> None:
    registry = EventRegistry()
    registry.register(
        EventDefinition(name="widget.created", phase="after", owner="demo"),
        _DemoPayload,
    )
    policy = GuardedOperationConflictPolicy({"widget.sync"})
    operations = OperationService(conflict_policy=policy)
    bus = EventBus(registry=registry, operations=operations)

    # Injected registry does not inherit BSM builtin events.
    assert registry.declared("widget.created") is True
    assert registry.declared("after_server_start") is False

    received: list[EventEnvelope] = []
    bus.subscribe(
        "widget.created",
        lambda event: received.append(event),
        owner="demo",
        observer=True,
    )

    publisher = _FakeTopicPublisher()
    attach_websocket_observer(bus, publisher)

    await bus.emit("widget.created", {"widget_id": "w1", "count": 3}, source="demo")
    await bus.close()

    assert len(received) == 1
    assert received[0].data == {"widget_id": "w1", "count": 3}
    assert len(publisher.published) == 1
    topic, payload = publisher.published[0]
    assert topic == "event:widget.created"
    assert payload["data"] == {"widget_id": "w1", "count": 3}


def test_operation_service_uses_injected_conflict_policy() -> None:
    policy = GuardedOperationConflictPolicy({"custom.deploy"})
    service = OperationService(conflict_policy=policy)

    # Non-guarded operation does not conflict even on the same target.
    with service.scope("custom.inspect", server_name="node-a"):
        with service.scope("custom.inspect", server_name="node-a"):
            pass

    # Guarded operations conflict across distinct sequences on the same target.
    with service.scope("custom.deploy", server_name="node-a"):
        from bedrock_server_manager.events.operations import detached_operations

        with detached_operations():
            with pytest.raises(OperationConflictError):
                with service.scope("custom.deploy", server_name="node-a"):
                    pass


def test_operation_service_does_not_leak_sequence_when_policy_raises() -> None:
    class _ExplodingPolicy:
        def __init__(self) -> None:
            self.should_fail = True

        def find_conflict(self, running, *, name, server_name, sequence_id):
            if self.should_fail:
                raise RuntimeError("policy failure")
            return None

    policy = _ExplodingPolicy()
    service = OperationService(max_sequences=1, conflict_policy=policy)

    with pytest.raises(RuntimeError, match="policy failure"):
        with service.scope("custom.deploy", server_name="node-a"):
            pass

    assert service.activity().active_sequences == 0
    policy.should_fail = False
    with service.scope("custom.deploy", server_name="node-a"):
        assert service.activity().active_sequences == 1
