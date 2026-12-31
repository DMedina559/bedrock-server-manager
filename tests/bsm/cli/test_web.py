from types import SimpleNamespace
from unittest.mock import AsyncMock

from click.testing import CliRunner

from bedrock_server_manager.cli import web as web_cli
from bedrock_server_manager.cli.web import web
from bedrock_server_manager.error import BSMError
from bedrock_server_manager.web.hosting.process import WebProcessPaths
from bedrock_server_manager.web.hosting.runtime import WebRunOptions


def test_start_web_server_direct_success(runner, app_context, monkeypatch):
    servers = []

    def run(server):
        server.started = True
        servers.append(server)

    monkeypatch.setattr("uvicorn.Server.run", run)
    result = runner.invoke(
        web,
        ["start", "--mode", "direct", "-H", "127.0.0.1", "-p", "8080"],
        obj={"app_context": app_context},
    )
    assert result.exit_code == 0
    assert "Attempting to start web server in 'direct' mode..." in result.output
    assert len(servers) == 1
    server = servers[0]
    assert server.config.host == "127.0.0.1"
    assert server.config.port == 8080
    assert server.config.app.state.app_context is app_context


def test_start_web_server_detached_success(runner, app_context, monkeypatch):
    """Test start web server CLI command successfully running in detached mode."""
    mock_api = AsyncMock(return_value=1234)
    monkeypatch.setattr("bedrock_server_manager.cli.web.start_detached", mock_api)

    result = runner.invoke(
        web,
        ["start", "--mode", "detached", "-H", "0.0.0.0", "-p", "8080"],
        obj={"app_context": app_context},
    )

    assert result.exit_code == 0
    assert "PID: 1234" in result.output
    mock_api.assert_awaited_once_with(
        WebProcessPaths(
            config_dir=app_context.config_dir,
            data_dir=app_context.data_dir,
            db_url=app_context.db_url,
        ),
        WebRunOptions(host="0.0.0.0", port=8080),
    )


def test_start_web_server_detached_error(runner, app_context, monkeypatch):
    """Test start web server CLI command failing in detached mode returns abort."""
    mock_api = AsyncMock(side_effect=BSMError("Port in use"))
    monkeypatch.setattr("bedrock_server_manager.cli.web.start_detached", mock_api)

    result = runner.invoke(
        web, ["start", "--mode", "detached"], obj={"app_context": app_context}
    )

    assert result.exit_code == 1  # Abort
    assert "Port in use" in result.output


def test_start_web_server_exception(runner, app_context, monkeypatch):
    """Test start web server CLI command catches application exceptions and aborts."""

    def mock_raise(*args, **kwargs):
        raise BSMError("Critical failure")

    monkeypatch.setattr("bedrock_server_manager.cli.web.run_web_server", mock_raise)

    result = runner.invoke(
        web, ["start", "--mode", "direct"], obj={"app_context": app_context}
    )

    assert result.exit_code == 1  # Abort
    assert "Failed to start web server: Critical failure" in result.output


def test_stop_web_server_success(runner, app_context):
    result = runner.invoke(web, ["stop"], obj={"app_context": app_context})
    assert result.exit_code == 0
    assert "Web server not running" in result.output


def test_stop_web_server_error(runner, app_context, monkeypatch):
    """Test stop web server CLI command catching application errors and aborts."""

    async def mock_raise(*args, **kwargs):
        raise BSMError("Could not stop")

    monkeypatch.setattr("bedrock_server_manager.cli.web.stop_local", mock_raise)

    result = runner.invoke(web, ["stop"], obj={"app_context": app_context})

    assert result.exit_code == 1  # Abort
    assert "Failed to stop web server: Could not stop" in result.output


def test_web_health_healthy_and_json_and_quiet(runner, tmp_path, monkeypatch):
    import json

    from bedrock_server_manager.web.hosting.process import LocalHealthResult

    healthy = LocalHealthResult(
        healthy=True,
        reason="Application is ready and healthy",
        status_code=200,
        payload={
            "ready": True,
            "lifecycle": "ready",
            "health": "healthy",
            "instance_id": "abc",
            "pid": 123,
        },
    )
    monkeypatch.setattr(
        "bedrock_server_manager.cli.web.check_local_health",
        AsyncMock(return_value=healthy),
    )

    res = runner.invoke(web, ["health"], obj={"config_dir": str(tmp_path)})
    assert res.exit_code == 0
    assert "Healthy:" in res.output

    res_json = runner.invoke(
        web, ["health", "--json"], obj={"config_dir": str(tmp_path)}
    )
    assert res_json.exit_code == 0
    parsed = json.loads(res_json.output)
    assert parsed["healthy"] is True
    assert parsed["status_code"] == 200

    res_quiet = runner.invoke(
        web, ["health", "--quiet"], obj={"config_dir": str(tmp_path)}
    )
    assert res_quiet.exit_code == 0
    assert res_quiet.output == ""


def test_web_health_unhealthy_exits_nonzero(runner, tmp_path, monkeypatch):
    from bedrock_server_manager.web.hosting.process import LocalHealthResult

    unhealthy = LocalHealthResult(
        healthy=False,
        reason="Control file not found",
    )
    monkeypatch.setattr(
        "bedrock_server_manager.cli.web.check_local_health",
        AsyncMock(return_value=unhealthy),
    )

    res = runner.invoke(web, ["health", "--quiet"], obj={"config_dir": str(tmp_path)})
    assert res.exit_code == 1
    assert res.output == ""


def test_cli_web_health_and_stop_skip_logging_and_app_context(
    runner, tmp_path, monkeypatch
):
    """Lightweight web commands must not initialize file logging or AppContext."""
    from bedrock_server_manager.__main__ import create_cli_app

    def forbid(*args, **kwargs):
        raise AssertionError("Should not initialize logging or AppContext")

    monkeypatch.setattr("bedrock_server_manager.__main__.setup_logging", forbid)
    monkeypatch.setattr("bedrock_server_manager.__main__.AppContext", forbid)

    cli = create_cli_app()

    # Bare invocation prints help and exits 0 without touching logging/DB
    bare = runner.invoke(cli, [])
    assert bare.exit_code == 0
    assert "Usage:" in bare.output

    # web health fails cleanly when no control file exists, without logging/DB
    health_res = runner.invoke(
        cli, ["--config-dir", str(tmp_path), "web", "health", "--quiet"]
    )
    assert health_res.exit_code == 1


async def test_check_local_health_validates_identity_and_status(tmp_path, monkeypatch):
    import json

    from bedrock_server_manager.web.hosting.process import check_local_health

    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    control = {
        "instance_id": "inst-1",
        "pid": 4321,
        "host": "127.0.0.1",
        "port": 11325,
        "token": "shutdown-tok",
        "readiness_token": "ready-tok",
    }
    (runtime_dir / "web_server.control.json").write_text(
        json.dumps(control), encoding="utf-8"
    )

    class _FakeResponse:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self._body = body

        def json(self):
            return self._body

    responses = []

    class _FakeClient:
        def __init__(self, **kwargs):
            assert kwargs["trust_env"] is False
            assert kwargs["follow_redirects"] is False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            assert url == "http://127.0.0.1:11325/api/health"
            assert headers == {"X-BSM-Readiness-Token": "ready-tok"}
            return responses.pop(0)

    monkeypatch.setattr(
        "bedrock_server_manager.web.hosting.process.AsyncClient", _FakeClient
    )

    # 1. Healthy & matching identity
    responses.append(
        _FakeResponse(
            200,
            {
                "ready": True,
                "lifecycle": "ready",
                "health": "healthy",
                "instance_id": "inst-1",
                "pid": 4321,
            },
        )
    )
    res = await check_local_health(str(tmp_path))
    assert res.healthy is True

    # 2. Degraded health
    responses.append(
        _FakeResponse(
            200,
            {
                "ready": True,
                "lifecycle": "ready",
                "health": "degraded",
                "instance_id": "inst-1",
                "pid": 4321,
            },
        )
    )
    res = await check_local_health(str(tmp_path))
    assert res.healthy is False

    # 3. Mismatched pid
    responses.append(
        _FakeResponse(
            200,
            {
                "ready": True,
                "lifecycle": "ready",
                "health": "healthy",
                "instance_id": "inst-1",
                "pid": 9999,
            },
        )
    )
    res = await check_local_health(str(tmp_path))
    assert res.healthy is False

    # 4. Redirect / non-200 status
    responses.append(_FakeResponse(307, {}))
    res = await check_local_health(str(tmp_path))
    assert res.healthy is False
    assert res.status_code == 307


def test_restart_web_server_cli_success_and_error(runner, tmp_path, monkeypatch):
    mock_restart = AsyncMock(return_value="Web server restarted gracefully.")
    monkeypatch.setattr("bedrock_server_manager.cli.web.restart_local", mock_restart)

    ok = runner.invoke(
        web, ["restart", "--timeout", "30"], obj={"config_dir": str(tmp_path)}
    )
    assert ok.exit_code == 0
    assert "restarted gracefully" in ok.output
    mock_restart.assert_awaited_once_with(str(tmp_path), timeout=30.0)

    monkeypatch.setattr(
        "bedrock_server_manager.cli.web.restart_local",
        AsyncMock(side_effect=BSMError("Web server is not running.")),
    )
    err = runner.invoke(web, ["restart"], obj={"config_dir": str(tmp_path)})
    assert err.exit_code == 1
    assert "Failed to restart web server: Web server is not running." in err.output


def test_cli_web_restart_skips_logging_and_app_context(runner, tmp_path, monkeypatch):
    """Lightweight web restart must not initialize file logging or AppContext."""
    from bedrock_server_manager.__main__ import create_cli_app

    def forbid(*args, **kwargs):
        raise AssertionError("Should not initialize logging or AppContext")

    monkeypatch.setattr("bedrock_server_manager.__main__.setup_logging", forbid)
    monkeypatch.setattr("bedrock_server_manager.__main__.AppContext", forbid)

    cli = create_cli_app()
    res = runner.invoke(cli, ["--config-dir", str(tmp_path), "web", "restart"])
    assert res.exit_code == 1
    assert "Web server is not running" in res.output


async def test_restart_local_posts_restart_token_and_awaits_new_instance(
    tmp_path, monkeypatch
):
    import json

    from bedrock_server_manager.web.hosting.process import (
        LocalHealthResult,
        restart_local,
    )

    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    control_path = runtime_dir / "web_server.control.json"
    control_path.write_text(
        json.dumps(
            {
                "instance_id": "inst-1",
                "pid": 4321,
                "host": "127.0.0.1",
                "port": 11325,
                "token": "shutdown-tok",
                "readiness_token": "ready-tok",
                "restart_token": "restart-tok",
            }
        ),
        encoding="utf-8",
    )

    class _FakeResponse:
        status_code = 202

        def json(self):
            return {
                "status": "accepted",
                "instance_id": "inst-1",
                "pid": 4321,
                "phase": "stopping",
                "hosting_mode": "detached",
                "debug": False,
                "reload_enabled": False,
                "restart_supported": True,
                "shutdown_requested": False,
                "shutdown_reason": None,
                "restart_requested": True,
                "restart_reason": "local_cli",
            }

    class _FakeClient:
        def __init__(self, **kwargs):
            assert kwargs["trust_env"] is False
            assert kwargs["follow_redirects"] is False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            assert url == "http://127.0.0.1:11325/api/v1/runtime/restart"
            assert json == {}
            assert headers == {"X-BSM-Restart-Token": "restart-tok"}
            # Publish new generation control record after acceptance.
            control_path.write_text(
                __import__("json").dumps(
                    {
                        "instance_id": "inst-2",
                        "pid": 4321,
                        "host": "127.0.0.1",
                        "port": 11325,
                        "token": "shutdown-tok-2",
                        "readiness_token": "ready-tok-2",
                        "restart_token": "restart-tok-2",
                    }
                ),
                encoding="utf-8",
            )
            return _FakeResponse()

    monkeypatch.setattr(
        "bedrock_server_manager.web.hosting.process.AsyncClient", _FakeClient
    )
    monkeypatch.setattr(
        "bedrock_server_manager.web.hosting.process.check_local_health",
        AsyncMock(
            return_value=LocalHealthResult(
                healthy=True,
                reason="Application is ready and healthy",
                status_code=200,
                payload={
                    "instance_id": "inst-2",
                    "pid": 4321,
                    "ready": True,
                    "lifecycle": "ready",
                    "health": "healthy",
                },
            )
        ),
    )

    msg = await restart_local(str(tmp_path), timeout=5.0)
    assert "restarted gracefully" in msg


def test_cli_web_start_reload_flag_validation_and_forwarding(tmp_path, monkeypatch):
    runner = CliRunner()
    watch_dir = tmp_path / "src"
    watch_dir.mkdir()
    captured: dict[str, object] = {}

    def fake_run_web_server(context, **kwargs):
        captured["context"] = context
        captured["kwargs"] = kwargs

    monkeypatch.setattr(web_cli, "run_web_server", fake_run_web_server)
    obj = {"app_context": SimpleNamespace(config_dir=str(tmp_path))}

    # Detached + --reload must be rejected.
    res = runner.invoke(
        web_cli.web, ["start", "--mode", "detached", "--reload"], obj=obj
    )
    assert res.exit_code != 0
    assert "direct foreground mode" in res.output

    # --reload-dir without --reload must be rejected.
    res = runner.invoke(web_cli.web, ["start", "--reload-dir", str(watch_dir)], obj=obj)
    assert res.exit_code != 0
    assert "require --reload" in res.output

    # --debug alone stays decoupled from --reload.
    res = runner.invoke(web_cli.web, ["start", "--debug"], obj=obj)
    assert res.exit_code == 0, res.output
    assert captured["kwargs"]["debug"] is True
    assert captured["kwargs"]["reload"] is False

    # --reload forwards all reload flags cleanly.
    res = runner.invoke(
        web_cli.web,
        [
            "start",
            "--reload",
            "--reload-dir",
            str(watch_dir),
            "--reload-include",
            "*.py",
            "--reload-exclude",
            "*.bak",
            "--reload-delay",
            "0.5",
        ],
        obj=obj,
    )
    assert res.exit_code == 0, res.output
    assert captured["kwargs"]["debug"] is False
    assert captured["kwargs"]["reload"] is True
    assert captured["kwargs"]["reload_dirs"] == [str(watch_dir.resolve())]
    assert captured["kwargs"]["reload_includes"] == ["*.py"]
    assert captured["kwargs"]["reload_excludes"] == ["*.bak"]
    assert captured["kwargs"]["reload_delay"] == 0.5
