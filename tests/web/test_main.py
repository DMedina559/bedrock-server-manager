from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from bedrock_server_manager.web.hosting.runtime import WebRunOptions, WebRuntime
from bedrock_server_manager.web.main import create_server, run_web_server


def test_run_web_server_default_config(app_context, monkeypatch):
    """Test run_web_server uses default config if none provided."""
    mock_run = MagicMock()
    monkeypatch.setattr("uvicorn.Server.run", mock_run)

    server_instance = create_server(app_context, WebRunOptions(), WebRuntime())

    mock_run.assert_not_called()
    # Check config that was passed to Server
    assert server_instance.config.host == "127.0.0.1"
    assert server_instance.config.port == 11325
    assert server_instance.config.log_level is None
    assert server_instance.config.reload is False


async def test_run_web_server_cli_args(app_context, monkeypatch):
    """Test run_web_server prefers CLI args over settings."""
    mock_run = MagicMock()
    monkeypatch.setattr("uvicorn.Server.run", mock_run)

    await app_context.settings.set("web.host", "10.0.0.1")
    await app_context.settings.set("web.port", 8080)

    server_instance = create_server(
        app_context,
        WebRunOptions(host="192.168.1.1", port=9000, debug=True),
        WebRuntime(),
    )

    assert server_instance.config.host == "192.168.1.1"
    assert server_instance.config.port == 9000
    assert server_instance.config.log_level == "debug"
    assert server_instance.config.reload is False


def test_run_web_server_invalid_host_type(app_context, monkeypatch):
    """Test run_web_server raises ValueError for non-string host."""
    with pytest.raises(ValidationError):
        run_web_server(app_context, host=123)


async def test_run_web_server_invalid_port_setting(app_context, monkeypatch):
    """Invalid persisted settings are rejected before web startup."""
    mock_run = MagicMock()
    monkeypatch.setattr("uvicorn.Server.run", mock_run)

    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        await app_context.settings.set("web.port", "invalid")

    server_instance = create_server(app_context, WebRunOptions(), WebRuntime())

    assert server_instance.config.port == 11325


def test_run_web_server_exception_propagation(app_context, monkeypatch):
    """Test run_web_server logs and re-raises exceptions during startup."""
    mock_run = MagicMock(side_effect=RuntimeError("Server crashed"))
    monkeypatch.setattr("uvicorn.Server.run", mock_run)

    with pytest.raises(RuntimeError, match="Server crashed"):
        run_web_server(app_context)


def test_web_logging_respects_verbosity_and_preserves_host_handlers(
    app_context, monkeypatch, caplog
):
    import logging

    logger = logging.getLogger("uvicorn.access")
    handler = logging.NullHandler()
    logger.addHandler(handler)
    monkeypatch.setattr("uvicorn.Server.run", MagicMock())
    try:
        with caplog.at_level(logging.INFO):
            create_server(app_context, WebRunOptions(), WebRuntime())
            logger.info("GET /health 200")
            logging.getLogger("uvicorn.error").info("connection open")
            logging.getLogger("uvicorn.error").warning("WebSocket rejected")
        assert not any(
            "GET /health" in record.message or record.message == "connection open"
            for record in caplog.records
        )
        assert any(record.message == "WebSocket rejected" for record in caplog.records)
        with caplog.at_level(logging.DEBUG):
            create_server(app_context, WebRunOptions(), WebRuntime())
            logger.info("GET /health 200")
            logging.getLogger("uvicorn.error").info("connection open")
        assert not any(
            "GET /health" in record.message or record.message == "connection open"
            for record in caplog.records
        )
        with caplog.at_level(logging.DEBUG):
            create_server(app_context, WebRunOptions(debug=True), WebRuntime())
            logger.info("GET /health 200")
        assert handler in logger.handlers
        assert logger.propagate
        assert any(
            record.message == "GET /health 200" and record.levelno == logging.DEBUG
            for record in caplog.records
        )
    finally:
        logger.removeHandler(handler)


async def test_run_web_server_restarts_into_fresh_generation_and_rotates_control(
    app_context,
):
    import asyncio
    import socket
    import threading

    from httpx2 import AsyncClient, TransportError

    from bedrock_server_manager.error import OperationConflictError
    from bedrock_server_manager.web.hosting.control import ControlFiles
    from bedrock_server_manager.web.hosting.process import WebProcessPaths, read_control
    from bedrock_server_manager.web.hosting.runtime import WebHostController

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    paths = WebProcessPaths(
        config_dir=app_context.config_dir,
        data_dir=app_context.data_dir,
        db_url=app_context.db_url,
    )
    seen_runtimes = []
    host = WebHostController(
        hosting_mode="direct",
        restart_supported=True,
        on_runtime_change=lambda rt: seen_runtimes.append(rt),
    )
    errors: list[BaseException] = []

    def serve():
        try:
            run_web_server(
                app_context,
                host="127.0.0.1",
                port=port,
                host_controller=host,
            )
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    try:
        async with AsyncClient(timeout=5, trust_env=False) as client:
            # Wait for Gen 1 control record and /api/health ready.
            gen1_record = None
            async with asyncio.timeout(15):
                while True:
                    rec = read_control(paths)
                    if rec is not None and rec.readiness_token is not None:
                        try:
                            resp = await client.get(
                                f"http://127.0.0.1:{port}/api/v1/health",
                                headers={
                                    "X-BSM-Readiness-Token": rec.readiness_token.get_secret_value()
                                },
                            )
                            if resp.status_code == 200 and resp.json()["ready"]:
                                gen1_record = rec
                                break
                        except TransportError:
                            pass
                    await asyncio.sleep(0.05)

            assert gen1_record is not None
            assert gen1_record.restart_token is not None

            # Exclusive lock must reject a second host while Gen 1 is running.
            contender = ControlFiles(app_context.config_dir, WebRuntime())
            with pytest.raises(OperationConflictError):
                contender.acquire()

            # Trigger restart via local restart token.
            restart_resp = await client.post(
                gen1_record.restart_url,
                json={},
                headers={
                    "X-BSM-Restart-Token": gen1_record.restart_token.get_secret_value()
                },
            )
            assert restart_resp.status_code == 202
            body = restart_resp.json()
            assert body["restart_requested"] is True
            assert body["restart_reason"] == "local_cli"
            assert body["instance_id"] == gen1_record.instance_id

            # Wait for Gen 2 with a NEW instance_id and rotated tokens.
            gen2_record = None
            async with asyncio.timeout(20):
                while True:
                    rec = read_control(paths)
                    if (
                        rec is not None
                        and rec.instance_id != gen1_record.instance_id
                        and rec.readiness_token is not None
                    ):
                        try:
                            resp = await client.get(
                                f"http://127.0.0.1:{port}/api/v1/health",
                                headers={
                                    "X-BSM-Readiness-Token": rec.readiness_token.get_secret_value()
                                },
                            )
                            if resp.status_code == 200 and resp.json()["ready"]:
                                gen2_record = rec
                                break
                        except TransportError:
                            pass
                    await asyncio.sleep(0.05)

            assert gen2_record is not None
            assert gen2_record.pid == gen1_record.pid
            assert gen2_record.instance_id != gen1_record.instance_id
            assert (
                gen2_record.token.get_secret_value()
                != gen1_record.token.get_secret_value()
            )
            assert gen2_record.restart_token is not None
            assert (
                gen2_record.restart_token.get_secret_value()
                != gen1_record.restart_token.get_secret_value()
            )
            assert len(seen_runtimes) == 2

            # Shut down Gen 2 cleanly.
            stop_resp = await client.post(
                gen2_record.url,
                json={},
                headers={"X-BSM-Shutdown-Token": gen2_record.token.get_secret_value()},
            )
            assert stop_resp.status_code == 202
    finally:
        if thread.is_alive():
            host.request_shutdown("service")
        thread.join(timeout=15)

    assert not thread.is_alive()
    assert not errors
    assert not paths.control_file.exists()
    assert not paths.pid_file.exists()

    # Verify diagnostic history persisted both restart request and completion across runs.
    check_ctx = app_context.clone_for_restart()
    await check_ctx.load()
    try:
        history = await check_ctx.diagnostics.history.read(
            subsystem="runtime", limit=50
        )
        codes = {record.code for record in history.records}
        assert "runtime_restart_requested" in codes
        assert "runtime_restart_completed" in codes
    finally:
        await check_ctx.diagnostics.close()
        await check_ctx.db.shutdown()


async def test_restart_snapshots_and_restores_running_bedrock_servers(
    app_context, real_bedrock_server
):
    import asyncio

    from bedrock_server_manager.web.app import create_web_app
    from bedrock_server_manager.web.hosting.runtime import RestartMetadata

    server_name = real_bedrock_server.server_name
    # Register a second server that stays intentionally stopped.
    await app_context.server_service.register_or_update_server(
        "offline_server", status="STOPPED"
    )

    gen1_runtime = WebRuntime(restart_supported=True)
    gen1_runtime.attach(lambda: None)
    app1 = create_web_app(app_context, gen1_runtime)
    async with app1.router.lifespan_context(app1):
        await app_context.api.server.start({"server_name": server_name})
        assert await real_bedrock_server.is_running()
        gen1_runtime.accept_restart("administrator")

    # Gen 1 stopped the running server cleanly and snapshotted it (not offline_server).
    assert not await real_bedrock_server.is_running()
    assert app_context.stopped_running_servers == [server_name]

    # Gen 2 restores the previously running server after reaching READY.
    gen2_ctx = app_context.clone_for_restart()
    await gen2_ctx.load()
    meta = RestartMetadata(
        restart_id="restart-test-1",
        reason="administrator",
        started_monotonic=0.0,
        restore_servers=(server_name, "missing_server"),
    )
    gen2_runtime = WebRuntime(restart_supported=True, previous_restart=meta)
    gen2_runtime.attach(lambda: None)
    app2 = create_web_app(gen2_ctx, gen2_runtime)
    async with app2.router.lifespan_context(app2):
        assert gen2_ctx._restore_servers_task is not None
        await asyncio.wait_for(gen2_ctx._restore_servers_task, timeout=20)
        restored = gen2_ctx.get_server(server_name)
        assert await restored.is_running()
        assert server_name in gen2_ctx.bedrock_process_manager.servers
        assert "offline_server" not in gen2_ctx.bedrock_process_manager.servers


def test_run_web_server_external_stop_cancels_pending_restart(app_context, monkeypatch):
    from bedrock_server_manager.web.hosting.runtime import WebHostController

    generations = 0
    host = WebHostController(hosting_mode="direct", restart_supported=True)

    def fake_run(server):
        nonlocal generations
        generations += 1
        server.started = True
        rt = server.config.app.state.web_runtime
        rt.ready()
        rt.accept_restart("administrator")
        # External signal arrives before generation teardown completes.
        host.cancel_restart("signal")

    monkeypatch.setattr("uvicorn.Server.run", fake_run)
    run_web_server(app_context, host_controller=host)
    assert generations == 1


def test_run_web_server_gen2_startup_failure_does_not_loop(app_context, monkeypatch):
    from bedrock_server_manager.web.hosting.process import WebProcessPaths

    generations = 0

    def fake_run(server):
        nonlocal generations
        generations += 1
        if generations == 1:
            server.started = True
            rt = server.config.app.state.web_runtime
            rt.ready()
            rt.accept_restart("administrator")
            return
        raise RuntimeError("gen2 bind failed")

    monkeypatch.setattr("uvicorn.Server.run", fake_run)
    with pytest.raises(RuntimeError, match="gen2 bind failed"):
        run_web_server(app_context)
    assert generations == 2
    paths = WebProcessPaths(
        config_dir=app_context.config_dir,
        data_dir=app_context.data_dir,
        db_url=app_context.db_url,
    )
    assert not paths.control_file.exists()
    assert not paths.pid_file.exists()
