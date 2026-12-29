# bedrock_server_manager/web/websocket_manager.py
import asyncio
import json
import logging
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import WebSocket, WebSocketDisconnect

from ...diagnostics.models import TransportDiagnostics
from ...events.models import DeliveryResult
from ...foundation.logging import log_operation_error
from ...state.models import UserInfoState
from ..schemas import UserResponse
from ..schemas.websocket import json_payload
from ..security.authorization import Authorization

logger = logging.getLogger(__name__)


@dataclass
class Client:
    """Represent a connected WebSocket client."""

    id: str
    user: UserResponse
    websocket: WebSocket
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending_sends: int = 0
    authorization: Authorization | None = None
    policy_revision: str = ""


@dataclass
class DataProvider:
    """Represent a registered topic data provider."""

    handler: Callable[..., Any]
    plugin_name: Optional[str] = None


class ConnectionManager:
    """Manage WebSocket connections, topic-based subscriptions, and data providers."""

    def __init__(
        self,
        user_provider: Callable[[str], UserInfoState | None] | None = None,
        *,
        outbound_queue_limit: int = 64,
        authorization_resolver: (
            Callable[..., Awaitable[Authorization | None]] | None
        ) = None,
        topic_authorizer: Callable[..., Awaitable[bool]] | None = None,
        message_filter: Callable[..., Awaitable[Any]] | None = None,
        policy_revision_provider: Callable[[], str] | None = None,
        record_failure: Callable[[str, BaseException | None], None] | None = None,
    ) -> None:
        if not 1 <= outbound_queue_limit <= 10000:
            raise ValueError("WebSocket queue limit must be between 1 and 10000")
        self.user_provider = user_provider
        self.authorization_resolver = authorization_resolver
        self.topic_authorizer = topic_authorizer
        self.message_filter = message_filter
        self.policy_revision_provider = policy_revision_provider or (lambda: "")
        self.outbound_queue_limit = outbound_queue_limit
        self.record_failure = record_failure
        self.pending_sends = 0
        self.active_sends = 0
        self.dropped_messages = 0
        self.high_water_mark = 0
        self.send_timeouts = 0
        self.last_send_at: float | None = None
        self.last_send_duration_ms: float | None = None
        self.disconnects_by_reason: Counter[str] = Counter()
        self._accepting = True
        self.io_timeout = 5.0
        # Maps a unique client ID to its Client object
        self.active_connections: Dict[str, Client] = {}
        self.successful_sends = 0
        self.failed_sends = 0
        # Maps a topic to a list of client IDs subscribed to it
        self.subscriptions: Dict[str, List[str]] = {}
        # Maps a topic to a registered DataProvider
        self.data_providers: Dict[str, DataProvider] = {}

    MAX_ACTIVE_CONNECTIONS = 1024
    MAX_TOPICS_PER_CLIENT = 128

    async def connect(
        self,
        websocket: WebSocket,
        user: UserResponse,
        *,
        authorization: Authorization | None = None,
    ) -> str:
        """Accepts a new WebSocket connection, tracks it, and returns the client ID."""
        if not self._accepting:
            raise RuntimeError("WebSocket manager is shutting down.")
        if len(self.active_connections) >= self.MAX_ACTIVE_CONNECTIONS:
            raise RuntimeError("Maximum concurrent WebSocket connections reached.")
        # Connection is accepted in the router
        client_id = f"{user.username}:{uuid.uuid4()}"
        client = Client(
            id=client_id,
            user=user,
            websocket=websocket,
            authorization=authorization,
            policy_revision=self.policy_revision_provider(),
        )
        self.active_connections[client_id] = client
        logger.info(
            "WebSocket client connected for user '%s' (id=%s).",
            user.username,
            client_id,
        )
        return client_id

    async def disconnect(self, client_id: str, *, reason: str = "peer_closed"):
        """Remove a client's connection and all their subscriptions."""
        if client_id in self.active_connections:
            client = self.active_connections[client_id]
            username = client.user.username
            self.disconnects_by_reason[reason] += 1
            del self.active_connections[client_id]

            # Remove the client from all subscription lists
            empty_topics = []
            for topic, client_ids in self.subscriptions.items():
                if client_id in client_ids:
                    client_ids.remove(client_id)
                if not client_ids:
                    empty_topics.append(topic)

            for topic in empty_topics:
                del self.subscriptions[topic]

            if reason == "authorization_changed":
                logger.warning(
                    "WebSocket client disconnected for user '%s' (id=%s, reason=%s).",
                    username,
                    client_id,
                    reason,
                )
            else:
                logger.info(
                    "WebSocket client disconnected for user '%s' (id=%s, reason=%s).",
                    username,
                    client_id,
                    reason,
                )

    async def _authorization_changed(
        self, client, *, holding_lock: bool = False
    ) -> None:
        async def _notify_and_close() -> None:
            if client.authorization is not None:
                try:
                    await asyncio.wait_for(
                        client.websocket.send_text(
                            json.dumps({"type": "access_changed"})
                        ),
                        timeout=self.io_timeout,
                    )
                except Exception:
                    logger.debug(
                        "Authorization notification was not delivered", exc_info=True
                    )
            await asyncio.wait_for(
                client.websocket.close(
                    code=1008, reason="Account or credential authorization changed"
                ),
                timeout=self.io_timeout,
            )

        try:
            if holding_lock:
                await _notify_and_close()
            else:
                async with asyncio.timeout(self.io_timeout * 2):
                    async with client.send_lock:
                        await _notify_and_close()
        except Exception as error:
            log_operation_error(
                logger,
                "Could not close revoked connection %s: %s",
                client.id,
                error,
                error=error,
            )
        finally:
            await self.disconnect(client.id, reason="authorization_changed")

    async def revoke_user(
        self, username: str, *, locked_client_id: str | None = None
    ) -> None:
        for client in list(self.active_connections.values()):
            if client.user.username == username:
                await self._authorization_changed(
                    client, holding_lock=(client.id == locked_client_id)
                )

    async def refresh_authorization(
        self, client_id: str, *, holding_lock: bool = False
    ) -> bool:
        client = self.active_connections.get(client_id)
        if client is None:
            return False
        if client.authorization is not None and self.authorization_resolver is not None:
            options = (
                {"session_id": client.authorization.session_id}
                if client.authorization.session_id
                else {}
            )
            refreshed = await self.authorization_resolver(
                client.user, client.authorization.token_id, **options
            )
            if refreshed is None or refreshed.owner_id != client.authorization.owner_id:
                await self._authorization_changed(client, holding_lock=holding_lock)
                return False
            client.authorization = refreshed
        if self.user_provider is None:
            return True
        user = self.user_provider(client.user.username)
        # Database-backed resolvers already reject missing/disabled identities.
        # A cache miss must not revoke a valid freshly resolved connection.
        if (
            user is None
            and client.authorization is not None
            and self.authorization_resolver is not None
        ):
            return True
        if (
            user is None
            or not user.is_active
            or user.id != client.user.id
            or user.role != client.user.role
        ):
            await self.revoke_user(
                client.user.username,
                locked_client_id=client_id if holding_lock else None,
            )
            return False
        client.user = UserResponse.model_validate(user, from_attributes=True)
        return True

    async def authorize_frame(self, client_id: str, topic: str | None) -> bool:
        """Refresh once per received frame, including unsubscribe/invalid frames.

        Outbound delivery independently refreshes under the send lock.
        """
        if not await self.refresh_authorization(client_id):
            return False
        client = self.active_connections.get(client_id)
        return client is not None and (
            topic is None
            or client.authorization is None
            or self.topic_authorizer is None
            or await self.topic_authorizer(client.authorization, topic)
        )

    async def subscribe(self, client_id: str, topic: str):
        """Subscribes a client to a given topic."""
        if client_id not in self.active_connections:
            return
        if topic in self.subscriptions and client_id in self.subscriptions[topic]:
            return
        current_count = sum(
            1 for members in self.subscriptions.values() if client_id in members
        )
        if current_count >= self.MAX_TOPICS_PER_CLIENT:
            raise ValueError(
                f"Maximum topic subscriptions ({self.MAX_TOPICS_PER_CLIENT}) exceeded."
            )
        if topic not in self.subscriptions:
            self.subscriptions[topic] = []
        self.subscriptions[topic].append(client_id)

    async def unsubscribe(self, client_id: str, topic: str):
        """Unsubscribes a client from a given topic."""
        if topic in self.subscriptions and client_id in self.subscriptions[topic]:
            self.subscriptions[topic].remove(client_id)
            if not self.subscriptions[topic]:
                del self.subscriptions[topic]

    def has_subscribers(self, topic: str) -> bool:
        """Return whether any connected client is subscribed to topic or wildcard."""
        return bool(self.subscriptions.get(topic) or self.subscriptions.get("*"))

    def has_direct_subscribers(self, topic: str) -> bool:
        """Return whether any connected client is explicitly subscribed to topic."""
        return bool(self.subscriptions.get(topic))

    async def shutdown(self):
        """Gracefully disconnects all active WebSocket connections."""
        self._accepting = False
        logger.debug(
            "Shutting down %s active WebSocket connections.",
            len(self.active_connections),
        )

        async def close(client: Client) -> None:
            try:
                await asyncio.wait_for(
                    client.websocket.close(code=1001, reason="Server shutting down"),
                    timeout=self.io_timeout,
                )
            except Exception as error:
                log_operation_error(
                    logger,
                    "Error closing WebSocket for client %s: %s",
                    client.id,
                    error,
                    error=error,
                )

        await asyncio.gather(
            *(close(client) for client in list(self.active_connections.values()))
        )
        for client_id in list(self.active_connections):
            await self.disconnect(client_id, reason="shutdown")
        self.subscriptions.clear()
        self.data_providers.clear()

    def register_data_provider(
        self, topic: str, handler: Callable[..., Any], plugin_name: Optional[str] = None
    ):
        """Register a provider without replacing another owner's topic."""
        existing = self.data_providers.get(topic)
        if (
            plugin_name is not None
            and existing is not None
            and existing.plugin_name != plugin_name
        ):
            raise PermissionError(
                "Plugins may only replace their own WebSocket providers"
            )
        self.data_providers[topic] = DataProvider(
            handler=handler, plugin_name=plugin_name
        )
        logger.debug(
            "Registered data provider for topic '%s' (plugin: %s)",
            topic,
            plugin_name or "core",
        )

    def unregister_plugin_providers(self, plugin_name: str):
        """Unregisters all data providers associated with a specific plugin."""
        topics_to_remove = [
            topic
            for topic, provider in self.data_providers.items()
            if provider.plugin_name == plugin_name
        ]
        for topic in topics_to_remove:
            del self.data_providers[topic]
        if topics_to_remove:
            logger.debug(
                "Unregistered %s data providers for plugin '%s'",
                len(topics_to_remove),
                plugin_name,
            )

    def get_data_provider(self, topic: str) -> Optional[Callable[..., Any]]:
        """Return the handler function for a topic data provider, if registered."""
        provider = self.data_providers.get(topic)
        return provider.handler if provider else None

    async def publish_ws_event(self, event_name: str, data: Any) -> DeliveryResult:
        """Publishes a custom WebSocket event to subscribers of 'ws_event:{event_name}'."""
        topic = f"ws_event:{event_name}"
        message = {
            "type": "ws_event",
            "event": event_name,
            "topic": topic,
            "data": data,
        }
        return await self.broadcast_to_topic(topic, message)

    def diagnostic_snapshot(self) -> TransportDiagnostics:
        """Expose aggregate pressure and fixed disconnect reasons without client identities."""
        return TransportDiagnostics(
            connected_clients=len(self.active_connections),
            subscriptions=sum(len(clients) for clients in self.subscriptions.values()),
            topics=len(self.subscriptions),
            successful_sends=self.successful_sends,
            failed_sends=self.failed_sends,
            pending_sends=self.pending_sends,
            active_sends=self.active_sends,
            queue_limit_per_client=self.outbound_queue_limit,
            dropped_messages=self.dropped_messages,
            high_water_mark=self.high_water_mark,
            send_timeouts=self.send_timeouts,
            last_send_at=self.last_send_at,
            last_send_duration_ms=self.last_send_duration_ms,
            max_pending_per_client=max(
                (client.pending_sends for client in self.active_connections.values()),
                default=0,
            ),
            disconnects_by_reason=dict(self.disconnects_by_reason),
            accepting=self._accepting,
        )

    async def send_to_client(self, data: Any, client_id: str) -> DeliveryResult:
        """Bound concurrent sends per client and acknowledge only completed delivery."""
        encoded = json.dumps(json_payload(data).value, allow_nan=False)
        if not self._accepting:
            return DeliveryResult(targeted=1, unavailable=1)
        client = self.active_connections.get(client_id)
        if client is None:
            return DeliveryResult(targeted=1, unavailable=1)
        if client.pending_sends >= self.outbound_queue_limit:
            self.dropped_messages += 1
            if self.record_failure is not None:
                self.record_failure("capacity", None)
            return DeliveryResult(targeted=1, failed=1)
        started = time.monotonic()
        client.pending_sends += 1
        self.pending_sends += 1
        self.high_water_mark = max(self.high_water_mark, client.pending_sends)
        try:
            async with asyncio.timeout(self.io_timeout):
                async with client.send_lock:
                    if not self._accepting or not await self.refresh_authorization(
                        client_id, holding_lock=True
                    ):
                        return DeliveryResult(targeted=1, unavailable=1)
                    if self.active_connections.get(client_id) is not client:
                        return DeliveryResult(targeted=1, unavailable=1)
                    self.active_sends += 1
                    try:
                        if (
                            client.authorization is not None
                            and self.message_filter is not None
                        ):
                            permitted = await self.message_filter(
                                client.authorization, data
                            )
                            if permitted is None:
                                return DeliveryResult(targeted=1, unavailable=1)
                            encoded = json.dumps(
                                json_payload(permitted).value, allow_nan=False
                            )
                        revision = self.policy_revision_provider()
                        if client.policy_revision != revision:
                            await client.websocket.send_text(
                                json.dumps(
                                    {
                                        "type": "policy_changed",
                                        "policy_revision": revision,
                                    }
                                )
                            )
                            client.policy_revision = revision
                        await client.websocket.send_text(encoded)
                    finally:
                        self.active_sends -= 1
            self.successful_sends += 1
            self.last_send_at = time.time()
            return DeliveryResult(targeted=1, sent=1)
        except (WebSocketDisconnect, RuntimeError):
            self.failed_sends += 1
            await self.disconnect(client_id, reason="peer_closed")
            return DeliveryResult(targeted=1, unavailable=1)
        except Exception as error:
            self.failed_sends += 1
            reason = (
                "send_timeout" if isinstance(error, TimeoutError) else "send_failed"
            )
            if isinstance(error, TimeoutError):
                self.send_timeouts += 1
            if self.record_failure is not None:
                self.record_failure(reason, error)
            log_operation_error(logger, "WebSocket delivery failed", error=error)
            await self.disconnect(client_id, reason=reason)
            try:
                await asyncio.wait_for(
                    client.websocket.close(code=1011, reason=reason),
                    timeout=min(self.io_timeout, 1.0),
                )
            except Exception:
                pass
            return DeliveryResult(targeted=1, failed=1)
        finally:
            client.pending_sends -= 1
            self.pending_sends -= 1
            self.last_send_duration_ms = max(0, (time.monotonic() - started) * 1000)

    async def broadcast_to_topic(
        self, topic: str, data: Any, *, include_wildcard: bool = True
    ) -> DeliveryResult:
        """Broadcasts a JSON message to all clients subscribed to a topic."""
        clients_to_notify = set()

        if topic in self.subscriptions:
            clients_to_notify.update(self.subscriptions[topic])

        if include_wildcard and "*" in self.subscriptions:
            clients_to_notify.update(self.subscriptions["*"])

        # Create a copy of the list to avoid issues if a client disconnects mid-broadcast
        client_ids = list(clients_to_notify)

        coroutines = [self.send_to_client(data, client_id) for client_id in client_ids]
        return (
            DeliveryResult.combine(list(await asyncio.gather(*coroutines)))
            if coroutines
            else DeliveryResult()
        )

    async def send_to_user(self, username: str, data: Any) -> DeliveryResult:
        """Sends a JSON message to all active connections for a specific user."""
        # Find all client_ids for this username
        client_ids_for_user = [
            client.id
            for client in self.active_connections.values()
            if client.user.username == username
        ]

        coroutines = [
            self.send_to_client(data, client_id) for client_id in client_ids_for_user
        ]
        return (
            DeliveryResult.combine(list(await asyncio.gather(*coroutines)))
            if coroutines
            else DeliveryResult()
        )
