import asyncio
from pathlib import Path

import pytest
from pydantic import ValidationError

from bedrock_server_manager.api.server import (
    delete_server_data,
    get_all_server_settings,
    get_server_setting,
    restart_server,
    send_command,
    server_lifecycle_manager,
    set_server_custom_value,
    set_server_setting,
    set_server_status,
    start_server,
    stop_server,
    update_server_player_stats,
)
from bedrock_server_manager.error import BlockedCommandError, ServerRunningError
from bedrock_server_manager.models import (
    DeleteServerDataRequest,
    GetAllServerSettingsRequest,
    GetBedrockProcessInfoRequest,
    GetServerRunningStatusRequest,
    GetServerSettingRequest,
    InstallNewServerRequest,
    RestartServerRequest,
    SendCommandRequest,
    SetServerCustomValueRequest,
    SetServerSettingRequest,
    SetServerStatusRequest,
    StartServerRequest,
    StopServerRequest,
    UpdateServerPlayerStatsRequest,
)


async def test_server_api_lifecycle_settings_commands_and_deletion(
    app_context, real_bedrock_server
):
    name = real_bedrock_server.server_name
    path = Path(real_bedrock_server.paths.server_dir)

    # Settings persistence
    await set_server_setting(
        SetServerSettingRequest(
            server_name=name, key="settings.autoupdate", value=True
        ),
        app_context=app_context,
    )
    assert (
        await get_server_setting(
            GetServerSettingRequest(server_name=name, key="settings.autoupdate"),
            app_context=app_context,
        )
    ).value is True
    await set_server_custom_value(
        SetServerCustomValueRequest(
            server_name=name, key="integration", value={"value": 42}
        ),
        app_context=app_context,
    )
    result = await get_all_server_settings(
        GetAllServerSettingsRequest(server_name=name), app_context=app_context
    )
    assert result.settings["custom"]["integration"] == {"value": 42}
    await app_context.reload()
    assert await real_bedrock_server.get_autoupdate()

    # Blocked commands rejected (including leading slashes and whitespace bypass attempts)
    for blocked in ("stop", "/stop", "  /stop  ", "stop\t "):
        with pytest.raises(BlockedCommandError):
            await send_command(
                SendCommandRequest(server_name=name, command=blocked),
                app_context=app_context,
            )

    # Status and lifecycle controls
    assert (
        await set_server_status(
            SetServerStatusRequest(server_name=name, status="STOPPED"),
            app_context=app_context,
        )
    ).new_status == "STOPPED"

    assert (
        await start_server(
            StartServerRequest(server_name=name), app_context=app_context
        )
    ).outcome == "started"
    first_pid = real_bedrock_server.process._process.pid
    assert (
        await start_server(
            StartServerRequest(server_name=name), app_context=app_context
        )
    ).outcome == "already_running"
    assert real_bedrock_server.process._process.pid == first_pid

    # Runtime stats and send_command while running
    stats_resp = await update_server_player_stats(
        UpdateServerPlayerStatsRequest(
            server_name=name, player_count=1, players=[{"name": "Steve", "xuid": "123"}]
        ),
        app_context=app_context,
    )
    assert stats_resp.status == "success"
    assert (await real_bedrock_server.get_summary_info()).player_count == 1

    cmd_resp = await send_command(
        SendCommandRequest(server_name=name, command="__DUMMY__ PLAYER_JOIN APIPlayer"),
        app_context=app_context,
    )
    assert cmd_resp.status == "success"

    # Delete without stop preserves running server
    with pytest.raises(ServerRunningError):
        await delete_server_data(
            DeleteServerDataRequest(server_name=name, stop_if_running=False),
            app_context=app_context,
        )
    assert path.exists() and await real_bedrock_server.is_running()

    # Restart and cancelled maintenance
    restart_res = await restart_server(
        RestartServerRequest(server_name=name, send_message=False),
        app_context=app_context,
    )
    assert restart_res.outcome == "restarted"
    assert real_bedrock_server.process._process.pid != first_pid

    with pytest.raises(asyncio.CancelledError):
        async with server_lifecycle_manager(name, True, app_context=app_context):
            assert not await real_bedrock_server.is_running()
            raise asyncio.CancelledError
    assert not await real_bedrock_server.is_running()

    assert (
        await stop_server(StopServerRequest(server_name=name), app_context=app_context)
    ).outcome == "already_stopped"

    # Delete removes actual installation
    del_res = await delete_server_data(
        DeleteServerDataRequest(server_name=name),
        app_context=app_context,
    )
    assert del_res.status == "success" and del_res.server_name == name
    assert not path.exists() and name not in app_context._servers


async def test_process_status_is_separate_from_summary(
    app_context, real_bedrock_server
):
    from bedrock_server_manager.api.server import get_server_process, get_server_summary
    from bedrock_server_manager.models import (
        GetServerProcessRequest,
        GetServerSummaryRequest,
    )

    name = real_bedrock_server.server_name
    await start_server({"server_name": name}, app_context=app_context)
    run = real_bedrock_server.process.run
    await asyncio.wait_for(run.ready_event.wait(), 5)
    starts = [
        item
        for item in app_context.operations.activity().recent
        if item.name == "server.start"
    ]
    assert starts[0].stage == "ready"
    result = await get_server_process(
        GetServerProcessRequest(server_name=name), app_context=app_context
    )
    assert result.process.generation == run.generation
    assert result.process.running and result.process.ready and result.process.owned
    assert result.process.command_available
    assert result.process.output.source == "pipe"
    assert result.process.output.available
    summary = await get_server_summary(
        GetServerSummaryRequest(server_name=name), app_context=app_context
    )
    assert "generation" not in summary.summary.model_dump()
    assert "output_available" not in summary.summary.model_dump()
    assert summary.summary.process_owned is True
    assert summary.summary.command_available is True
    assert summary.summary.unmanaged is False
    await real_bedrock_server.stop()
    stopped = await get_server_process(
        GetServerProcessRequest(server_name=name), app_context=app_context
    )
    assert not stopped.process.running
    assert not stopped.process.command_available
    assert stopped.process.exit.code is not None
    stopped_summary = await get_server_summary(
        GetServerSummaryRequest(server_name=name), app_context=app_context
    )
    assert stopped_summary.summary.process_owned is False
    assert stopped_summary.summary.command_available is False
    assert stopped_summary.summary.unmanaged is False


async def test_summary_flags_unmanaged_running_process(
    app_context, real_bedrock_server
):
    from bedrock_server_manager.api.server import get_server_summary
    from bedrock_server_manager.models import GetServerSummaryRequest

    name = real_bedrock_server.server_name
    real_bedrock_server._runtime_state.update_server_runtime(
        name,
        running=True,
        pid=999999,
        recovered_untracked=True,
        process_owned=False,
        command_available=False,
        players_available=False,
        phase="RUNNING",
    )
    orig_get_status = real_bedrock_server.get_status

    async def _fake_status(*args, **kwargs):
        return "RUNNING"

    real_bedrock_server.get_status = _fake_status
    try:
        summary = await get_server_summary(
            GetServerSummaryRequest(server_name=name), app_context=app_context
        )
    finally:
        real_bedrock_server.get_status = orig_get_status

    assert summary.summary.status == "RUNNING"
    assert summary.summary.process_owned is False
    assert summary.summary.command_available is False
    assert summary.summary.unmanaged is True
    assert summary.summary.players_available is False


@pytest.mark.parametrize(
    "model",
    [
        DeleteServerDataRequest,
        GetBedrockProcessInfoRequest,
        GetServerRunningStatusRequest,
        InstallNewServerRequest,
        StartServerRequest,
        StopServerRequest,
    ],
    ids=lambda model: model.__name__,
)
def test_server_requests_reject_empty_name(model):
    with pytest.raises(ValidationError):
        model(server_name="")


@pytest.mark.parametrize(
    "name", ["../outside", "invalid name"], ids=["traversal", "spaces"]
)
def test_install_rejects_invalid_server_names(name):
    with pytest.raises(ValidationError):
        InstallNewServerRequest(server_name=name)


async def test_plugin_log_wait_is_cancelled_when_owner_deactivates(
    real_bedrock_server, app_context
):
    from bedrock_server_manager.api.server import wait_for_server_log
    from bedrock_server_manager.models import WaitForServerLogRequest

    server = real_bedrock_server
    await server.start()
    owner = "plugin:output-wait-test"
    app_context.events.activate_owner(owner)
    task = asyncio.create_task(
        wait_for_server_log(
            WaitForServerLogRequest(
                server_name=server.server_name, text="never emitted", timeout=10
            ),
            app_context=app_context,
            plugin_name="output-wait-test",
        )
    )
    async with asyncio.timeout(5):
        while not server.process.run._waiters:
            await asyncio.sleep(0)
    app_context.events.deactivate_owner(owner)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not server.process.run._waiters
