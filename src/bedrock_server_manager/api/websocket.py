# bedrock_server_manager/api/websocket.py
"""Provide API functions for interacting with WebSockets and managing real-time data
providers.
"""

from typing import Literal

from ..context import AppContext
from ..error import IncompleteOperationError
from ..models.common import DeliveryResult
from ..models.websocket import (
    BroadcastRequest,
    BroadcastResponse,
    PublishWsEventRequest,
    PublishWsEventResponse,
    SendToClientRequest,
    SendToClientResponse,
    SendToUserRequest,
    SendToUserResponse,
)
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope


def _delivery_status(
    result: DeliveryResult,
) -> Literal["success", "partial", "skipped"]:
    if result.failed and not result.sent:
        raise IncompleteOperationError("WebSocket dispatch failed.", result)
    if not result.sent:
        return "skipped"
    return "partial" if result.failed or result.unavailable else "success"


@api_method("websocket_broadcast", required_scope=PluginScope.WEBSOCKET_SEND)
async def broadcast(
    request: BroadcastRequest, *, app_context: AppContext
) -> BroadcastResponse:
    """Broadcasts a JSON payload to all WebSocket clients subscribed to a given topic."""
    topic = request.topic
    data = request.data
    if (
        isinstance(data, dict)
        and "topic" in data
        and ("data" in data or "type" in data)
    ):
        message = data
    else:
        message = {"type": "broadcast", "topic": topic, "data": data}
    delivery = await app_context.connection_manager.broadcast_to_topic(topic, message)
    return BroadcastResponse(
        status=_delivery_status(delivery),
        delivery=delivery,
        message=f"Wrote broadcast to {delivery.sent} client(s).",
    )


@api_method("websocket_send_to_user", required_scope=PluginScope.WEBSOCKET_SEND)
async def send_to_user(
    request: SendToUserRequest, *, app_context: AppContext
) -> SendToUserResponse:
    """Sends a JSON payload to all active WebSocket connections belonging to a user."""
    username = request.username
    delivery = await app_context.connection_manager.send_to_user(username, request.data)
    return SendToUserResponse(
        status=_delivery_status(delivery),
        delivery=delivery,
        message=f"Wrote message to {delivery.sent} connection(s) for '{username}'.",
    )


@api_method("websocket_send_to_client", required_scope=PluginScope.WEBSOCKET_SEND)
async def send_to_client(
    request: SendToClientRequest, *, app_context: AppContext
) -> SendToClientResponse:
    """Sends a JSON payload directly to a specific connected WebSocket client ID."""
    delivery = await app_context.connection_manager.send_to_client(
        request.data, request.client_id
    )
    return SendToClientResponse(
        status=_delivery_status(delivery),
        delivery=delivery,
        message=f"Client dispatch: {delivery.sent} written, {delivery.unavailable} unavailable.",
    )


@api_method("websocket_publish_ws_event", required_scope=PluginScope.WEBSOCKET_SEND)
async def publish_ws_event(
    request: PublishWsEventRequest, *, app_context: AppContext
) -> PublishWsEventResponse:
    """Publishes a custom WebSocket event to topic 'ws_event:{event_name}'."""
    delivery = await app_context.connection_manager.publish_ws_event(
        request.event_name, request.data
    )
    return PublishWsEventResponse(
        status=_delivery_status(delivery),
        delivery=delivery,
        message=f"Event written to {delivery.sent} client(s).",
    )
