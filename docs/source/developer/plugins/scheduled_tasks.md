# Scheduled tasks in plugins

Plugins can register custom scheduled tasks and custom target resource adapters in BSM's unified multi-target scheduler so administrators can schedule them on the **Scheduler** page or via `bsm-cli scheduler`.

## Choose the right execution model

BSM provides four distinct ways for plugins to run asynchronous or periodic work. Pick the mechanism that matches who configures the schedule and how long the work runs:

| Mechanism | Configured by | Scope | When to use |
|---|---|---|---|
| `@scheduled_task` | Administrator (Scheduler UI / CLI) | Targetless, multi-server, composite, or custom resources on calendar schedules | Custom plugin logic that administrators schedule at specific wall-clock times with parallel/sequential/staggered fan-out |
| `scheduled_apis` / `register_api_task` | Administrator (Scheduler UI / CLI) | Auto-detected `ServerTargetModel` or targetless on calendar schedules | Exposing an existing `@api_method` in the scheduler with auto-derived option schemas |
| `@task_loop(interval=...)` | Plugin author (code / plugin settings) | Plugin-wide fixed interval | Continuous background polling or housekeeping that runs automatically whenever the plugin is enabled (see [Background tasks](task_manager.md#using-task_loop-for-periodic-tasks)) |
| `self.api.runtime.run_task(...)` | Triggered on demand (HTTP route / event) | One-off managed background task | Long-running user-initiated operations that return a `task_id` for progress tracking (see [Background tasks](task_manager.md)) |

## Declare custom scheduled tasks with `@scheduled_task`

Decorate an `async` method on your `PluginBase` subclass with `@scheduled_task`. Tasks default to targetless (`target_model=None`) unless you supply a `target_model` (such as `ServerTargetModel`, `PlayerTargetModel`, `ServerPlayerTargetModel`, or your own `TargetModel` subclass):

```python
from pydantic import BaseModel, ConfigDict, Field
from bedrock_server_manager import (
    PluginBase,
    ServerTargetModel,
    scheduled_task,
)
from bedrock_server_manager.models import SendCommandRequest


class AnnounceOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    message: str = Field(
        default="Scheduled maintenance starting soon!",
        min_length=1,
        max_length=200,
        description="Message broadcast to players in-game.",
    )
    repeat_count: int = Field(
        default=1,
        ge=1,
        le=5,
        description="Number of times to broadcast the message.",
    )


class MaintenancePlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"
    permissions = ["servers:command"]

    @scheduled_task(
        "announce",
        target_model=ServerTargetModel,
        options_model=AnnounceOptions,
        timeout_seconds=120,
        requires_server_lock=False,
    )
    async def announce_maintenance(
        self,
        *,
        target: str,
        options: dict,
        execution_context: dict,
    ):
        """Broadcast a scheduled announcement to each targeted running server."""
        self.logger.info(
            "Running announcement for %s (group=%s, attempt=%s)",
            target,
            execution_context["group_id"],
            execution_context["attempt"],
        )
        validated = AnnounceOptions.model_validate(options)
        for _ in range(validated.repeat_count):
            await self.api.server.send_command(
                SendCommandRequest(
                    server_name=target, command=f"say {validated.message}"
                )
            )
```

The scheduler validates options against `options_model` and passes the resulting JSON-compatible dictionary to the handler. Reconstruct the model in the handler if attribute access is preferred.

### Target models, fan-out, and handler signatures

- **Targetless tasks (`target_model=None`, default):** No target selector is shown in the UI or required in `ScheduledTask.targets`. The handler runs once per scheduled occurrence and receives `options` (and optionally `execution_context`).
- **Built-in target models:** Import `ServerTargetModel`, `PlayerTargetModel`, `ServerPlayerTargetModel`, `MarketplaceSourceTargetModel`, or `BackupDestinationTargetModel` directly from `bedrock_server_manager`.
- **Fan-out (`fan_out=True`, default):** Each selected target (or Cartesian pair for composite models such as `ServerPlayerTargetModel`) runs as an isolated `target_execution` with its own status, lease, retry budget, and error tracking. Handlers receive `target` (a single server string for `ServerTargetModel`, or a unit dict such as `{"servers": "srv1", "players": "Steve"}` for composite models). Legacy handlers declaring `server_name: str` continue to receive the resolved server name automatically.
- **Batch mode (`fan_out=False`):** The handler runs once per occurrence and receives the full validated `targets` dictionary via the `targets` parameter.
- **Execution modes (`execution_modes`):** Restrict supported modes (default `("parallel", "sequential", "staggered")` for fan-out tasks, or `("parallel",)` for targetless/batch tasks).

### Register custom target adapters with `@target_adapter`

Target enumeration and resolution have a 30-second deadline. Synchronous plugin adapters run in a worker thread; prefer async adapters for event-loop operations. If a worker cannot be cancelled, its plugin remains owned until the worker exits.

Plugins can expose custom resource pickers to the Web UI and CLI by decorating an enumerator method with `@target_adapter` and referencing it in a `TargetModel` via `resource_ids_field`:

```python
from bedrock_server_manager import (
    PluginBase,
    TargetModel,
    TargetOption,
    resource_ids_field,
    scheduled_task,
    target_adapter,
)


class WebhookTargets(TargetModel):
    webhooks: list[str] = resource_ids_field(
        "webhook_plugin:webhooks",
        title="Webhooks",
        description="Explicit list of webhook endpoints to notify.",
    )


class WebhookPlugin(PluginBase):
    version = "1.0.0"

    @target_adapter("webhooks", label="Webhooks")
    async def list_webhooks(self) -> list[TargetOption]:
        return [TargetOption(id="ops", label="Ops Channel")]

    @scheduled_task("notify", target_model=WebhookTargets)
    async def notify_webhooks(self, *, target: dict, options: dict):
        self.logger.info("Notifying webhook %s", target["webhooks"])
```

The resource type is automatically prefixed with `<plugin_name>:` when omitted, exposed at `GET /api/v1/scheduler/targets/<resource_type>`, and cleaned up automatically when the plugin unloads.

### Automatic inference and naming

When `PluginManager` loads your plugin, `@scheduled_task` automatically resolves metadata from the method signature:

- **Task name (`<plugin_name>:<task>`):** Passing `@scheduled_task("announce")` in `maintenance_plugin` registers `maintenance_plugin:announce`. Calling `@scheduled_task()` defaults to `<plugin_name>:<method_name>`.
- **Options schema (`options_model`):** If omitted, BSM inspects the `options` parameter annotation for a `pydantic.BaseModel` subclass.
- **Execution context (`with_context`):** Including `execution_context` in the signature enables `with_context=True` automatically.
- **Description:** If omitted, the method's stripped docstring is published in the scheduler's task catalog.

## Expose existing APIs with `scheduled_apis`

Declare `scheduled_apis` on your `PluginBase` subclass or call `self.api.runtime.register_api_task(...)` during `on_load`:

```python
from bedrock_server_manager import PluginBase


class CustomBackupPlugin(PluginBase):
    version = "1.0.0"
    permissions = ["worlds:manage", "players:manage"]

    scheduled_apis = [
        {
            "name": "export_world",
            "api_method": "world.export_world",
            "description": "Export the server world through CustomBackupPlugin.",
            "default_options": {},
            "timeout_seconds": 600,
            "requires_server_lock": True,
        },
        ("scan_players", "player.scan_and_update_player_db"),
    ]
```

If `target_model` is omitted for `register_api_task`, BSM automatically selects `ServerTargetModel` when the target API request model includes `server_name`, and `None` otherwise.

## Execution context, locking, and timeouts

When `execution_context` is accepted (or `with_context=True`), the handler receives:

| Key | Type | Meaning |
|---|---|---|
| `slot` | `str` | Canonical UTC slot identifier for calendar runs (or `manual:...` for **Run now**) |
| `group_id` | `str` | Parent execution group identifier |
| `execution_id` | `str` | Unique child target execution identifier |
| `target_key` | `str` | Deterministic key identifying this target unit (e.g. `servers:survival` or `global`) |
| `idempotency_key` | `str` | Stable key combining `slot` and `target_key` across retries of the same target |
| `attempt` | `int` | 1-based attempt number for this target |
| `retry_count` | `int` | Number of manual group retries applied to this target |
| `correlation_id` | `str \| None` | Correlation ID for structured logs and operation tracking |

Scheduled execution is **at-least-once** across process crashes. Use `execution_context["idempotency_key"]` to avoid repeating external side effects.

## Inspect schedules from a plugin

Plugins declaring `permissions = ["scheduler:read"]` can read schedules, execution groups, and target adapter choices through `self.api.scheduler`:

- `self.api.scheduler.list_schedules`
- `self.api.scheduler.list_schedule_groups`
- `self.api.scheduler.get_execution_group`
- `self.api.scheduler.list_scheduler_targets`

Administrative mutations (`save_schedule`, `delete_schedule`, `control_schedule`, `retry_execution_group`) are administrator-only (`expose_to_plugins=False`). See [Scheduler plugin APIs](../../plugins/api/scheduler.md) for the full request/response contracts.
