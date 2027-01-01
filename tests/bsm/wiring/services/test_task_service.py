import asyncio
import json

import pytest_asyncio

from bedrock_server_manager.services.tasks.task_service import TaskManager


@pytest_asyncio.fixture
async def task_manager(app_context):
    manager = TaskManager(connection_manager=app_context.connection_manager)
    try:
        yield manager
    finally:
        for future in list(manager.futures.values()):
            if not future.done():
                future.cancel()
        async with asyncio.timeout(5):
            await manager.shutdown()


async def finish_task(manager, task_id):
    async with asyncio.timeout(5):
        future = manager.futures.get(task_id)
        if future is not None:
            await asyncio.gather(future, return_exceptions=True)
        await asyncio.sleep(0)
        while manager._background_tasks:
            updates = list(manager._background_tasks)
            await asyncio.gather(*updates)
            manager._background_tasks.difference_update(updates)
        snapshot = await manager.get_task(task_id)
        assert snapshot.status in {"completed", "failed", "cancelled"}
        return snapshot


async def test_run_task_websocket_notification_user_specific(
    app_context, subscribed_socket, test_admin_user
):
    async with subscribed_socket() as socket:
        task_id = await app_context.task_manager.run_task(
            lambda: True, username=test_admin_user.username
        )
        async with asyncio.timeout(5):
            while True:
                message = json.loads(await socket.recv())
                if (
                    message.get("topic") == f"task:{task_id}"
                    and message["data"]["status"] == "completed"
                ):
                    break
        assert message["type"] == "task_update"
        assert message["data"]["result"] is True
        assert "username" not in message["data"]


async def test_task_socket_and_http_use_identical_revisions(
    task_manager, subscribed_socket, test_admin_user
):
    finish = asyncio.Event()

    async def target():
        await finish.wait()
        return "done"

    async with subscribed_socket() as socket:
        task_id = await task_manager.run_task(target, test_admin_user.username)
        try:
            async with asyncio.timeout(5):
                message = json.loads(await socket.recv())
            snapshot = await task_manager.get_task(task_id)
            assert message["data"] == snapshot.model_dump(mode="json")
            assert snapshot.revision > 0
            assert snapshot.epoch
            finish.set()
            completed = await finish_task(task_manager, task_id)
            async with asyncio.timeout(5):
                message = json.loads(await socket.recv())
            assert message["data"] == completed.model_dump(mode="json")
            assert completed.revision > snapshot.revision
        finally:
            finish.set()
