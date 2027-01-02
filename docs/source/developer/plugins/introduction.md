# Write a plugin

Plugins extend BSM through `PluginBase`, typed API capabilities and declared events. Start with [typed contracts](contracts.md), then consult the generated [API](../../plugins/plugin_apis.md) and [event](../../plugins/plugin_events.md) references for exact names and payloads.

## Minimal plugin

Save this as `my_plugin.py` in the configured user plugin directory:

```python
from bedrock_server_manager import PluginBase, app_event


class MyPlugin(PluginBase):
    """Log successful server starts."""

    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"
    description = "Log successful server starts."

    @app_event("on_load")
    async def loaded(self, **kwargs):
        self.logger.info("Plugin loaded")

    @app_event("after_server_start")
    async def started(self, server_name, result, **kwargs):
        if result.status == "success":
            self.logger.info("Server %s started", server_name)
```

Discover and enable the plugin through management, then check its load log. Internal identity (`<plugin_name>`) comes from the Python file stem (`my_plugin.py` → `my_plugin`) or package directory name (`my_plugin/__init__.py` → `my_plugin`).

### Discovery and naming rules

- **Required metadata:** Your `PluginBase` subclass must define a valid PEP 440 `version` string (e.g., `"1.0.0"`, parsed via `packaging.version.Version`). Declare `plugin_api_version = ">=1.0,<2.0"` to target Plugin API `1.0` explicitly (plugins omitting `plugin_api_version` fall back to legacy `1.x` compatibility with a deprecation warning; incompatible specifiers are marked `INCOMPATIBLE` and blocked from loading). Put the human-readable description in the class docstring (or `description = "..."`), and optionally define `author`, `dependencies`, and `optional_dependencies`.
- **Allowed plugin names:** Files or directories starting with `_` or `.` are ignored during discovery. The names `public`, `shared`, `private`, and `credentials` are reserved by the plugin file storage system and are never discovered as plugins. If your plugin declares `global_settings_model` or `server_settings_model`, `<plugin_name>` must also be a single safe namespace segment (no `.` or `__`).
- **Package vs. single-file layout:** Single-file plugins (`<data_dir>/plugins/my_plugin.py`) work for most hooks, tasks, and API routes. If your plugin mounts local static web assets via `static_mounts`, use a package directory (`<data_dir>/plugins/my_plugin/__init__.py`) so its assets reside inside `<data_dir>/plugins/my_plugin/...`.
- **Dependencies:** `dependencies` and `optional_dependencies` list other BSM plugin identities (their file/package stems), not PyPI package names. Install third-party Python packages into BSM's Python environment separately.

## Standardized decorators and declarative attributes

Import decorators and `PluginBase` directly from `bedrock_server_manager`. BSM automatically discovers and registers these extensions when your plugin loads, and cleans them up on unload:

| Extension | How to declare | Purpose |
|---|---|---|
| Event listeners | `@app_event("event_name")` | Listen to lifecycle, before/after operation, or custom events |
| Periodic background loops | `@task_loop(interval=60)` | Run an async or sync method repeatedly while the plugin is loaded |
| Scheduled server tasks | `@scheduled_task(...)` | Register an async handler in the server scheduler (`<plugin_name>:<task>`) |
| Scheduled target adapters | `@target_adapter(...)` | Register custom schedulable target types for multi-target schedules |
| Scheduled API tasks | `scheduled_apis = [...]` | Expose existing `@api_method` APIs or dotted API paths in the scheduler |
| Diagnostic providers | `@diagnostic_provider(...)` | Contribute bounded async numeric/boolean telemetry to `plugin:<plugin_name>:<name>` |
| WebSocket data providers | `@data_provider("topic")` | Handle WebSocket `request` messages for `topic` (use `"<plugin_name>:..."` by convention) |
| Player profile providers | `@player_profile_provider(...)` | Contribute titled player-facing stat sections to `GET /api/v1/players/me` |
| FastAPI routes | `self.router = self.create_router(...)` or `routers = [...]` | Mount custom authenticated HTTP/UI routes under `/api/v1/ext/<plugin_id>/...` |
| Static asset mounts | `static_mounts = [(prefix, path, name)]` | Mount static directories under the plugin web namespace |
| Capability permissions | `permissions = ["path:servers", "servers:read", ...]` | Declare required API and filesystem capability scopes |
| HTTP permissions | `http_permissions = [(perm, description, roles[, server_scoped])]` | Register custom `plugin:<plugin_name>:<perm>` HTTP scopes |
| Typed settings & credentials | `settings_model`, `global_settings_model`, `server_settings_model`, `credentials_model` | Validate plugin, global, per-server settings, and protected credentials and generate web forms |
| Scoped plugin files | `self.api.runtime.read_plugin_file` / `write_plugin_file` / `get_plugin_data_path` | Read and write private (`<config_dir>/plugins/<plugin_name>/`), shared (`public`), or OS-protected (`scope="credentials"`) files |

## Diagnostic and WebSocket data providers

### Diagnostic providers (`@diagnostic_provider`)

Decorate an `async def` method with `@diagnostic_provider("name")` (or `@diagnostic_provider()` with parentheses to use the method name) to expose live plugin telemetry in `GET /api/v1/diagnostics` and `GET /api/v1/diagnostics/plugin:<plugin_name>:<name>`.

- Providers **must be asynchronous** (`async def`). Synchronous functions raise a `ValueError` during registration.
- Providers **must return** a `PluginValues(health=..., values={...}, units={...})` instance (plain `dict` returns are rejected) with at most **50 keys**, each key 1–80 characters long. Only booleans, finite numbers (`int`, `float`), and `None` (to represent an unknown/unavailable reading) are accepted in `values`; strings, nested objects, `NaN`, and `Infinity` are rejected so diagnostic snapshots cannot leak secrets or unbounded payloads.
- Provider `health` defaults to `"unknown"`; pass `health="ok"` or `health="degraded"` on `PluginValues` when the provider has health evidence. Optional `units` may use `"count"`, `"seconds"`, `"milliseconds"`, `"bytes"`, or `"percent"`.
- Plugins can also read typed diagnostics through `self.api.diagnostics.get_application_diagnostics({})`, `get_diagnostic_history({})`, and `get_diagnostic_report({})` (requires `diagnostics:read`).

```python
from bedrock_server_manager import PluginBase, diagnostic_provider
from bedrock_server_manager.diagnostics import PluginValues


class MyTelemetryPlugin(PluginBase):
    """Publish bounded plugin health metrics."""

    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"

    @diagnostic_provider("queue_stats")
    async def queue_stats(self) -> PluginValues:
        return PluginValues(
            health="ok",
            values={
                "healthy": True,
                "pending_items": 4,
                "last_latency_ms": 12.5,
            },
            units={
                "pending_items": "count",
                "last_latency_ms": "milliseconds",
            },
        )
```

### WebSocket data providers (`@data_provider`)

Decorate an `async def` or synchronous method with `@data_provider("my_plugin:stats")` to answer client `{"action": "request", "topic": "my_plugin:stats", "data": {...}, "request_id": "req-1"}` frames over `/api/v1/ws`.

- The `topic` string is registered verbatim in the WebSocket connection manager. Prefix custom topics with `<plugin_name>:` (for example, `"my_plugin:stats"`) so they do not collide with core topics or other plugins.
- BSM inspects the handler signature and supplies matching parameters from `topic`, `data` (or `payload`), `client_id`, and `user` (or passes them positionally if none of those names are present). The JSON-serializable return value is sent back to the requesting client as `{"status": "success", "type": "response", "topic": ..., "data": ..., "request_id": ...}` (or `status: "error"` on failure).

```python
from bedrock_server_manager import PluginBase, data_provider


class MyStatsPlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"

    @data_provider("my_stats_plugin:status")
    async def get_status(self, data: dict | None = None, user=None):
        server = (data or {}).get("server_name", "unknown")
        return {"server": server, "healthy": True}
```

### Player profile providers (`@player_profile_provider`)

Decorate an `async def` method on `PluginBase` with `@player_profile_provider("name", title="...")` (or `@player_profile_provider()` to default the name and title from the method name) to contribute a titled section to a linked user's self-service profile (`GET /api/v1/players/me`).

- Providers **must be asynchronous** (`async def`). Synchronous functions raise a `ValueError` during registration.
- Each provider receives the sanitized `MyPlayerInfo` instance for the linked player (`id`, `name`, `xuid`, `is_online`, `online_servers`, public `groups`, etc.) and returns a bounded JSON-serializable `dict[str, JsonValue]` (at most **50 keys**) to render on the player's profile, or `None` / `{}` to omit the section for that player.
- Raw `player.custom` metadata is never exposed on `/api/v1/players/me`. Store plugin data under your plugin's normal namespace via `self.set_player_custom_value(...)` (or your own storage) and explicitly choose what to return from your `@player_profile_provider` method.
- Each provider runs with timeout isolation (`timeout_seconds`, default `5.0`) and error isolation so a slow or failing plugin never breaks `/api/v1/players/me`. Providers are automatically unregistered when the plugin unloads or reloads.

```python
from bedrock_server_manager import PluginBase, player_profile_provider


class EconomyPlugin(PluginBase):
    """Display player-facing economy stats on /my-player."""

    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"
    permissions = ["players:read"]

    @player_profile_provider(
        "economy_stats",
        title="Economy",
        description="Wallet balance and leaderboard standing.",
    )
    async def economy_stats(self, player) -> dict[str, object] | None:
        coins = await self.get_player_custom_value(player.id, "coins", default=0)
        return {
            "Balance": f"{coins:,} coins",
            "Status": "Online" if player.is_online else "Offline",
        }
```

### Capability permissions (`permissions = [...]`)

Declare the capabilities used by your plugin on its `PluginBase` subclass:

```python
class MyPlugin(PluginBase):
    version = "1.0.0"
    permissions = ["servers:command", "backups:prune"]
```

Declarations accept lists, tuples, sets, or frozensets of nonempty scope strings.
`PluginBase.permissions` defaults to `[]`, which grants no scoped capabilities; a
nonempty collection grants only its listed scopes. BSM validates declarations and
snapshots the immutable scope set when a plugin loads. Changing the declaration
while the plugin is running does not change its authority; reload the plugin
to apply declaration changes. Unknown scope names or invalid declaration types
(including `None`) are rejected and prevent that plugin from loading without
interrupting discovery of healthy plugins.

These declarations describe access through BSM's supported plugin APIs. Plugins
execute as trusted, in-process Python code and can import Python modules; install
only trusted plugins. Declaring a capability does not create an HTTP account
permission, and account permissions do not grant plugin capabilities.

| Scope | Purpose |
|---|---|
| `path:servers` | Access Bedrock server installation directories |
| `path:backups` | Access backup archives and snapshot storage |
| `path:content` | Access content import directories (worlds and packs) |
| `path:downloads` | Access cached server download archives |
| `path:themes` | Access custom Web UI themes |
| `health:read` | Check application health and readiness |
| `runtime:metrics` | Read application and host performance metrics |
| `servers:read` | List servers and read their status, settings, and resource usage |
| `servers:inspect` | Inspect server process ownership, readiness, and runtime capabilities |
| `servers:logs` | Wait for matching live Bedrock server output (`server.wait_for_log`) |
| `servers:command` | Send interactive console commands to running servers |
| `servers:lifecycle` | Start, stop, and restart game servers |
| `servers:configure` | Update per-server settings, autostart, and custom server values |
| `servers:install` | Install new servers and update server software binaries |
| `properties:read` | Read server.properties configuration |
| `properties:manage` | Modify server.properties configuration |
| `permissions:read` | Read Minecraft player permission levels |
| `permissions:manage` | Modify Minecraft player operator permissions (permissions.json) |
| `allowlist:read` | Read a server allowlist |
| `allowlist:manage` | Add or remove players from the server allowlist |
| `bans:read` | Read server player bans |
| `bans:manage` | Add or remove server player bans |
| `players:read` | Read the global known-player directory |
| `players:manage` | Add or scan player records in the global player database |
| `worlds:read` | Read server world metadata and active world name |
| `worlds:manage` | Import or export Minecraft server worlds |
| `worlds:reset` | Reset and regenerate server worlds |
| `addons:read` | Read installed server add-ons |
| `addons:manage` | Enable, disable, import, or reorder server addons |
| `content:read` | Read shared world and add-on template libraries |
| `backups:read` | List, inspect, and check stored backup archives and recovery state |
| `backups:create` | Create server backups and snapshots |
| `backups:restore` | Restore server snapshots and recovery data |
| `backups:manage` | Manage, verify, drill, and pin server snapshots |
| `backups:prune` | Prune server backups using configured retention |
| `downloads:prune` | Prune the configured server download cache |
| `settings:read` | Read global application settings |
| `settings:manage` | Write custom global values and this plugin's global settings namespace; core settings mutation and reload remain internal |
| `plugins:read` | Read plugin status and metadata |
| `scheduler:read` | Read global schedules and run history |
| `diagnostics:read` | Inspect runtime diagnostics, installation-wide event history, and global operation activity |
| `websocket:send` | Broadcast and send messages to WebSocket clients |

Pruning requires `backups:prune` or `downloads:prune` respectively.
`backups:manage` covers snapshot verification, recovery drills, and pinning instead.
Plugin download pruning is confined to the configured download cache or a
subdirectory; an explicit path outside that tree, including a symlink resolving
outside it, is rejected. `path:downloads` permits retrieving the configured path
but does not independently permit a prune operation.

The root `paths` setting and `paths.plugins` are permanently restricted.
`api.runtime.server_lifecycle_manager()` requires `servers:lifecycle`, including
when called with positional options. A composite API's documented capability
covers its internal lifecycle work, such as stopping a server during restore.

Direct and scheduled API calls enforce declared capability permissions uniformly.
Plugin-owned `scheduled_apis` and `api.runtime.register_api_task()` jobs run through the owning
plugin's bridge, including when a registered function is supplied as a callable.
Internal APIs cannot be scheduled by plugins.
Custom plugin task callbacks must not request internal `app_context`. Core-owned schedules retain core authority.
API and runtime handles belong to one plugin load generation: retained handles
stop working after unload and remain invalid when the same plugin name reloads.

`websocket:send` covers broadcasting, publishing WebSocket events, and sending
messages to users or clients. Provider removal requires ownership: a plugin can
remove its own provider without a capability, but cannot remove core providers or
another plugin's providers. Registration also rejects replacing a provider owned
by core or another plugin. Registration and provider cleanup use the injected
plugin identifier, not its display name.

#### Public and conditionally scoped APIs

Public methods require no capability declaration. Conditionally scoped methods
check capabilities based on the requested scope or key (own `scope="plugin"`
settings require no capability; `scope="global"` and `scope="server"` check
`settings:*` / `servers:*`, and `settings.get_global_setting` checks `path:*`
for `paths.*` keys and `settings:read` otherwise). Shared custom-value setters
(`settings.set_custom_global_setting` and `server.set_custom_value`) require
`settings:manage` and `servers:configure`, respectively.

| Domain | Methods | Access |
|---|---|---|
| application | `application.get_system_and_app_info` | Public (no capability required) |
| properties | `properties.validate_property_value` | Public (no capability required) |
| plugins | `plugins.get_plugin_setting`, `plugins.set_plugin_setting` | Conditional (`scope="plugin"` unscoped; `global`/`server` require `settings:*` / `servers:*`) |
| settings | `settings.get_global_setting` | Conditional (`path:*` for `paths.*` keys; `settings:read` otherwise) |

Reading and writing the caller's private plugin files or the shared public plugin
directory uses the file scope (`private` or `public`) and requires no `path:*`
declaration. Plugin, global, and server **settings scopes** describe where the
plugin's own settings are stored; they are separate from capability permissions.
When multiple plugins need to share settings without a plugin-name prefix, use
`self.get_custom_setting()` and `self.set_custom_setting()` (which wrap
`settings.set_custom_global_setting` / `server.set_custom_value` under global or
per-server `custom.*`).

## Call typed capabilities

Use domain-scoped namespaces on `self.api` (for example `self.api.server`, `self.api.backup_restore`, `self.api.settings`) with declared request models or supported mappings. Results are Pydantic models; inspect their fields and use `model_dump(mode="json")` when serialization is needed. The bridge supplies caller identity; do not pass a caller plugin name or AppContext.

Use `PluginBase` settings helpers and managed runtime capabilities instead of importing internal servers, database sessions or application context. Narrow capabilities preserve ownership and cleanup boundaries. Await direct operations when their result is needed; see [managed tasks](task_manager.md) for work that belongs in the background.

## Handle events

Use `@app_event` for known events and read the event reference's typed request/result fields. Before-operation hooks can cancel an operation; notifications and observers do not veto it. Avoid recursively invoking the same operation from its own before-hook.

Prefer asynchronous handlers. Supported synchronous handlers run in bounded workers and must cooperate with cancellation; a timeout does not forcibly stop a Python thread. Keep hooks short and move long notification work to the supported queued or managed-task facilities.

For custom declarations, priorities, delivery limits, waits and diagnostics, use the [event guide](custom_events.md). Declare custom events in your plugin's owned namespace rather than emitting another plugin's undeclared events.

## Own and release resources

Declare routes, listeners, scheduled tasks, diagnostic providers, and WebSocket data providers through `PluginBase` attributes and decorators, or use `self.api.events` when dynamic event subscriptions are required. Stop producers and release external resources during unload. Reload can be blocked while an old generation still has outstanding synchronous work.

Additional guides cover [plugin settings](settings.md), [scheduled tasks](scheduled_tasks.md), [FastAPI routes](fastapi_endpoints.md), [background tasks](task_manager.md), and [native JSON UI](native_json_ui.md). Authenticate custom routes explicitly and validate their requests with Pydantic models.
