import os
from pathlib import Path
from types import SimpleNamespace

from bedrock_server_manager.cli.logs import logs


def test_logs_cli_list_and_view(runner, app_context, real_bedrock_server, monkeypatch):
    log_dir = Path(app_context.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    app_log = log_dir / "bedrock_server_manager_20261101_120000_000000_4242_abc.log"
    app_log.write_text("app line 1\napp line 2\napp line 3\n", encoding="utf-8")

    # Simulate short-lived CLI invocation log with current PID — should be excluded
    cli_log = (
        log_dir / f"bedrock_server_manager_20261101_120500_000000_{os.getpid()}_cli.log"
    )
    cli_log.write_text("cli invocation log\n", encoding="utf-8")

    server_log_dir = Path(real_bedrock_server.paths.server_log_dir)
    server_log_dir.mkdir(parents=True, exist_ok=True)
    s_log = (
        server_log_dir
        / f"{real_bedrock_server.server_name}_20261101_120000_000000_5151_def.log"
    )
    s_log.write_text("server line 1\nserver line 2\n", encoding="utf-8")

    # Without verified running processes, newest non-CLI logs are marked [LATEST]
    list_res = runner.invoke(logs, ["--list"], obj={"app_context": app_context})
    assert list_res.exit_code == 0, list_res.output
    assert app_log.name in list_res.output
    assert cli_log.name not in list_res.output
    assert s_log.name in list_res.output
    assert "[LATEST]" in list_res.output
    assert "[ACTIVE" not in list_res.output

    # With verified running web & server PIDs, matching PID logs are marked [ACTIVE - PID ...]
    async def _fake_web_proc(ctx):
        return SimpleNamespace(pid=4242)

    async def _fake_server_procs(ctx, names):
        return {real_bedrock_server.server_name: SimpleNamespace(pid=5151)}

    monkeypatch.setattr(
        "bedrock_server_manager.cli.logs.get_verified_web_process",
        _fake_web_proc,
    )
    monkeypatch.setattr(
        "bedrock_server_manager.cli.logs.get_verified_server_processes",
        _fake_server_procs,
    )
    active_list_res = runner.invoke(logs, ["--list"], obj={"app_context": app_context})
    assert active_list_res.exit_code == 0, active_list_res.output
    assert "[ACTIVE - PID 4242]" in active_list_res.output
    assert "[ACTIVE - PID 5151]" in active_list_res.output

    app_res = runner.invoke(
        logs, ["--app", "-n", "2"], obj={"app_context": app_context}
    )
    assert app_res.exit_code == 0, app_res.output
    assert "app line 1" not in app_res.output
    assert "app line 2\napp line 3" in app_res.output

    srv_res = runner.invoke(
        logs,
        ["--server", real_bedrock_server.server_name, "-n", "1"],
        obj={"app_context": app_context},
    )
    assert srv_res.exit_code == 0, srv_res.output
    assert "server line 1" not in srv_res.output
    assert "server line 2" in srv_res.output


def test_logs_cli_validation_and_edge_cases(runner, app_context, real_bedrock_server):
    # Mutual exclusion: --app and --server cannot both be specified
    both = runner.invoke(
        logs,
        ["--app", "--server", real_bedrock_server.server_name],
        obj={"app_context": app_context},
    )
    assert both.exit_code != 0
    assert "Cannot specify both --app and --server" in both.output

    # Missing log files for --app and --server
    log_dir = Path(app_context.log_dir)
    for existing in list(log_dir.glob("*.log*")):
        existing.unlink()
    no_app = runner.invoke(logs, ["--app"], obj={"app_context": app_context})
    assert no_app.exit_code != 0
    assert "No application log files found" in no_app.output

    no_srv = runner.invoke(
        logs, ["--server", "missing_srv"], obj={"app_context": app_context}
    )
    assert no_srv.exit_code != 0
    assert "No log files found for server 'missing_srv'" in no_srv.output

    # Missing --file selector
    missing_file = runner.invoke(
        logs, ["--file", "does_not_exist.log"], obj={"app_context": app_context}
    )
    assert missing_file.exit_code != 0
    assert "not found" in missing_file.output

    # Empty file and -n 0 (entire file) via --file selector
    empty_log = log_dir / "empty.log"
    empty_log.write_text("", encoding="utf-8")
    empty_res = runner.invoke(
        logs, ["--file", "empty.log"], obj={"app_context": app_context}
    )
    assert empty_res.exit_code == 0, empty_res.output
    assert "(log file is empty)" in empty_res.output

    full_log = log_dir / "full.log"
    full_log.write_text("line1\nline2\nline3\n", encoding="utf-8")
    full_res = runner.invoke(
        logs, ["--file", str(full_log), "-n", "0"], obj={"app_context": app_context}
    )
    assert full_res.exit_code == 0, full_res.output
    assert "line1\nline2\nline3" in full_res.output

    # Structured --level and --search filtering on application logs
    structured_log = log_dir / "structured.log"
    structured_log.write_text(
        "2026-12-24T12:00:00.000+00:00 - DEBUG - bsm.core - verbose boot\n"
        "2026-12-24T12:00:01.000+00:00 - ERROR - bsm.backup [server=alpha] - backup failed\n"
        "Traceback (most recent call last):\n"
        "RuntimeError: disk full\n"
        "2026-12-24T12:00:02.000+00:00 - INFO - bsm.web - ready\n",
        encoding="utf-8",
    )
    filtered_res = runner.invoke(
        logs,
        ["--file", "structured.log", "--level", "ERROR", "--search", "disk full"],
        obj={"app_context": app_context},
    )
    assert filtered_res.exit_code == 0, filtered_res.output
    assert "backup failed" in filtered_res.output
    assert "RuntimeError: disk full" in filtered_res.output
    assert "verbose boot" not in filtered_res.output
    assert "ready" not in filtered_res.output
