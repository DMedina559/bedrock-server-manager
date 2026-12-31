"""Unit tests for web static caching, AuthBodyLimit middleware, and WebRuntime state machine."""

from unittest.mock import AsyncMock

import pytest

from bedrock_server_manager.error import (
    DependencyUnavailableError,
    OperationConflictError,
)
from bedrock_server_manager.services.lifecycle import LifecyclePhase
from bedrock_server_manager.web.hosting.runtime import WebRuntime
from bedrock_server_manager.web.middleware.auth_body import (
    AUTH_BODY_LIMIT,
    AuthBodyLimit,
)
from bedrock_server_manager.web.static import CachedStaticFiles


async def test_cached_static_files_headers(tmp_path):
    """Fingerprinted top-level JS/CSS bundles get immutable caching; others get no-cache."""
    (tmp_path / "app-Ab12Cd34.js").write_text("console.log(1);", encoding="utf-8")
    (tmp_path / "style-12345678.css").write_text("body{}", encoding="utf-8")
    (tmp_path / "plain.js").write_text("console.log(2);", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "app-Ab12Cd34.js").write_text("console.log(3);", encoding="utf-8")

    bundles = CachedStaticFiles(directory=str(tmp_path), cache_bundles=True)
    mutable = CachedStaticFiles(directory=str(tmp_path), cache_bundles=False)
    scope = {"type": "http", "method": "GET", "headers": []}

    for path in ("app-Ab12Cd34.js", "style-12345678.css"):
        res = await bundles.get_response(path, scope)
        assert res.status_code == 200
        assert res.headers["cache-control"] == "public, max-age=31536000, immutable"

    for static_files, path in (
        (bundles, "plain.js"),
        (bundles, "nested/app-Ab12Cd34.js"),
        (mutable, "app-Ab12Cd34.js"),
    ):
        res = await static_files.get_response(path, scope)
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-cache"


async def test_auth_body_limit_middleware_edges():
    """Verify invalid Content-Length fallback, 413 Cache-Control: no-store, and /api/account/security/*."""
    received_bodies: list[bytes] = []

    async def inner(scope, receive, send):
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body", False):
                break
        received_bodies.append(body)
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = AuthBodyLimit(inner)

    async def run_request(
        path: str, headers: list[tuple[bytes, bytes]], chunks: list[bytes]
    ):
        sent: list[dict] = []
        queue = [
            {
                "type": "http.request",
                "body": chunk,
                "more_body": i < len(chunks) - 1,
            }
            for i, chunk in enumerate(chunks)
        ]

        async def receive():
            return (
                queue.pop(0)
                if queue
                else {"type": "http.request", "body": b"", "more_body": False}
            )

        async def send(msg):
            sent.append(msg)

        scope = {
            "type": "http",
            "method": "POST",
            "path": path,
            "headers": headers,
        }
        await middleware(scope, receive, send)
        return sent

    # Invalid Content-Length header falls back to streaming byte count and replays small body
    sent = await run_request(
        "/api/v1/account/security/verify",
        [(b"content-length", b"not-a-number")],
        [b"hello", b" world"],
    )
    assert sent[0]["status"] == 200
    assert received_bodies[-1] == b"hello world"

    # Oversized streamed body on /api/account/security/* returns 413 with Cache-Control: no-store
    oversized = await run_request(
        "/api/v1/account/security/verify",
        [(b"content-length", b"not-a-number")],
        [b"a" * (AUTH_BODY_LIMIT // 2), b"b" * (AUTH_BODY_LIMIT // 2 + 1)],
    )
    assert oversized[0]["status"] == 413
    resp_headers = dict(oversized[0]["headers"])
    assert resp_headers[b"cache-control"] == b"no-store"

    # Declared Content-Length over limit rejects immediately with 413
    declared_big = await run_request(
        "/api/v1/auth/token",
        [(b"content-length", str(AUTH_BODY_LIMIT + 1).encode())],
        [b"x"],
    )
    assert declared_big[0]["status"] == 413


def test_web_runtime_state_machine_edges():
    """Verify attach conflicts, pre-attach service shutdown, and finish(failed=True)."""
    rt = WebRuntime(instance_id="rt-1")
    assert rt.snapshot().phase == LifecyclePhase.STARTING

    # Non-service shutdown before attach fails with DependencyUnavailableError
    with pytest.raises(DependencyUnavailableError):
        rt.accept_shutdown("administrator")

    # Service shutdown is accepted even before attach, and triggers exit upon attach
    receipt = rt.accept_shutdown("service")
    assert receipt.phase == LifecyclePhase.STOPPING
    assert receipt.shutdown_reason == "service"

    exits: list[str] = []
    rt.attach(lambda: exits.append("exit"))
    assert exits == ["exit"]

    # Attaching a second time raises OperationConflictError
    with pytest.raises(OperationConflictError):
        rt.attach(lambda: exits.append("second"))

    # finish(failed=True) transitions to FAILED and blocks subsequent shutdown/attach
    rt.finish(failed=True)
    assert rt.snapshot().phase == LifecyclePhase.FAILED
    with pytest.raises(OperationConflictError):
        rt.accept_shutdown("service")
    with pytest.raises(OperationConflictError):
        rt.attach(lambda: None)

    # Normal ready + local/readiness token authentication
    rt2 = WebRuntime(instance_id="rt-2")
    ready_called: list[bool] = []
    rt2.on_ready = lambda: ready_called.append(True)
    rt2.ready()
    assert ready_called == [True]
    assert rt2.snapshot().phase == LifecyclePhase.READY
    assert rt2.authenticate_local(rt2._token)
    assert not rt2.authenticate_local("wrong")
    assert rt2.authenticate_readiness(rt2._readiness_token)
    assert not rt2.authenticate_readiness("wrong")
    rt2.finish(failed=False)
    assert rt2.snapshot().phase == LifecyclePhase.STOPPED


@pytest.mark.parametrize(
    "path, bypass",
    [
        ("/themes/test.css", True),
        ("/themes", True),
        ("/themes-private", False),
        ("/assets-private", False),
    ],
)
async def test_theme_bypass_uses_path_boundaries(
    unauth_client, test_admin_user, monkeypatch, path, bypass
):
    from bedrock_server_manager.web.middleware import auth

    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr(auth, "get_current_user_optional", lookup)
    await unauth_client.get(path)
    assert lookup.await_count == (0 if bypass else 1)
