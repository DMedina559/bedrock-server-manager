import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bedrock_server_manager.web.realtime.websocket_manager import ConnectionManager
from bedrock_server_manager.web.schemas import UserResponse


@pytest.fixture
def connection_manager():
    return ConnectionManager()


@pytest.fixture
def socket_user():
    return UserResponse(
        id=1,
        username="user1",
        identity_type="jwt",
        role="user",
        is_active=True,
        theme="default",
    )


@pytest.fixture
def mock_websocket():
    ws = MagicMock()
    ws.send_text = AsyncMock()
    return ws


async def test_real_socket_connect_disconnect(app_context, subscribed_socket):
    manager = app_context.connection_manager
    async with subscribed_socket("topicA", "topicB"):
        assert len(manager.active_connections) == 1
        client_id = next(iter(manager.active_connections))
        assert set(manager.subscriptions["topicA"]) == {client_id}
        assert set(manager.subscriptions["topicB"]) == {client_id}
    async with asyncio.timeout(5):
        while manager.active_connections:
            await asyncio.sleep(0.01)
    assert not manager.subscriptions


async def test_direct_and_user_delivery_to_real_sockets(
    app_context, subscribed_socket, test_admin_user
):
    import json

    manager = app_context.connection_manager
    async with subscribed_socket() as first, subscribed_socket() as second:
        clients = list(manager.active_connections)
        await manager.send_to_client({"direct": True}, clients[0])
        async with asyncio.timeout(5):
            assert json.loads(await first.recv()) == {"direct": True}
        await manager.send_to_user(test_admin_user.username, {"alert": "update"})
        async with asyncio.timeout(5):
            assert json.loads(await first.recv()) == {"alert": "update"}
            assert json.loads(await second.recv()) == {"alert": "update"}


@pytest.mark.parametrize("subscription", ["my_topic", "*"])
async def test_topic_broadcast_reaches_only_real_subscribers(
    app_context, subscribed_socket, subscription
):
    import json

    manager = app_context.connection_manager
    async with (
        subscribed_socket(subscription) as subscribed,
        subscribed_socket() as other,
    ):
        await manager.broadcast_to_topic("my_topic", {"topic_data": 123})
        clients = list(manager.active_connections)
        await manager.send_to_client({"sentinel": True}, clients[-1])
        async with asyncio.timeout(5):
            assert json.loads(await subscribed.recv()) == {"topic_data": 123}
            assert json.loads(await other.recv()) == {"sentinel": True}


async def test_websocket_disconnect_on_send_error(
    connection_manager, mock_websocket, socket_user
):
    """Test that a client is disconnected if sending a message fails."""
    mock_websocket.send_text.side_effect = RuntimeError("WebSocket is not connected")

    client_id = await connection_manager.connect(mock_websocket, socket_user)

    await connection_manager.send_to_client({"test": 1}, client_id)

    # Client should be removed from active connections
    assert client_id not in connection_manager.active_connections


async def test_unregister_plugin_providers(connection_manager):
    """Test unregistering all data providers belonging to a specific plugin."""

    def handler1():
        pass

    def handler2():
        pass

    def handler3():
        pass

    connection_manager.register_data_provider("topic1", handler1, "plugin_a")
    connection_manager.register_data_provider("topic2", handler2, "plugin_a")
    connection_manager.register_data_provider("topic3", handler3, "plugin_b")

    connection_manager.unregister_plugin_providers("plugin_a")

    assert connection_manager.get_data_provider("topic1") is None
    assert connection_manager.get_data_provider("topic2") is None
    assert connection_manager.get_data_provider("topic3") == handler3


async def test_publish_ws_event(app_context, subscribed_socket):
    import json

    async with subscribed_socket("ws_event:custom_event") as socket:
        await app_context.connection_manager.publish_ws_event(
            "custom_event", {"key": "val"}
        )
        async with asyncio.timeout(5):
            assert json.loads(await socket.recv()) == {
                "type": "ws_event",
                "event": "custom_event",
                "topic": "ws_event:custom_event",
                "data": {"key": "val"},
            }


async def test_account_change_revokes_socket_before_delivery():
    from unittest.mock import AsyncMock

    from bedrock_server_manager.state.models import UserInfoState
    from bedrock_server_manager.web.realtime.websocket_manager import ConnectionManager
    from bedrock_server_manager.web.schemas.users import UserResponse

    user = UserInfoState(id=1, username="owner", role="admin")
    manager = ConnectionManager(user_provider=lambda name: user)
    socket = AsyncMock()
    client = await manager.connect(
        socket, UserResponse.model_validate(user, from_attributes=True)
    )
    await manager.subscribe(client, "*")
    user = UserInfoState(id=1, username="owner", role="user", is_active=False)
    await manager.broadcast_to_topic("private", {"data": "secret"})
    socket.send_text.assert_not_awaited()
    socket.close.assert_awaited_once()
    assert not manager.active_connections
    assert not manager.subscriptions


async def test_websocket_close_has_deadline():
    cm = ConnectionManager()
    cm.io_timeout = 0.01
    closing = asyncio.Event()
    release = asyncio.Event()

    async def close(**kwargs):
        closing.set()
        await release.wait()

    socket = SimpleNamespace(close=close)
    user = UserResponse(
        id=1, username="test", role="admin", is_active=True, theme="default"
    )
    await cm.connect(socket, user)
    shutdown = asyncio.create_task(cm.shutdown())
    await closing.wait()
    await asyncio.wait_for(shutdown, 0.5)
    assert not cm.active_connections


async def test_stalled_websocket_send_disconnects():
    manager = ConnectionManager()
    manager.io_timeout = 0.01

    async def send_text(data):
        await asyncio.Event().wait()

    socket = SimpleNamespace(send_text=send_text)
    user = UserResponse(
        id=1, username="test", role="admin", is_active=True, theme="default"
    )
    client_id = await manager.connect(socket, user)
    await manager.subscribe(client_id, "updates")
    await asyncio.wait_for(manager.send_to_client({"value": 1}, client_id), 0.5)
    assert client_id not in manager.active_connections
    assert "updates" not in manager.subscriptions


async def test_each_received_frame_refreshes_once_and_never_reuses_another_frame(
    socket_user, mock_websocket
):
    from bedrock_server_manager.web.security.authorization import Authorization

    authorization = Authorization(
        user_id=socket_user.id,
        username=socket_user.username,
        owner_id="owner",
        permissions=frozenset({"account:read"}),
        servers={},
        grants=None,
    )
    resolver = AsyncMock(return_value=authorization)
    authorizer = AsyncMock(return_value=True)
    manager = ConnectionManager(
        authorization_resolver=resolver, topic_authorizer=authorizer
    )
    client_id = await manager.connect(
        mock_websocket, socket_user, authorization=authorization
    )
    assert await manager.authorize_frame(client_id, "access-policy")
    resolver.assert_awaited_once()
    authorizer.assert_awaited_once_with(authorization, "access-policy")
    assert await manager.authorize_frame(client_id, None)  # Unsubscribe/invalid frame.
    assert resolver.await_count == 2
    assert authorizer.await_count == 1
    resolver.return_value = None
    assert not await manager.authorize_frame(client_id, "access-policy")
    assert resolver.await_count == 3
    assert client_id not in manager.active_connections


async def test_broadcast_to_topic_can_exclude_wildcard_subscribers(socket_user):
    manager = ConnectionManager()
    direct_ws = AsyncMock()
    wildcard_ws = AsyncMock()
    direct_id = await manager.connect(direct_ws, socket_user)
    wildcard_id = await manager.connect(wildcard_ws, socket_user)
    await manager.subscribe(direct_id, "application-metrics")
    await manager.subscribe(wildcard_id, "*")

    await manager.broadcast_to_topic(
        "application-metrics",
        {"type": "resource_update"},
        include_wildcard=False,
    )
    direct_ws.send_text.assert_awaited_once()
    wildcard_ws.send_text.assert_not_awaited()


async def test_websocket_manager_enforces_connection_and_topic_caps(
    socket_user, monkeypatch
):
    monkeypatch.setattr(ConnectionManager, "MAX_ACTIVE_CONNECTIONS", 2)
    monkeypatch.setattr(ConnectionManager, "MAX_TOPICS_PER_CLIENT", 2)
    manager = ConnectionManager()
    ws1, ws2, ws3 = AsyncMock(), AsyncMock(), AsyncMock()
    c1 = await manager.connect(ws1, socket_user)
    await manager.connect(ws2, socket_user)
    with pytest.raises(RuntimeError, match="Maximum concurrent WebSocket connections"):
        await manager.connect(ws3, socket_user)

    # Duplicate subscribe is idempotent and does not consume extra cap slots.
    await manager.subscribe(c1, "topic-a")
    await manager.subscribe(c1, "topic-a")
    await manager.subscribe(c1, "topic-b")
    with pytest.raises(ValueError, match="Maximum topic subscriptions"):
        await manager.subscribe(c1, "topic-c")


async def test_send_failure_attempts_close_1011(socket_user):
    import asyncio

    manager = ConnectionManager()
    ws = AsyncMock()
    ws.send_text.side_effect = asyncio.TimeoutError("send timed out")
    client_id = await manager.connect(ws, socket_user)
    await manager.send_to_client({"type": "ping"}, client_id)
    assert client_id not in manager.active_connections
    ws.close.assert_awaited_once_with(code=1011, reason="send_timeout")


async def test_outbound_delivery_authorizes_once_under_lock_and_encodes_filtered_data(
    test_user,
):
    from bedrock_server_manager.web.security.authorization import Authorization

    authorization = Authorization(
        user_id=test_user.id,
        username=test_user.username,
        owner_id="owner",
        permissions=frozenset(),
        servers={},
        grants=None,
    )
    resolver = AsyncMock(return_value=authorization)
    filtering = AsyncMock(return_value={"redacted": True})
    manager = ConnectionManager(
        authorization_resolver=resolver, message_filter=filtering
    )
    socket = MagicMock(send_text=AsyncMock())
    identifier = await manager.connect(socket, test_user, authorization=authorization)
    client = manager.active_connections[identifier]
    await client.send_lock.acquire()
    pending = asyncio.create_task(
        manager.send_to_client({"secret": "not delivered"}, identifier)
    )
    await asyncio.sleep(0)
    resolver.assert_not_awaited()
    client.send_lock.release()
    result = await pending
    assert result.sent == 1
    resolver.assert_awaited_once()
    assert json.loads(socket.send_text.call_args.args[0]) == {"redacted": True}
    # A subsequent committed revocation is still checked for every delivery.
    resolver.return_value = None
    result = await manager.send_to_client({"secret": "not delivered"}, identifier)
    assert result.sent == 0 and identifier not in manager.active_connections
