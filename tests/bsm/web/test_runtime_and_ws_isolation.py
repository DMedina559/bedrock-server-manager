"""Standalone isolation tests for WebSocket transport and web runtime state."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from bedrock_server_manager.services.lifecycle import LifecyclePhase
from bedrock_server_manager.web.hosting.runtime import WebRuntime
from bedrock_server_manager.web.realtime.websocket_manager import ConnectionManager


@dataclass
class _FakeUser:
    username: str
    role: str = "admin"


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(json.loads(data))


async def test_connection_manager_delivers_to_topic_without_app_context() -> None:
    manager = ConnectionManager()
    ws = _FakeWebSocket()
    client_id = await manager.connect(ws, _FakeUser(username="alice"))  # type: ignore[arg-type]
    await manager.subscribe(client_id, "event:demo.ping")

    result = await manager.broadcast_to_topic(
        "event:demo.ping", {"type": "event", "data": {"ok": True}}
    )
    assert result.targeted == 1
    assert result.sent == 1
    assert ws.sent == [{"type": "event", "data": {"ok": True}}]

    await manager.disconnect(client_id)


def test_web_runtime_tracks_lifecycle_phase_standalone() -> None:
    runtime = WebRuntime()
    status = runtime.snapshot()
    assert status.phase == LifecyclePhase.STARTING
    runtime.ready()
    assert runtime.snapshot().phase == LifecyclePhase.READY
