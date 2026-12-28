# Custom FastAPI endpoints

Plugins can add HTTP and WebSocket routes declaratively by setting `self.router` or `self.routers` (or declaring `router` / `routers` on the plugin class). Core automatically mounts every plugin router under a managed, versioned namespace:

```text
/api/v1/ext/<plugin_id>/...
```

Use `self.create_router(...)` (from `PluginBase` / `PluginContext`) to create relative routers and `self.api_prefix` to reference your plugin's mounted base path in UI actions or links. Give routes unique `operation_id` values so clients can discover them through `/api/v1/openapi.json`, and define Pydantic input and output models for your own data.

Use the authentication dependencies exported by `bedrock_server_manager`:
`get_current_user` for authenticated users and `require_permissions` for
permission-scoped routes. Import these directly; an import failure must not
silently remove authentication.

```python
from fastapi import Security
from pydantic import BaseModel, ConfigDict
from bedrock_server_manager import (
    PluginBase,
    app_event,
    require_permissions,
)

class PluginInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    plugin_name: str
    message: str

class MyWebPlugin(PluginBase):
    version = "4.0.0"
    plugin_api_version = ">=1.0,<2.0"
    http_permissions = [
        ("view", "View plugin status", ["user", "moderator", "admin"]),
    ]

    @app_event("on_load")
    async def on_load(self, **kwargs):
        self.router = self.create_router(
            tags=["My Web Plugin"],
        )

        @self.router.get(
            "/info",
            operation_id="my_web_plugin_info",
            response_model=PluginInfo,
            dependencies=[
                Security(require_permissions, scopes=[f"plugin:{self._plugin_id}:view"])
            ],
        )
        async def info():
            return PluginInfo(plugin_name=self.name, message="API is active.")
```

Enable the plugin to register its routes in the running web server. The example
adds `GET /api/v1/ext/my_web_plugin/info` (`self.api_prefix + "/info"`). It also
appears in `/api/v1/openapi.json` and `/docs`.

## Route prefix rules and migrating legacy routers

- **Relative paths only:** Plugin routers must omit core prefixes (`/api`, `/auth`, `/audit-log`, `/ws`, `/docs`, `/app`, `/static`, `/themes`, `/image`) as well as path traversal (`..`), double slashes (`//`), backslashes, query/fragment characters, and control characters.
- **Migrating pre-v1 plugins (4.2.x transitional support):** During the `4.2.x` cycle, legacy plugins that **omit** `plugin_api_version` and register a non-colliding `APIRouter(prefix="/api/<slug>")` are temporarily normalized at load time: core logs a single deprecation warning, strips `/api/<slug>` to mount the routes under `/api/v1/ext/<plugin_id>/...` (or `/api/v1/ext/<plugin_id>/<slug>/...` when a single plugin declares multiple distinct `/api/<slug>` namespaces), and registers deprecated `/api/<slug>` runtime aliases emitting RFC 9745 `Deprecation` and `Link` headers. Legacy routers attempting to claim core-owned prefixes (`/api/auth`, `/api/servers`, `/api/plugins`, etc.) or unsafe/traversal paths are still rejected, and plugins that explicitly declare `plugin_api_version` must use relative routers immediately. Update plugins before `4.3.0` to:
  1. Declare `plugin_api_version = ">=1.0,<2.0"` on the `PluginBase` subclass.
  2. Replace `APIRouter(prefix="/api/...")` with `self.create_router(tags=[...])` (or an optional relative sub-prefix such as `prefix="/admin"`).
  3. Replace hardcoded `"/api/..."` action URLs in Native JSON UI responses with `f"{self.api_prefix}/..."`.
- **Future HTTP versions:** The HTTP version registry owns the extension mount prefixes (`ApiVersionSpec.plugin_ext_prefix` / `mount_plugin_extensions`). When additional HTTP API versions are mounted, core automatically binds relative plugin routers under every enabled version's extension prefix while keeping `self.api_prefix` and Native JSON UI discovery pointed at the primary (latest) API version.

Declare custom HTTP permissions with `http_permissions` on the plugin class or instance, using 3- or 4-tuples `(permission, description, roles[, server_scoped])` or dictionaries `{"permission": ..., "description": ..., "roles": [...], "server_scoped": bool}`. Omitting the `plugin:` prefix automatically prefixes `plugin:<plugin_name>:`. Permission names must match `^plugin:[A-Za-z0-9_.-]+:[a-z][a-z0-9_-]*(?::[a-z][a-z0-9_-]*)*$`, `roles` must be a non-empty list drawn from `"user"`, `"moderator"`, and `"admin"`, and `server_scoped=True` marks the permission as eligible for per-server access grants.

## Static asset mounts (`static_mounts`)

Declare static asset directories with `static_mounts = [(mount_prefix, local_dir_path, route_name)]`. BSM validates each mount before exposing it over HTTP:

- **`mount_prefix`:** Must start with `/<plugin_name>` or `/plugins/<plugin_name>` and cannot contain `..` path segments, `\`, `?`, `#`, spaces, or control characters.
- **Allowed directory roots (`local_dir_path`):** Static mounts may **only** serve directories located inside one of these three roots:
  1. `<plugin_dir>/<plugin_name>/...` — requires your plugin to be structured as a **package directory** (`<data_dir>/plugins/<plugin_name>/__init__.py`) so `Path(__file__).parent / "static"` resolves inside `<plugin_dir>/<plugin_name>/static`. A single-file plugin (`<data_dir>/plugins/my_plugin.py`) cannot mount `Path(__file__).parent / "static"` because that points outside `<plugin_dir>/<plugin_name>/`.
  2. `<config_dir>/plugins/<plugin_name>/...` — your plugin's private data directory (resolved via `await self.api.runtime.get_plugin_data_path(..., scope="private")`).
  3. `<config_dir>/plugins/public/...` — the shared public plugin data directory (resolved via `await self.api.runtime.get_plugin_data_path(..., scope="public")`).
- **No symlinks:** Symbolic links anywhere in the mounted directory chain are rejected.

Use `self.api` inside route closures for supported server operations. Do not
reach into application context or database sessions.

For a page rendered by the web UI, tag its route `plugin-json-ui` and return the
JSON component schema described in [Native JSON UI](native_json_ui.md). Apply
authentication to UI routes too.

## Router resources

Use an async router lifespan for resources that belong to your endpoints. BSM
enters the lifespan when the web application starts, or when the plugin is
loaded into a running application. Unloading or reloading the plugin closes its
router resources. If startup fails, already opened router resources are closed
and the plugin is not activated.

Keep resources on the plugin instance or in endpoint closures so they are
available after a live reload:

```python
from contextlib import asynccontextmanager
from bedrock_server_manager import PluginBase, app_event

class MyResourcePlugin(PluginBase):
    version = "4.0.0"
    plugin_api_version = ">=1.0,<2.0"

    @app_event("on_load")
    async def on_load(self, **kwargs):
        @asynccontextmanager
        async def lifespan(app):
            self.client = await open_client()
            try:
                yield
            finally:
                await self.client.close()

        self.router = self.create_router(lifespan=lifespan)
        # Define authenticated endpoints that use self.client here.
```

Replace `open_client()` with your resource's initialization function. Lifespan
startup and cleanup run in the same task on the web application's event loop,
so task groups and cancellation scopes can remain open across the lifespan.
Keep lifespan callbacks focused on resource setup and cleanup; recursively
loading, unloading, or reloading plugins from them raises an error.
