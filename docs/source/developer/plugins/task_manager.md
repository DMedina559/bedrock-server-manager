# Background tasks

Await server start, stop, and restart directly. Use a background task when a
long operation, such as a backup or download, should continue after an HTTP
request returns. Async functions run on the event loop; synchronous functions
run in a worker thread. Use asynchronous I/O or move blocking work to a thread.

## Submitting a task

Use `self.api.runtime.run_task`. It returns a task ID. Supply the authenticated
user's username so polling and WebSocket updates belong to that user.

Tasks submitted through your plugin API belong to that plugin. Unload and
reload cancel and drain these tasks and periodic loops before `on_unload` and
router resource cleanup. New submissions are rejected during unload. A task
cannot unload its own plugin; request lifecycle changes from an endpoint or
another caller after the task finishes.

```python
import asyncio
from fastapi import Security
from bedrock_server_manager import (
    PluginBase,
    TaskAcceptedResponse,
    UserResponse,
    app_event,
    require_permissions,
)

class MyTaskPlugin(PluginBase):
    version = "4.0.0"
    plugin_api_version = ">=1.0,<2.0"
    http_permissions = [
        ("collect", "Run collection task", ["admin"]),
    ]

    async def collect(self):
        await asyncio.sleep(5)
        return {"message": "Collection finished."}

    @app_event("on_load")
    async def on_load(self, **kwargs):
        self.router = self.create_router(tags=["My Task Plugin"])

        @self.router.post(
            "/collect",
            operation_id="my_task_plugin_collect",
            response_model=TaskAcceptedResponse,
        )
        async def collect(
            current_user: UserResponse = Security(
                require_permissions, scopes=["plugin:my_task_plugin:collect"]
            ),
        ):
            task_id = await self.api.runtime.run_task(
                self.collect, username=current_user.username
            )
            return TaskAcceptedResponse(task_id=task_id, message="Collection queued.")
```

Return JSON data or a serializable Pydantic model from your function. Errors are
logged and exposed as a safe structured error, without raw exception details.

## Tracking a task

Task status is `queued`, `running`, `completed`, `failed`, `cancelling`, or `cancelled`.
Polling and WebSocket updates use the same task snapshot:

```json
{
    "id": "task-id",
    "status": "completed",
    "message": "Task completed.",
    "result": {"message": "Collection finished."},
    "error": null,
    "epoch": "7a8b9c0d-...",
    "revision": 42
}
```

Updates are sent to the owner on `task:{task_id}`. A completed API operation can
still have `status="skipped"` in its result; inspect the operation result as well
as the task status. A cancellation request sets `cancelling` until execution
finishes. Synchronous functions cannot be forcibly stopped; the manager waits
for their worker before reporting `cancelled` or completing shutdown.

For cooperative cancellation, declare a `cancellation_event` parameter. The
manager supplies a `threading.Event` and sets it when cancellation is requested:

```python
from threading import Event

def collect(cancellation_event: Event):
    while not cancellation_event.wait(1):
        # Perform one bounded unit of work.
        pass
```

Use timeouts for blocking I/O so your function can check the event regularly.

## Reporting progress

Core operations publish descriptive stages to their current managed task.
Nested pre-start backups use the same task context as the start request;
manual backups publish the same capture stages. Downloads report their own
transfer percentage in the stage message. Operations with no measurable total
remain indeterminate.

Plugin tasks can call `await self.api.runtime.report_task_stage("Checking files")`
to publish a short description (1 to 240 characters). Stage messages are visible
to the task owner: never include credentials, raw exceptions, or request bodies.

Call `await self.api.runtime.report_task_progress(percent)` with a
finite percentage from 0 to 100. Updates are owner checked, store
`progress_percent` in task diagnostics metadata, bump the snapshot's `revision`,
and notify polling/WebSocket consumers. Use `report_task_stage(...)` when you
also want to update the human-readable `message` text (including any formatted
percentage). Only report a percentage when its meaning is
known. Successful completion sets a previously reported percentage to 100;
failed and cancelled tasks retain their last reported value.

These updates preserve the existing task response schema. Internal periodic
services remain lifecycle-owned services, rather than creating user task IDs
on every poll.

## Using `@task_loop` for Periodic Tasks

If you need a task to run continuously in the background on a fixed interval (e.g., polling an external API, performing cleanups), you don't need to manually interact with the `TaskManager`.

Instead, use the `@task_loop(interval)` decorator provided by the plugin system. The `PluginManager` will automatically schedule these methods as background tasks when your plugin is loaded and cancel them when it is unloaded. (For administrator-configured per-server calendar tasks, use `@scheduled_task` or `scheduled_apis` instead; see [Scheduled tasks in plugins](scheduled_tasks.md).)

- **Minimum interval:** `interval` is clamped to a minimum of `0.1` seconds (`max(0.1, float(interval))`).
- **Automatic failure backoff:** If a `@task_loop` iteration raises an unhandled exception, `PluginManager` logs the error and applies exponential backoff (`min(interval * (2 ** min(failures, 6)), 300.0)`, up to 5 minutes) so a failing loop cannot spin at 100% CPU. A successful iteration resets the failure counter to `0`.

Both synchronous and asynchronous methods are supported.

```python
import asyncio
import time
from bedrock_server_manager import PluginBase, task_loop

class MyPollingPlugin(PluginBase):
    version = "1.0.0"

    # Async example
    @task_loop(interval=300) # Runs every 5 minutes (300 seconds)
    async def poll_remote_service_async(self):
        self.logger.info("Polling remote service asynchronously...")
        # Simulate an I/O bound request safely without blocking the event loop
        await asyncio.sleep(2)
        self.logger.info("Async polling complete.")

    # Sync example
    @task_loop(interval=60) # Runs every 1 minute
    def clean_up_local_files_sync(self):
        self.logger.info("Cleaning up files synchronously...")
        # The Plugin Manager automatically runs this in a thread pool
        # so time.sleep won't freeze the main app loop.
        time.sleep(1)
        self.logger.info("Sync cleanup complete.")
```
