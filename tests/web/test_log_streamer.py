import asyncio
import json
from pathlib import Path

import pytest

from bedrock_server_manager.foundation.concurrency import run_in_thread
from bedrock_server_manager.foundation.io import _replace_file


@pytest.fixture(autouse=True)
def fast_log_poll(app_context):
    app_context.log_streamer.poll_interval = 0.05


async def receive_log(socket, topic):
    async with asyncio.timeout(5):
        while True:
            message = json.loads(await socket.recv())
            if message.get("type") == "log_update" and message.get("topic") == topic:
                return message["data"]


async def test_log_streamer_start_stop(app_context):
    streamer = app_context.log_streamer
    assert not streamer.running
    streamer.start()
    task = streamer._task
    streamer.start()
    assert streamer._task is task
    await streamer.shutdown()
    assert task.done()
    assert not streamer.running
    assert streamer._task is None


@pytest.mark.parametrize("server_log", [False, True])
async def test_log_streamer_delivers_real_file_updates(
    app_context, real_bedrock_server, subscribed_socket, server_log
):
    streamer = app_context.log_streamer
    if server_log:
        topic = f"server_log:{real_bedrock_server.server_name}"
        await real_bedrock_server.start()
        run = real_bedrock_server.process.run
        await asyncio.wait_for(run.ready_event.wait(), 5)
        async with subscribed_socket(topic) as socket:
            await real_bedrock_server.send_command("say PIPE_CONSOLE_TEST")
            async with asyncio.timeout(5):
                while "PIPE_CONSOLE_TEST" not in await receive_log(socket, topic):
                    pass
            assert run.persisted_offset > 0
        return
    else:
        topic = "app_log"
        path = Path(app_context.log_dir) / "bedrock_server_manager.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("initial line\n", newline="")
    async with subscribed_socket(topic) as socket:
        assert await receive_log(socket, topic) == "initial line\n"
        with path.open("a", encoding="utf-8", newline="") as output:
            output.write("appended line\n")
        assert await receive_log(socket, topic) == "appended line\n"
        assert streamer.file_positions[(topic, str(path))] == path.stat().st_size


async def test_log_streamer_delivers_truncated_file(app_context, subscribed_socket):
    path = Path(app_context.log_dir) / "bedrock_server_manager.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("old data\n" * 100, newline="")
    async with subscribed_socket("app_log") as socket:
        assert await receive_log(socket, "app_log") == path.read_text()
        path.write_text("new start\n", newline="")
        assert await receive_log(socket, "app_log") == "new start\n"
        assert (
            app_context.log_streamer.file_positions[("app_log", str(path))]
            == path.stat().st_size
        )


async def test_both_application_aliases_receive_updates(app_context, subscribed_socket):
    path = Path(app_context.log_dir) / "bedrock_server_manager.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("initial\n", newline="")
    async with subscribed_socket("app_log", "app_logs") as socket:
        messages = {}
        async with asyncio.timeout(5):
            while len(messages) < 2:
                message = json.loads(await socket.recv())
                if message.get("type") == "log_update":
                    messages[message["topic"]] = message["data"]
        assert messages == {"app_log": "initial\n", "app_logs": "initial\n"}
        replacement = path.with_suffix(".replacement")
        replacement.write_text("replacement with more content\n", newline="")
        await run_in_thread(_replace_file, str(replacement), str(path))
        messages = {}
        async with asyncio.timeout(5):
            while len(messages) < 2:
                message = json.loads(await socket.recv())
                if message.get("type") == "log_update":
                    messages[message["topic"]] = message["data"]
        assert set(messages.values()) == {"replacement with more content\n"}


@pytest.mark.parametrize("server_log,newline", [(False, "\n"), (True, "\r\n")])
async def test_history_pages_reconstruct_entire_utf8_file(
    app_context, admin_auth_client, real_bedrock_server, server_log, newline
):
    if server_log:
        path = Path(real_bedrock_server.paths.server_log_path)
        topic = f"server_log:{real_bedrock_server.server_name}"
    else:
        path = Path(app_context.log_dir) / "bedrock_server_manager.log"
        topic = "app_log"
    path.parent.mkdir(parents=True, exist_ok=True)
    original = (f"世界 🌍 log entry{newline}{newline}" * 12000) + "partial final line"
    path.write_text(original, encoding="utf-8", newline="")
    pages = []
    params = {"topic": topic}
    while True:
        response = await admin_auth_client.get("/api/v1/logs/history", params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["end"] - page["start"] <= 64 * 1024
        pages.insert(0, page["data"])
        if not page["has_more"]:
            break
        params.update(before=page["start"], file_id=page["file_id"])
    assert "".join(pages) == original
    assert not app_context.log_streamer.file_positions
    replacement = path.with_suffix(".replacement")
    replacement.write_text("new file\n")
    await run_in_thread(_replace_file, str(replacement), str(path))
    response = await admin_auth_client.get("/api/v1/logs/history", params=params)
    assert response.status_code == 409


async def test_history_authorization_and_topic_validation(
    admin_auth_client, auth_client, unauth_client, app_context
):
    assert (
        await unauth_client.get("/api/v1/logs/history", params={"topic": "app_log"})
    ).status_code == 401
    assert (
        await auth_client.get("/api/v1/logs/history", params={"topic": "app_log"})
    ).status_code == 403
    assert (
        await admin_auth_client.get(
            "/api/v1/logs/history", params={"topic": "../../secret"}
        )
    ).status_code == 400
    assert (
        await admin_auth_client.get(
            "/api/v1/logs/history", params={"topic": "app_log", "before": -1}
        )
    ).status_code == 422
    for topic, status in (
        ("server_log:../../private", 400),
        ("server_log:missing", 404),
    ):
        response = await admin_auth_client.get(
            "/api/v1/logs/history", params={"topic": topic}
        )
        assert response.status_code == status
    assert "missing" not in app_context._servers


async def test_history_and_live_stream_join_without_gaps(
    app_context, subscribed_socket
):
    path = Path(app_context.log_dir) / "bedrock_server_manager.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    original = "世界 entry\n" * 2000
    path.write_text(original, encoding="utf-8", newline="")
    async with subscribed_socket("app_log") as socket:
        async with asyncio.timeout(5):
            while True:
                frame = json.loads(await socket.recv())
                if frame.get("type") == "log_update":
                    break
        history = await app_context.log_streamer.read_history(
            "app_log", frame["start"], frame["file_id"]
        )
        assert history.data + frame["data"] == original
        with path.open("ab") as output:
            output.write(b"\xf0\x9f")
        await asyncio.sleep(0.12)
        with path.open("ab") as output:
            output.write(b"\x8c\x8d\n")
        assert await receive_log(socket, "app_log") == "🌍\n"


async def test_completed_run_keeps_final_output_available(real_bedrock_server):
    from unittest.mock import AsyncMock, Mock

    from bedrock_server_manager.web.realtime.log_streamer import LogStreamer

    server = real_bedrock_server
    await server.start()
    run = server.process.run
    await asyncio.wait_for(run.ready_event.wait(), 5)
    await server.send_command("say FINAL_JOURNAL_MARKER")
    await server.stop()
    assert server.process.run is None
    assert server.process.console_run is run
    manager = Mock()
    manager.broadcast_to_topic = AsyncMock()
    streamer = LogStreamer(manager, "", lambda _: server)
    await streamer._process_owned(
        f"server_log:{server.server_name}", server.process.console_run
    )
    messages = [call.args[1] for call in manager.broadcast_to_topic.await_args_list]
    assert "FINAL_JOURNAL_MARKER" in "".join(message["data"] for message in messages)
    assert all(
        message["generation"] == run.generation and not message["live"]
        for message in messages
    )


async def test_quick_restart_delivers_old_final_journal_before_new_run(
    real_bedrock_server,
):
    from unittest.mock import AsyncMock, Mock

    from bedrock_server_manager.web.realtime.log_streamer import LogStreamer

    server = real_bedrock_server
    await server.start()
    old = server.process.run
    await asyncio.wait_for(old.ready_event.wait(), 5)
    await server.send_command("say BEFORE_RESTART_MARKER")
    await server.stop()
    await server.start()
    new = server.process.run
    await asyncio.wait_for(new.ready_event.wait(), 5)
    assert server.process.console_runs == (old, new)
    manager = Mock()
    manager.broadcast_to_topic = AsyncMock()
    streamer = LogStreamer(manager, "", lambda _: server)
    await streamer._process_runs(
        f"server_log:{server.server_name}", server.process.console_runs
    )
    messages = [call.args[1] for call in manager.broadcast_to_topic.await_args_list]
    old_messages = [
        message for message in messages if message["generation"] == old.generation
    ]
    assert "BEFORE_RESTART_MARKER" in "".join(
        message["data"] for message in old_messages
    )
    generations = [message["generation"] for message in messages]
    assert generations.index(new.generation) > max(
        i for i, generation in enumerate(generations) if generation == old.generation
    )
