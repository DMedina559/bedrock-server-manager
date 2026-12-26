"""Tests for Uvicorn source-reload mode, watch safeguards, and worker coordination."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from bedrock_server_manager.cli import web as web_cli
from bedrock_server_manager.context import AppContext
from bedrock_server_manager.error import BSMError, OperationConflictError
from bedrock_server_manager.web import app as web_app_module
from bedrock_server_manager.web import reload as web_reload
from bedrock_server_manager.web.control import ControlFiles
from bedrock_server_manager.web.process import (
    WebProcessPaths,
    check_local_health,
    read_control,
    restart_local,
    stop_local,
)
from bedrock_server_manager.web.runtime import WebRuntime


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_resolve_reload_watch_config_defaults_to_package_dir(tmp_path):
    config_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    config_dir.mkdir()
    data_dir.mkdir()

    dirs, includes, excludes = web_reload.resolve_reload_watch_config(
        config_dir=config_dir,
        data_dir=data_dir,
    )

    assert dirs == [str(web_reload.default_reload_dir())]
    assert includes is None
    assert "*.db" in excludes
    assert "*.log" in excludes
    assert "*.control.json" in excludes
    assert "servers/*" in excludes


def test_resolve_reload_watch_config_rejects_runtime_and_missing_dirs(tmp_path):
    config_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    nested_data = data_dir / "servers"
    config_dir.mkdir()
    nested_data.mkdir(parents=True)

    with pytest.raises(BSMError, match="Refusing to watch"):
        web_reload.resolve_reload_watch_config(
            reload_dirs=[str(config_dir)],
            config_dir=config_dir,
            data_dir=data_dir,
        )

    with pytest.raises(BSMError, match="Refusing to watch"):
        web_reload.resolve_reload_watch_config(
            reload_dirs=[str(nested_data)],
            config_dir=config_dir,
            data_dir=data_dir,
        )

    with pytest.raises(BSMError, match="does not exist"):
        web_reload.resolve_reload_watch_config(
            reload_dirs=[str(tmp_path / "missing")],
            config_dir=config_dir,
            data_dir=data_dir,
        )


def test_resolve_reload_watch_config_excludes_nested_runtime_dirs(tmp_path):
    watch_root = tmp_path / "workspace"
    config_dir = watch_root / "cfg"
    data_dir = watch_root / "data"
    config_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    dirs, includes, excludes = web_reload.resolve_reload_watch_config(
        reload_dirs=[str(watch_root)],
        reload_includes=["*.py", "*.py"],
        reload_excludes=["*.tmp"],
        config_dir=config_dir,
        data_dir=data_dir,
    )

    assert dirs == [str(watch_root.resolve())]
    assert includes == ["*.py"]
    assert "cfg" in excludes
    assert "cfg/*" in excludes
    assert "data" in excludes
    assert "data/*" in excludes
    assert "*.tmp" in excludes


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


def test_create_app_consumes_reload_launch_state_and_sanitizes_debug_errors(
    tmp_path, monkeypatch
):
    from bedrock_server_manager.config import bcm_config

    monkeypatch.setattr(bcm_config, "_custom_config_dir", bcm_config._custom_config_dir)
    monkeypatch.setattr(bcm_config, "_custom_data_dir", bcm_config._custom_data_dir)
    monkeypatch.setattr(bcm_config, "_custom_db_url", bcm_config._custom_db_url)
    monkeypatch.setattr(bcm_config, "_custom_log_level", bcm_config._custom_log_level)

    config_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    db_path = tmp_path / "bsm.db"
    shutdown_file = config_dir / "runtime" / "web_server.reload_shutdown.test"
    config_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    launch = web_reload.ReloadLaunchState(
        config_dir=str(config_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{db_path}",
        host="127.0.0.1",
        port=11325,
        debug=True,
        hosting_mode="direct",
        supervisor_pid=os.getpid(),
        shutdown_file=str(shutdown_file),
    )
    monkeypatch.setenv(web_reload.RELOAD_LAUNCH_ENV, launch.model_dump_json())

    exit_called = False

    def fake_exit():
        nonlocal exit_called
        exit_called = True
        shutdown_file.parent.mkdir(parents=True, exist_ok=True)
        shutdown_file.write_text("shutdown\n", encoding="utf-8")

    monkeypatch.setattr(web_reload, "_active_worker_exit_hook", fake_exit)

    app = web_app_module.create_app(configure_logging=False)

    @app.get("/api/_test_boom")
    async def _boom():
        raise RuntimeError("sensitive internal detail")

    with TestClient(
        app, raise_server_exceptions=False, client=("127.0.0.1", 50000)
    ) as client:
        runtime = app.state.web_runtime
        assert runtime is not None
        snapshot = runtime.snapshot()
        assert snapshot.reload_enabled is True
        assert snapshot.restart_supported is False
        assert snapshot.debug is True

        # Control file should be published on ready.
        paths = WebProcessPaths(
            config_dir=str(config_dir),
            data_dir=str(data_dir),
            db_url=f"sqlite:///{db_path}",
        )
        record = read_control(paths)
        assert record is not None
        assert record.instance_id == snapshot.instance_id

        # Restart is rejected with 503 in reload mode.
        restart_resp = client.post(
            "/api/runtime/restart",
            json={},
            headers={"X-BSM-Restart-Token": record.restart_token.get_secret_value()},
        )
        assert restart_resp.status_code == 503

        # Debug mode must never leak Python tracebacks in HTTP error responses.
        boom_resp = client.get("/api/_test_boom")
        assert boom_resp.status_code == 500
        assert "Traceback" not in boom_resp.text
        assert "sensitive internal detail" not in boom_resp.text

        # Shutdown triggers the attached worker exit hook.
        stop_resp = client.post(
            "/api/runtime/shutdown",
            json={},
            headers={"X-BSM-Shutdown-Token": record.token.get_secret_value()},
        )
        assert stop_resp.status_code == 202
        assert exit_called is True
        assert shutdown_file.exists()


@pytest.mark.asyncio
async def test_reload_worker_skips_server_teardown_on_file_save_but_stops_on_shutdown(
    tmp_path,
):
    async def _run_case(*, shutdown_requested: bool) -> tuple[bool, bool]:
        cfg = tmp_path / ("stop" if shutdown_requested else "reload")
        data = cfg / "data"
        db = cfg / "bsm.db"
        cfg.mkdir(parents=True)
        data.mkdir(parents=True)

        context = AppContext(
            config_dir=str(cfg),
            data_dir=str(data),
            db_url=f"sqlite:///{db}",
        )
        await context.load()
        runtime = WebRuntime(reload_enabled=True, restart_supported=False)
        runtime.attach(lambda: None)
        if shutdown_requested:
            runtime.accept_shutdown("local_cli")
        context._web_runtime = runtime

        bpm = context.bedrock_process_manager
        quiesce_mock = AsyncMock()
        shutdown_mock = AsyncMock()
        bpm.quiesce = quiesce_mock  # type: ignore[method-assign]
        bpm.shutdown = shutdown_mock  # type: ignore[method-assign]
        context._started_components = {"servers"}

        await context.shutdown()
        return quiesce_mock.await_count > 0, shutdown_mock.await_count > 0

    quiesced_reload, stopped_reload = await _run_case(shutdown_requested=False)
    assert quiesced_reload is True
    assert stopped_reload is False

    quiesced_stop, stopped_stop = await _run_case(shutdown_requested=True)
    assert quiesced_stop is True
    assert stopped_stop is True


@pytest.mark.asyncio
async def test_live_reload_supervisor_reloads_on_file_change_and_stops_cleanly(
    tmp_path,
):
    config_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    watch_dir = tmp_path / "watch_src"
    db_path = tmp_path / "bsm.db"
    config_dir.mkdir()
    data_dir.mkdir()
    watch_dir.mkdir()
    watched_file = watch_dir / "trigger.py"
    watched_file.write_text("VALUE = 1\n", encoding="utf-8")

    port = _free_port()
    paths = WebProcessPaths(
        config_dir=str(config_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{db_path}",
    )

    env = dict(os.environ)
    env.pop("http_proxy", None)
    env.pop("https_proxy", None)
    env.pop("HTTP_PROXY", None)
    env.pop("HTTPS_PROXY", None)

    popen_kwargs: dict[str, object] = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "bedrock_server_manager",
            "--config-dir",
            str(config_dir),
            "--data-dir",
            str(data_dir),
            "--db-url",
            f"sqlite:///{db_path}",
            "web",
            "start",
            "--mode",
            "direct",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--reload",
            "--reload-dir",
            str(watch_dir),
            "--reload-delay",
            "0.1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        **popen_kwargs,
    )

    async def _wait_healthy(previous_instance_id: str | None = None) -> str:
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out, err = proc.communicate(timeout=5)
                raise AssertionError(
                    f"Reload supervisor exited prematurely ({proc.returncode}): "
                    f"{out.decode(errors='replace')}\n{err.decode(errors='replace')}"
                )
            record = read_control(paths)
            if record is not None and record.instance_id != previous_instance_id:
                health = await check_local_health(str(config_dir), timeout=2.0)
                if health.healthy:
                    return record.instance_id
            await asyncio.sleep(0.1)
        raise AssertionError("Timed out waiting for reload worker readiness")

    try:
        first_instance = await _wait_healthy()

        # Parent supervisor must hold the exclusive lock against overlapping instances.
        with pytest.raises(OperationConflictError):
            ControlFiles(config_dir, WebRuntime()).acquire()

        # Restart endpoint must report 503 unsupported in reload mode.
        with pytest.raises(BSMError, match="not supported"):
            await restart_local(str(config_dir), timeout=5.0)

        # Modifying a watched Python file must trigger a live worker reload.
        watched_file.write_text("VALUE = 2\n", encoding="utf-8")
        second_instance = await _wait_healthy(previous_instance_id=first_instance)
        assert second_instance != first_instance

        # Graceful stop must terminate both worker and reload supervisor cleanly.
        stop_msg = await stop_local(paths, timeout=30.0)
        assert "gracefully" in stop_msg.lower()

        return_code = await asyncio.to_thread(proc.wait, 15)
        assert return_code == 0
        assert read_control(paths) is None
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
