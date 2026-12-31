"""Real ASGI authorization, local control and runtime transitions."""

import os

import pytest

from bedrock_server_manager.error import OperationConflictError
from bedrock_server_manager.services.lifecycle import LifecyclePhase
from bedrock_server_manager.web.hosting.control import ControlFiles
from bedrock_server_manager.web.hosting.process import WebProcessPaths, read_control
from bedrock_server_manager.web.hosting.runtime import WebRunOptions, WebRuntime
from bedrock_server_manager.web.main import create_server
from tests.bsm.web.helpers import attach_runtime


async def test_shutdown_requires_admin_and_is_idempotent(
    app_context, test_app, unauth_client, auth_client, admin_auth_client
):
    runtime, server = attach_runtime(app_context, test_app)
    assert (
        await unauth_client.post("/api/v1/runtime/shutdown", json={})
    ).status_code == 401
    assert (
        await auth_client.post("/api/v1/runtime/shutdown", json={})
    ).status_code == 403
    assert not server.should_exit
    response = await admin_auth_client.post("/api/v1/runtime/shutdown", json={})
    assert response.status_code == 202
    assert response.json()["shutdown_reason"] == "administrator"
    assert response.json()["phase"] == "stopping"
    assert server.should_exit
    second = await admin_auth_client.post("/api/v1/runtime/shutdown", json={})
    assert second.json() == response.json()
    assert (await admin_auth_client.get("/api/v1/runtime")).json()["shutdown_requested"]
    assert runtime.snapshot().phase == LifecyclePhase.STOPPING
    assert (
        await admin_auth_client.post("/api/v1/server/install", json={})
    ).status_code == 503


async def test_unmanaged_asgi_host_reports_control_unavailable(admin_auth_client):
    assert (
        await admin_auth_client.post("/api/v1/runtime/shutdown", json={})
    ).status_code == 503


async def test_local_capability_is_shutdown_only_and_invalid_tokens_fail(
    app_context, test_app, unauth_client, admin_auth_client
):
    runtime, server = attach_runtime(app_context, test_app)
    assert (
        await unauth_client.post(
            "/api/v1/runtime/shutdown",
            json={},
            headers={"X-BSM-Shutdown-Token": "invalid"},
        )
    ).status_code == 401
    headers = {"X-BSM-Shutdown-Token": runtime._token}
    assert (
        await unauth_client.get("/api/v1/runtime", headers=headers)
    ).status_code == 401
    assert (
        await unauth_client.post(
            "/api/v1/runtime/shutdown", json={"force": True}, headers=headers
        )
    ).status_code == 422
    response = await unauth_client.post(
        "/api/v1/runtime/shutdown", json={}, headers=headers
    )
    assert response.status_code == 202
    assert response.json()["shutdown_reason"] == "local_cli"
    assert server.should_exit
    assert runtime._token not in response.text


def test_control_lock_and_owner_cleanup(tmp_path):
    runtime = WebRuntime()
    files = ControlFiles(tmp_path, runtime)
    files.acquire()
    files.publish("0.0.0.0", 11325)
    paths = WebProcessPaths(
        config_dir=str(tmp_path), data_dir=str(tmp_path), db_url="sqlite:///test"
    )
    record = read_control(paths)
    assert record.instance_id == runtime.instance_id
    assert record.host == "127.0.0.1"
    assert record.token.get_secret_value() == runtime._token
    if os.name != "nt":
        assert paths.control_file.stat().st_mode & 0o777 == 0o600
    other = ControlFiles(tmp_path, WebRuntime())
    with pytest.raises(OperationConflictError):
        other.acquire()
    other.close()
    assert paths.control_file.exists()
    files.close()
    assert not paths.control_file.exists()
    assert not paths.pid_file.exists()
    other.acquire()
    other.close()


def test_service_stop_before_attach_is_retained():
    runtime = WebRuntime()
    runtime.request_shutdown("service")
    exits = []
    runtime.attach(lambda: exits.append(True))
    runtime.ready()
    assert exits == [True]
    assert runtime.snapshot().phase == LifecyclePhase.STOPPING
    runtime.finish()
    assert runtime.snapshot().phase == LifecyclePhase.STOPPED
    with pytest.raises(OperationConflictError):
        runtime.attach(lambda: None)


def test_systemd_web_unit_uses_clean_exit_policy(app_context, systemd):
    from bedrock_server_manager.web.hosting.service import create_web_service_file

    create_web_service_file(app_context.data_dir)
    content = systemd.path().read_text()
    assert "Restart=on-failure" in content
    assert "TimeoutStopSec=180s" in content
    assert "ExecStop=" not in content


def test_stale_control_is_replaced_only_after_lock_acquired(tmp_path):
    (tmp_path / "runtime").mkdir(parents=True, exist_ok=True)
    (tmp_path / "runtime" / "web_server.control.json").write_text("corrupt")
    files = ControlFiles(tmp_path, WebRuntime())
    files.acquire()
    files.publish("::", 8080)
    paths = WebProcessPaths(
        config_dir=str(tmp_path), data_dir=str(tmp_path), db_url="sqlite:///test"
    )
    assert read_control(paths).url == "http://[::1]:8080/api/v1/runtime/shutdown"
    files.close()


def test_runtime_token_comparison_rejects_non_ascii():
    assert not WebRuntime().authenticate_local("é")


async def test_force_stop_requires_verified_legacy_identity(tmp_path):
    from bedrock_server_manager.error import ServerStopError
    from bedrock_server_manager.web.hosting.process import stop_local

    paths = WebProcessPaths(
        config_dir=str(tmp_path), data_dir=str(tmp_path), db_url="sqlite:///test"
    )
    pid = paths.pid_file
    pid.parent.mkdir(parents=True, exist_ok=True)
    pid.write_text(str(os.getpid()))
    with pytest.raises(ServerStopError, match="No graceful"):
        await stop_local(paths)
    # The running pytest process must never be terminated merely because a PID file names it.
    from bedrock_server_manager.error import ServerProcessError

    with pytest.raises(ServerProcessError):
        await stop_local(paths, force=True)
    assert pid.exists()


async def test_shutdown_drains_inflight_request_before_lifespan_cleanup(app_context):
    import asyncio
    import socket

    from httpx2 import AsyncClient, TransportError

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    runtime = WebRuntime()
    server = create_server(
        app_context, WebRunOptions(host="127.0.0.1", port=port), runtime
    )
    entered, release = asyncio.Event(), asyncio.Event()

    @server.config.app.get("/api/v1/slow-runtime-test", include_in_schema=False)
    async def slow():
        entered.set()
        await release.wait()
        # Lifespan cleanup must not dispose dependencies while this request runs.
        assert app_context.db.engine is not None
        return {"finished": True}

    serving = asyncio.create_task(server.serve())
    pending = None
    try:
        async with AsyncClient(timeout=10, trust_env=False) as client:
            async with asyncio.timeout(10):
                while True:
                    try:
                        response = await client.get(
                            f"http://127.0.0.1:{port}/api/v1/info"
                        )
                        if response.status_code == 200:
                            break
                    except TransportError:
                        pass
                    await asyncio.sleep(0.01)
            pending = asyncio.create_task(
                client.get(f"http://127.0.0.1:{port}/api/v1/slow-runtime-test")
            )
            await asyncio.wait_for(entered.wait(), 5)
            response = await client.post(
                f"http://127.0.0.1:{port}/api/v1/runtime/shutdown",
                json={},
                headers={"X-BSM-Shutdown-Token": runtime._token},
            )
            assert response.status_code == 202
            assert not serving.done()
            assert app_context.lifecycle_phase == LifecyclePhase.READY
            release.set()
            assert (await pending).json() == {"finished": True}
            await asyncio.wait_for(serving, 10)
            assert app_context.lifecycle_phase == LifecyclePhase.STOPPED
            assert runtime.snapshot().phase == LifecyclePhase.STOPPED
            assert app_context.db.engine is None
    finally:
        release.set()
        server.should_exit = True
        if pending is not None:
            await asyncio.gather(pending, return_exceptions=True)
        await asyncio.wait_for(serving, 10)


async def test_force_identity_rejects_reused_pid_and_other_configuration(
    tmp_path, monkeypatch
):
    from bedrock_server_manager.error import ServerProcessError
    from bedrock_server_manager.web.hosting.control import ControlRecord
    from bedrock_server_manager.web.hosting.process import verify_web_owner

    paths = WebProcessPaths(
        config_dir=str(tmp_path), data_dir=str(tmp_path), db_url="sqlite://"
    )

    class Process:
        def cmdline(self):
            return ["python", "-m", "bedrock_server_manager", "web", "start"]

        def create_time(self):
            return 100.0

    monkeypatch.setattr(
        "bedrock_server_manager.web.hosting.process.psutil.Process", lambda _: Process()
    )
    record = ControlRecord(
        instance_id="test",
        pid=123,
        host="127.0.0.1",
        port=11325,
        token="test",
        config_dir=str(tmp_path),
        created_at=100,
    )
    await verify_web_owner(paths, record.pid, record)
    for updates in (
        {"created_at": 101},
        {"config_dir": str(tmp_path / "other")},
        {"created_at": None},
    ):
        with pytest.raises(ServerProcessError):
            await verify_web_owner(paths, record.pid, record.model_copy(update=updates))

    class Unrelated(Process):
        def cmdline(self):
            return ["python", "unrelated.py", "web", "start"]

    monkeypatch.setattr(
        "bedrock_server_manager.web.hosting.process.psutil.Process",
        lambda _: Unrelated(),
    )
    with pytest.raises(ServerProcessError):
        await verify_web_owner(paths, record.pid, record)


async def test_invalid_shutdown_receipt_preserves_control_record(tmp_path, monkeypatch):
    from httpx2 import AsyncClient, MockTransport, Response

    from bedrock_server_manager.error import ServerStopError
    from bedrock_server_manager.web.hosting.control import ControlRecord
    from bedrock_server_manager.web.hosting.process import stop_local

    paths = WebProcessPaths(
        config_dir=str(tmp_path), data_dir=str(tmp_path), db_url="sqlite://"
    )
    record = ControlRecord(
        instance_id="test", pid=123, host="127.0.0.1", port=11325, token="test"
    )
    data = record.model_dump(mode="json")
    data["token"] = "test"
    import json

    paths.control_file.parent.mkdir(parents=True, exist_ok=True)
    paths.control_file.parent.mkdir(parents=True, exist_ok=True)
    paths.control_file.write_text(json.dumps(data))
    transport = MockTransport(
        lambda request: Response(202, json={"unexpected": "response"})
    )
    monkeypatch.setattr(
        "bedrock_server_manager.web.hosting.process.AsyncClient",
        lambda **kwargs: AsyncClient(transport=transport, **kwargs),
    )
    with pytest.raises(ServerStopError, match="Invalid shutdown response"):
        await stop_local(paths)
    assert paths.control_file.exists()


async def test_restart_requires_permission_and_supports_integration_tokens(
    app_context, test_app, unauth_client, auth_client, admin_auth_client
):
    from tests.bsm.web.helpers import issue_token

    runtime, server = attach_runtime(app_context, test_app)
    runtime.configure(restart_supported=True, hosting_mode="detached", debug=True)

    status_resp = await admin_auth_client.get("/api/v1/runtime")
    assert status_resp.status_code == 200
    status_body = status_resp.json()
    assert status_body["hosting_mode"] == "detached"
    assert status_body["debug"] is True
    assert status_body["reload_enabled"] is False
    assert status_body["restart_supported"] is True
    assert status_body["restart_requested"] is False
    assert status_body["restart_reason"] is None

    assert (
        await unauth_client.post("/api/v1/runtime/restart", json={})
    ).status_code == 401
    assert (
        await auth_client.post("/api/v1/runtime/restart", json={})
    ).status_code == 403

    # Integration token without runtime:restart is rejected; with runtime:restart succeeds.
    without_perm = await issue_token(
        admin_auth_client,
        {"name": "no-restart", "permissions": ["runtime:read"]},
    )
    assert (
        await unauth_client.post(
            "/api/v1/runtime/restart",
            json={},
            headers={"Authorization": f"Bearer {without_perm['token']}"},
        )
    ).status_code == 403

    with_perm = await issue_token(
        admin_auth_client,
        {"name": "allow-restart", "permissions": ["runtime:restart"]},
    )
    response = await unauth_client.post(
        "/api/v1/runtime/restart",
        json={},
        headers={"Authorization": f"Bearer {with_perm['token']}"},
    )
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["status"] == "accepted"
    assert payload["restart_requested"] is True
    assert payload["restart_reason"] == "administrator"
    assert payload["shutdown_requested"] is False
    assert payload["phase"] == "stopping"
    assert server.should_exit

    # Duplicate restart request is idempotent and preserves the original reason.
    duplicate = await admin_auth_client.post("/api/v1/runtime/restart", json={})
    assert duplicate.status_code == 202
    assert duplicate.json() == payload

    # Other API mutations are rejected while restarting.
    assert (
        await admin_auth_client.post("/api/v1/server/install", json={})
    ).status_code == 503


async def test_restart_unsupported_or_unmanaged_returns_503(
    app_context, test_app, admin_auth_client
):
    assert (
        await admin_auth_client.post("/api/v1/runtime/restart", json={})
    ).status_code == 503

    runtime, server = attach_runtime(app_context, test_app)
    assert runtime.snapshot().restart_supported is False
    assert (
        await admin_auth_client.post("/api/v1/runtime/restart", json={})
    ).status_code == 503
    assert not server.should_exit


async def test_local_restart_capability_is_scoped_and_loopback_only(
    app_context, test_app, running_app, unauth_client
):
    from httpx2 import ASGITransport, AsyncClient

    runtime, server = attach_runtime(app_context, test_app)
    runtime.configure(restart_supported=True)

    # Cross-capability and invalid tokens must fail.
    for headers in (
        {"X-BSM-Restart-Token": "invalid"},
        {"X-BSM-Restart-Token": runtime._token},
        {"X-BSM-Restart-Token": runtime._readiness_token},
    ):
        assert (
            await unauth_client.post(
                "/api/v1/runtime/restart", json={}, headers=headers
            )
        ).status_code == 401

    restart_headers = {"X-BSM-Restart-Token": runtime._restart_token}
    assert (
        await unauth_client.get("/api/v1/runtime", headers=restart_headers)
    ).status_code == 401
    assert (
        await unauth_client.post(
            "/api/v1/runtime/shutdown", json={}, headers=restart_headers
        )
    ).status_code == 401
    assert (
        await unauth_client.get("/api/v1/health", headers=restart_headers)
    ).status_code == 401

    # Remote peer must be rejected with 403 even with the valid local token.
    async with AsyncClient(
        transport=ASGITransport(app=running_app, client=("203.0.113.10", 12345)),
        base_url="http://testserver",
    ) as remote_client:
        assert (
            await remote_client.post(
                "/api/v1/runtime/restart", json={}, headers=restart_headers
            )
        ).status_code == 403

    # Valid loopback local restart succeeds and never leaks token.
    response = await unauth_client.post(
        "/api/v1/runtime/restart", json={}, headers=restart_headers
    )
    assert response.status_code == 202
    assert response.json()["restart_reason"] == "local_cli"
    assert response.json()["restart_requested"] is True
    assert runtime._restart_token not in response.text
    assert server.should_exit


async def test_competing_shutdown_and_restart_requests(
    app_context, test_app, admin_auth_client
):
    # Case 1: Shutdown pending -> restart returns 409 Conflict.
    runtime, _ = attach_runtime(app_context, test_app)
    runtime.configure(restart_supported=True)
    assert (
        await admin_auth_client.post("/api/v1/runtime/shutdown", json={})
    ).status_code == 202
    conflict = await admin_auth_client.post("/api/v1/runtime/restart", json={})
    assert conflict.status_code == 409

    # Case 2: Restart pending -> shutdown cancels restart and wins.
    runtime2, _ = attach_runtime(app_context, test_app)
    runtime2.configure(restart_supported=True)
    restart_resp = await admin_auth_client.post("/api/v1/runtime/restart", json={})
    assert restart_resp.status_code == 202
    assert restart_resp.json()["restart_requested"] is True

    shutdown_resp = await admin_auth_client.post("/api/v1/runtime/shutdown", json={})
    assert shutdown_resp.status_code == 202
    body = shutdown_resp.json()
    assert body["shutdown_requested"] is True
    assert body["shutdown_reason"] == "administrator"
    assert body["restart_requested"] is False
    assert body["restart_reason"] is None
    assert not runtime2.should_restart


async def test_restart_loop_rate_limit_returns_429(
    app_context, test_app, admin_auth_client
):
    from bedrock_server_manager.web.hosting.runtime import WebHostController

    now = [100.0]
    host = WebHostController(
        max_restarts=2,
        restart_window_seconds=60.0,
        clock=lambda: now[0],
    )
    for _ in range(2):
        runtime, _ = attach_runtime(app_context, test_app)
        host.bind_runtime(runtime)
        resp = await admin_auth_client.post("/api/v1/runtime/restart", json={})
        assert resp.status_code == 202
        now[0] += 5.0

    runtime3, server3 = attach_runtime(app_context, test_app)
    host.bind_runtime(runtime3)
    limited = await admin_auth_client.post("/api/v1/runtime/restart", json={})
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    assert not server3.should_exit
    assert not runtime3.should_restart

    # Once the window elapses, restarts are allowed again.
    now[0] += 60.0
    allowed = await admin_auth_client.post("/api/v1/runtime/restart", json={})
    assert allowed.status_code == 202
    assert server3.should_exit


def test_external_asgi_opt_in_restart_callback():
    exits: list[str] = []
    restarts: list[str] = []
    runtime = WebRuntime(hosting_mode="external_asgi", restart_supported=False)
    assert runtime.snapshot().hosting_mode == "external_asgi"
    assert runtime.snapshot().restart_supported is False

    runtime.attach(
        lambda: exits.append("exit"),
        request_restart=lambda: restarts.append("restart"),
    )
    runtime.ready()
    assert runtime.snapshot().restart_supported is True
    receipt = runtime.request_restart("administrator")
    assert receipt.restart_requested is True
    assert restarts == ["restart"]
    assert exits == []
