# bedrock_server_manager/web/routers/websocket_router.py
import asyncio
import inspect
import logging
from typing import Any, Callable

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, WebSocketException
from pydantic import ValidationError

from ...context import AppContext
from ...failures import error_response
from ...foundation.concurrency import run_in_thread
from ...logging import log_operation_error
from ..schemas.websocket import (
    AuthenticationFrame,
    ClientFrame,
    SocketReply,
    json_payload,
)
from ..security.auth import resolve_session_token
from ..security.origin import browser_origin

router = APIRouter(prefix="/ws", tags=["WebSocket"])
logger = logging.getLogger(__name__)
AUTH_TIMEOUT_SECONDS = 5.0


async def _call_data_provider(
    handler: Callable[..., Any],
    topic: str,
    request_payload: Any,
    client_id: str,
    user: Any,
) -> Any:
    """Invokes a registered data provider callback with parameter matching."""
    sig = inspect.signature(handler)
    kwargs: dict[str, Any] = {}
    param_names = set(sig.parameters.keys())

    if "topic" in param_names:
        kwargs["topic"] = topic
    if "data" in param_names:
        kwargs["data"] = request_payload
    elif "payload" in param_names:
        kwargs["payload"] = request_payload
    if "client_id" in param_names:
        kwargs["client_id"] = client_id
    if "user" in param_names:
        kwargs["user"] = user

    args = []
    if not kwargs and len(sig.parameters) > 0:
        args = [topic, request_payload, client_id, user][: len(sig.parameters)]
    if inspect.iscoroutinefunction(handler):
        result = await handler(*args, **kwargs)
    else:
        result = await run_in_thread(handler, *args, **kwargs)
        if inspect.isawaitable(result):
            result = await result
    return json_payload(result).value


@router.websocket("")
async def websocket_endpoint(  # noqa: C901
    websocket: WebSocket,
):
    """Authenticate a WebSocket and dispatch validated subscription/provider frames.

    Reject missing authentication, unsupported actions and unauthorized topics.
    """
    await websocket.accept()
    peer = websocket.client.host if websocket.client else "unknown"
    app_context: AppContext = websocket.app.state.app_context

    # Wait for the first message to authenticate
    try:
        data = await asyncio.wait_for(
            websocket.receive_json(), timeout=AUTH_TIMEOUT_SECONDS
        )
        auth_frame = AuthenticationFrame.model_validate(data)
        action = auth_frame.action

        if action != "authenticate":
            logger.warning(
                "WebSocket auth failed from %s: Missing authentication message", peer
            )
            await websocket.close(code=1008, reason="Missing authentication message")
            return

        token = auth_frame.token
        bearer_headers = websocket.headers.getlist("authorization")
        if bearer_headers:
            # Explicit credentials must never fall back to an ambient browser cookie.
            parts = bearer_headers[0].split()
            if (
                len(bearer_headers) != 1
                or len(parts) != 2
                or parts[0].lower() != "bearer"
                or auth_frame.token is not None
            ):
                raise WebSocketException(
                    code=1008, reason="Invalid or ambiguous bearer authentication"
                )
            token = parts[1]
        elif not token:
            origin = websocket.headers.get("origin")
            if origin != browser_origin(websocket):
                raise WebSocketException(
                    code=1008,
                    reason="Cookie socket requires same-origin authentication",
                )
            token = websocket.cookies.get("access_token_cookie")

        if not token:
            logger.warning(
                "WebSocket auth failed from %s: Missing token in payload and cookies",
                peer,
            )
            await websocket.close(code=1008, reason="Missing token")
            return

        if token.startswith("bsm_it_"):
            if not auth_frame.token and not bearer_headers:
                raise WebSocketException(
                    code=1008,
                    reason="Integration credentials require explicit authentication",
                )
            identity = await app_context.access_service.authenticate(token)
            if identity is None:
                raise WebSocketException(
                    code=1008, reason="Invalid integration credential"
                )
            user, authorization = identity
        else:
            identity = await resolve_session_token(app_context, token)
            if identity is None:
                raise WebSocketException(code=1008, reason="Invalid session credential")
            user, authorization = identity.user, identity.authorization
        if authorization is not None and authorization.mfa_enrollment_required:
            raise WebSocketException(
                code=1008, reason="Administrator MFA enrollment required"
            )
        if authorization is None:
            raise WebSocketException(
                code=1008, reason="Account authorization unavailable"
            )

    except WebSocketDisconnect:
        logger.debug("WebSocket auth failed: Client disconnected during authentication")
        return
    except asyncio.TimeoutError:
        logger.warning("WebSocket auth failed from %s: Authentication timeout", peer)
        await websocket.close(code=1008, reason="Authentication timeout")
        return
    except WebSocketException as e:
        logger.warning("WebSocket auth failed from %s: %s", peer, e.reason)
        await websocket.close(code=e.code, reason=e.reason)
        return
    except ValidationError:
        logger.warning(
            "WebSocket auth failed from %s: Invalid authentication message.", peer
        )
        await websocket.close(code=1008, reason="Invalid authentication message")
        return
    except Exception as e:
        log_operation_error(logger, "WebSocket unexpected auth error: %s", e, error=e)
        await websocket.close(code=1011, reason="Authentication unavailable")
        return

    connection_manager = app_context.connection_manager
    client_id = await connection_manager.connect(
        websocket, user, authorization=authorization
    )

    # Send authentication success response
    await connection_manager.send_to_client(
        {
            "status": "success",
            "message": "Authenticated successfully",
        },
        client_id,
    )

    try:
        while True:
            data = await websocket.receive_json()
            try:
                frame = ClientFrame.model_validate(data)
            except ValidationError as error:
                if not await connection_manager.authorize_frame(client_id, None):
                    break
                reply = SocketReply(
                    status="error",
                    message="Action and topic are required and must be valid.",
                    error=error_response(error),
                )
                await connection_manager.send_to_client(
                    reply.model_dump(mode="json", exclude_unset=True), client_id
                )
                continue
            topic = frame.topic
            if not await connection_manager.authorize_frame(
                client_id, None if frame.action == "unsubscribe" else topic
            ):
                if client_id not in connection_manager.active_connections:
                    break
                reply = SocketReply(
                    status="error",
                    type="response",
                    topic=topic,
                    request_id=frame.request_id,
                    message="Topic access denied",
                )
                await connection_manager.send_to_client(
                    reply.model_dump(mode="json", exclude_unset=True), client_id
                )
                continue
            client = connection_manager.active_connections.get(client_id)
            if client is None:
                break
            user = client.user
            if frame.action in {"subscribe", "unsubscribe"}:
                if frame.action == "subscribe":
                    await connection_manager.subscribe(client_id, topic)
                    message = f"Subscribed to topic '{topic}'"
                else:
                    await connection_manager.unsubscribe(client_id, topic)
                    message = f"Unsubscribed from topic '{topic}'"
                reply = SocketReply(status="success", message=message)
            else:
                handler = connection_manager.get_data_provider(topic)
                if handler is None:
                    reply = SocketReply(
                        status="error",
                        type="response",
                        topic=topic,
                        request_id=frame.request_id,
                        message=f"No data provider registered for topic '{topic}'",
                    )
                else:
                    try:
                        result = await _call_data_provider(
                            handler, topic, frame.data, client_id, user
                        )
                        reply = SocketReply(
                            status="success",
                            type="response",
                            topic=topic,
                            request_id=frame.request_id,
                            data=result,
                        )
                    except Exception as error:
                        log_operation_error(
                            logger,
                            "Error executing WebSocket data provider for topic %s",
                            topic,
                            error=error,
                        )
                        safe = error_response(error)
                        reply = SocketReply(
                            status="error",
                            type="response",
                            topic=topic,
                            request_id=frame.request_id,
                            message=safe.message,
                            error=safe,
                        )
            await connection_manager.send_to_client(
                reply.model_dump(mode="json", exclude_unset=True), client_id
            )
            # Replay the owner's current snapshot after acknowledging subscription.
            # Fast tasks may finish before the client receives their task ID.
            if frame.action == "subscribe":
                if topic.startswith("task:"):
                    task = await app_context.task_manager.get_task(
                        topic.removeprefix("task:"), username=user.username
                    )
                    if task is not None:
                        await connection_manager.send_to_client(
                            {
                                "type": "task_update",
                                "topic": topic,
                                "data": task.model_dump(mode="json"),
                            },
                            client_id,
                        )
                elif topic in {"health", "application-health"}:
                    try:
                        from ...api import system as system_api
                        from ...models.system import GetApplicationHealthRequest

                        health = await system_api.get_application_health(
                            GetApplicationHealthRequest(), app_context=app_context
                        )
                        await connection_manager.send_to_client(
                            {
                                "type": "health_update",
                                "topic": topic,
                                "data": health.model_dump(mode="json"),
                            },
                            client_id,
                        )
                    except Exception as error:
                        log_operation_error(
                            logger,
                            "Failed to replay health state for client %s",
                            client_id,
                            error=error,
                        )
                elif topic in {"diagnostics", "diagnostics:summary"}:
                    try:
                        snapshot = await app_context.diagnostics.snapshot()
                        if topic == "diagnostics":
                            await connection_manager.send_to_client(
                                {
                                    "type": "diagnostic_update",
                                    "topic": topic,
                                    "data": snapshot.model_dump(mode="json"),
                                },
                                client_id,
                            )
                        else:
                            await connection_manager.send_to_client(
                                {
                                    "type": "diagnostic_summary",
                                    "topic": topic,
                                    "data": snapshot.summary.model_dump(mode="json"),
                                },
                                client_id,
                            )
                    except Exception as error:
                        log_operation_error(
                            logger,
                            "Failed to replay %s for client %s",
                            topic,
                            client_id,
                            error=error,
                        )

    except (WebSocketDisconnect, ConnectionResetError):
        pass
    except RuntimeError as e:
        if "WebSocket is not connected" not in str(e):
            log_operation_error(
                logger, "Error in WebSocket for client %s: %s", client_id, e, error=e
            )
    except Exception as e:
        log_operation_error(
            logger, "Error in WebSocket for client %s: %s", client_id, e, error=e
        )
    finally:
        await connection_manager.disconnect(client_id)
