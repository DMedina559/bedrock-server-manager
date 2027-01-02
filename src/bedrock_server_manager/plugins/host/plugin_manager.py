"""Manage plugin discovery, loading, configuration, lifecycle, and event dispatch.

This module is central to the plugin architecture of the Bedrock Server Manager. The
:class:`.PluginManager` class handles all aspects of plugin interaction.
"""

import asyncio
import copy
import inspect
import logging
import sys
import threading
import time
import types
from contextlib import asynccontextmanager
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    AsyncIterator,
    Callable,
    Dict,
    List,
    Optional,
    Sequence,
    Set,
    Tuple,
    Type,
)

from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.routing import BaseRoute, Route
from starlette.types import Lifespan

from .files import RESERVED_PLUGIN_NAMES

if TYPE_CHECKING:
    from ...config.settings import Settings
    from ...db.storage import Storage
    from ...services.tasks.task_service import TaskManager
    from ...state.app_state import AppState
    from ...web.realtime.websocket_manager import ConnectionManager
    from ..bridge.api_bridge import AppAPI

from ...config.const import DEFAULT_ENABLED_PLUGINS
from ...error import UserInputError
from ...events import EventBus
from ...foundation.concurrency import (
    ReentrantAsyncLock,
    check_cancellation,
    run_in_thread,
)
from ...logging import log_operation_error
from ..bridge.api_bridge import create_app_api
from ..sdk.plugin_base import PluginBase, PluginContext
from ..sdk.scopes import (
    normalize_permissions,
    plugin_permissions,
)
from ..sdk.settings import prune_dropped_fields
from ..sdk.version import (
    PLUGIN_API_VERSION,
    PLUGIN_EXT_API_PREFIX,
    PluginApiCompatibility,
    check_plugin_api_compatibility,
    use_plugin_ext_prefix,
    validate_plugin_version,
)
from .discovery import sort_plugin_dependencies
from .generic_host import GenericPluginLoader
from .lifespan import RouterLifespan
from .protocols import PluginRouteValidator
from .runtime import PluginRuntime, PluginStatus
from .web_extensions import (
    extract_core_api_roots,
    normalize_legacy_plugin_routers,
    plugin_ext_prefix,
    validate_static_mounts,
    validate_web_routers,
)

logger = logging.getLogger(__name__)


class PluginManager:
    """Manage the discovery, loading, configuration, and lifecycle of all plugins."""

    def _register_settings_models(self, name, plugin_class):
        entries = [
            (self.settings_models, "settings_model"),
            (self.global_settings_models, "global_settings_model"),
            (self.server_settings_models, "server_settings_model"),
            (self.credentials_models, "credentials_model"),
        ]
        try:
            if (
                getattr(plugin_class, "global_settings_model", None)
                or getattr(plugin_class, "server_settings_model", None)
            ) and ("." in name or "__" in name or name.startswith("_")):
                raise ValueError(
                    "Scoped plugin settings require a single safe namespace segment"
                )
            for registry, attribute in entries:
                model = getattr(plugin_class, attribute, None)
                if model is not None:
                    if not isinstance(model, type) or not issubclass(model, BaseModel):
                        raise TypeError(
                            "Settings models must be Pydantic model classes"
                        )
                    if attribute == "credentials_model":
                        from ...credentials.plugins import validate_credentials_model

                        validate_credentials_model(model)
                    model.model_json_schema()
            for registry, attribute in entries:
                model = getattr(plugin_class, attribute, None)
                if model is None:
                    registry.pop(name, None)
                else:
                    registry[name] = model
            return True
        except Exception:
            logger.exception("Invalid settings model declaration for plugin '%s'", name)
            return False

    def __init__(
        self,
        state: "AppState",
        storage: "Storage",
        settings: "Settings",
        *,
        events: EventBus | None = None,
        api_factory: Callable[[str], "AppAPI"] | None = None,
        settings_models: dict[str, type[BaseModel]] | None = None,
        global_settings_models: dict[str, type[BaseModel]] | None = None,
        server_settings_models: dict[str, type[BaseModel]] | None = None,
        credentials_models: dict[str, type[BaseModel]] | None = None,
        diagnostic_cleanup: Callable[[str], None] | None = None,
        diagnostic_pending: Callable[[str], bool] | None = None,
        diagnostic_failure: (
            Callable[[str, str, BaseException | None], None] | None
        ) = None,
        task_manager_provider: Callable[[], Optional["TaskManager"]] | None = None,
        connection_manager_provider: (
            Callable[[], Optional["ConnectionManager"]] | None
        ) = None,
        scheduler_provider: Callable[[], Any] | None = None,
        diagnostics_provider: Callable[[], Any] | None = None,
        access_policy: Any = None,
        route_validator: PluginRouteValidator | None = None,
    ):
        """Initialize the PluginManager with explicit required dependencies."""
        if access_policy is None:
            from ...web.security.access_policy import AccessPolicy

            self.access_policy = AccessPolicy()
        else:
            self.access_policy = access_policy
        self._route_validator = route_validator
        self.diagnostic_failure = diagnostic_failure
        self._plugin_observations: dict[str, dict[str, Any]] = {}
        self._unloading: set[str] = set()
        self.diagnostic_pending = diagnostic_pending or (lambda owner: False)
        self.diagnostic_cleanup = diagnostic_cleanup or (lambda owner: None)
        self.state = state
        self.storage = storage
        self.settings = settings
        user_plugin_dir = Path(self.settings.get("paths.plugins"))
        default_plugin_dir = Path(__file__).resolve().parents[1] / "default"

        self.plugin_dirs: List[Path] = [user_plugin_dir, default_plugin_dir]
        logger.debug("Plugin directories configured: %s", self.plugin_dirs)

        self.events = events if events is not None else EventBus()
        self.api_factory = api_factory or (
            lambda name: create_app_api(name, None, events=self.events)
        )
        self._loader = GenericPluginLoader(
            module_namespace="bsm_plugins",
            exclusive_namespace=False,
        )
        self._lifecycle_lock = ReentrantAsyncLock()
        self._shutdown_started = False
        self.plugin_config: Dict[str, Dict[str, Any]] = {}
        self._runtime_records: dict[str, PluginRuntime] = {}
        self.plugins: List[PluginBase] = []
        self._pending_plugins: dict[str, PluginBase] = {}
        self._draining_plugins: dict[str, set[str]] = {}
        self._granted_permissions: dict[str, frozenset[str]] = {}
        self.settings_models = settings_models if settings_models is not None else {}
        self.global_settings_models = (
            global_settings_models if global_settings_models is not None else {}
        )
        self.server_settings_models = (
            server_settings_models if server_settings_models is not None else {}
        )
        self.credentials_models = (
            credentials_models if credentials_models is not None else {}
        )
        self.task_manager_provider = task_manager_provider or (lambda: None)
        self.connection_manager_provider = connection_manager_provider or (lambda: None)
        self.scheduler_provider = scheduler_provider or (lambda: None)
        self.diagnostics_provider = diagnostics_provider or (lambda: None)
        self.plugin_fastapi_routers: List[APIRouter] = []
        self._router_owners: dict[str, list[APIRouter]] = {}
        self._legacy_router_aliases: dict[str, dict[str, str]] = {}
        self._mount_owners: dict[str, list[Tuple[str, Path, str]]] = {}
        self._mounted_routes: dict[str, list[BaseRoute]] = {}
        self._plugin_ext_prefixes: tuple[str, ...] = (PLUGIN_EXT_API_PREFIX,)
        self._primary_plugin_ext_prefix: str = PLUGIN_EXT_API_PREFIX
        self._web_app: FastAPI | None = None
        self._web_lifespan_base: Lifespan[FastAPI] | None = None
        self._web_started = False
        self._web_startup_handlers: list[Callable[..., Any]] = []
        self._web_shutdown_handlers: list[Callable[..., Any]] = []
        self._router_lifespans: dict[str, RouterLifespan] = {}
        self.ui_render_tags = {"json": "plugin-json-ui"}
        self.plugin_static_mounts: List[Tuple[str, Path, str]] = []
        self.plugin_tasks: Dict[str, List[asyncio.Task[Any]]] = {}
        self._player_profile_providers: Dict[str, Dict[str, Any]] = {}

        # Cache of discovered plugin classes to avoid executing modules twice on startup
        self._discovered_classes: Dict[str, Type[PluginBase]] = {}
        self._discovery_failed_plugins: Set[str] = set()
        self._incompatible_plugins: Set[str] = set()
        self._api_compatibility: Dict[str, PluginApiCompatibility] = {}
        self._plugin_sources: Dict[str, str] = {}
        self._plugin_overrides_builtin: Set[str] = set()
        self._plugin_types: Dict[str, str] = {}

        # Establish synthetic parent namespace for isolated plugin imports
        if "bsm_plugins" not in sys.modules:
            synthetic_pkg = types.ModuleType("bsm_plugins")
            synthetic_pkg.__path__ = []  # Designates this module as a package
            sys.modules["bsm_plugins"] = synthetic_pkg

        for directory in self.plugin_dirs:
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                log_operation_error(
                    logger,
                    "Failed to create plugin directory %s: %s",
                    directory,
                    e,
                    error=e,
                )

        logger.debug("PluginManager initialized.")

    async def _load_config(self) -> Dict[str, Dict[str, Any]]:
        """Load plugin configurations asynchronously via AppState."""
        return {
            name: {
                "enabled": p.enabled,
                "version": p.version,
                "author": p.author,
                "description": "",
                "permissions": list(p.permissions),
            }
            for name, p in self.state.plugins.plugins.items()
        }

    async def _save_config(self) -> None:
        """Persist plugin configuration DB-first and publish to AppState after commit."""
        from ...state.models import PluginInfoState

        records = [
            PluginInfoState(
                plugin_name=plugin_name,
                enabled=bool(config.get("enabled", False)),
                version=str(config.get("version") or ""),
                author=str(config.get("author") or ""),
                permissions=list(config.get("permissions") or []),
            )
            for plugin_name, config in self.plugin_config.items()
        ]
        if not records:
            return
        async with self.storage.write_lock:
            async with self.storage.transaction() as session:
                for record in records:
                    await self.storage.plugin_repo.save_plugin(session, record)
            for record in records:
                self.state.plugins.publish(record)

    @property
    def user_plugin_dir(self) -> Path:
        """Return the configured user plugins directory."""
        if self.plugin_dirs:
            return self.plugin_dirs[0]
        return Path(self.settings.get("paths.plugins"))

    @property
    def default_plugin_dir(self) -> Optional[Path]:
        """Return the built-in default plugins directory if configured."""
        return self.plugin_dirs[1] if len(self.plugin_dirs) > 1 else None

    def has_builtin_plugin(self, plugin_name: str) -> bool:
        """Return True if a built-in plugin with ``plugin_name`` exists."""
        default_dir = self.default_plugin_dir
        if default_dir is None:
            return False
        default_resolved = default_dir.resolve()
        if not default_resolved.is_dir():
            return False
        py_candidate = (default_resolved / f"{plugin_name}.py").resolve()
        if py_candidate.is_relative_to(default_resolved) and py_candidate.is_file():
            return True
        pkg_candidate = (default_resolved / plugin_name).resolve()
        return (
            pkg_candidate.is_relative_to(default_resolved)
            and pkg_candidate.is_dir()
            and (pkg_candidate / "__init__.py").is_file()
        )

    def find_user_plugin_entries(self, plugin_name: str) -> List[Path]:
        """Return existing user plugin file/package paths matching ``plugin_name``."""
        user_resolved = self.user_plugin_dir.resolve()
        if not user_resolved.is_dir():
            return []
        entries: List[Path] = []
        py_candidate = user_resolved / f"{plugin_name}.py"
        if not py_candidate.is_symlink():
            py_resolved = py_candidate.resolve()
            if py_resolved.is_relative_to(user_resolved) and py_resolved.is_file():
                entries.append(py_resolved)
        pkg_candidate = user_resolved / plugin_name
        if not pkg_candidate.is_symlink():
            pkg_resolved = pkg_candidate.resolve()
            if pkg_resolved.is_relative_to(user_resolved) and pkg_resolved.is_dir():
                entries.append(pkg_resolved)
        return entries

    def get_plugin_origin(self, plugin_name: str) -> Dict[str, Any]:
        """Return source, override flag, and layout type for a discovered plugin."""
        return {
            "source": self._plugin_sources.get(plugin_name, "user"),
            "overrides_builtin": plugin_name in self._plugin_overrides_builtin,
            "plugin_type": self._plugin_types.get(plugin_name, "standalone"),
        }

    def _find_plugin_path(self, plugin_name: str) -> Optional[Path]:
        """Searches for the plugin file or package in the configured plugin directories."""

        if (
            not plugin_name
            or ".." in plugin_name
            or "/" in plugin_name
            or "\\" in plugin_name
            or plugin_name.lower() in RESERVED_PLUGIN_NAMES
        ):
            logger.warning("Invalid or unsafe plugin name requested: '%s'", plugin_name)
            return None

        for p_dir in self.plugin_dirs:
            p_dir_resolved = p_dir.resolve()
            single_file_path = (p_dir_resolved / f"{plugin_name}.py").resolve()
            try:
                if single_file_path.is_relative_to(p_dir_resolved):
                    if (
                        single_file_path.is_file()
                        and not single_file_path.name.startswith("_")
                    ):
                        return single_file_path
            except ValueError:
                pass

            dir_path = (p_dir_resolved / plugin_name).resolve()
            try:
                if dir_path.is_relative_to(p_dir_resolved):
                    if dir_path.is_dir() and not dir_path.name.startswith(("_", ".")):
                        init_py_path = dir_path / "__init__.py"
                        if init_py_path.is_file():
                            return init_py_path
            except ValueError:
                pass
        return None

    def _get_plugin_class_from_path(
        self,
        path: Path,
        plugin_name_override: Optional[str] = None,
        cancellation_event: Optional[threading.Event] = None,
    ) -> Optional[Type[PluginBase]]:
        """Dynamically imports a plugin module or package under the bsm_plugins namespace."""
        check_cancellation(cancellation_event)
        plugin_name = (
            plugin_name_override
            if plugin_name_override
            else (path.parent.name if path.name == "__init__.py" else path.stem)
        )
        full_module_name = f"{self._loader.module_namespace}.{plugin_name}"

        # Return cached class if module was already loaded
        if full_module_name in sys.modules:
            module = sys.modules[full_module_name]
            for _, obj in inspect.getmembers(module):
                if (
                    inspect.isclass(obj)
                    and issubclass(obj, PluginBase)
                    and obj is not PluginBase
                ):
                    return obj

        try:
            loaded_cls = self._loader.load_plugin_class(
                plugin_name,
                path,
                base_class=PluginBase,
                cancellation_event=cancellation_event,
                require_defined_in_module=False,
            )
            return loaded_cls  # type: ignore[return-value]
        except InterruptedError:
            raise
        except ValueError:
            logger.warning("No PluginBase subclass found in '%s'.", path)
        except BaseException as e:
            if not isinstance(e, Exception):
                raise
            log_operation_error(
                logger, "Failed to load plugin file at '%s': %s", path, e, error=e
            )
        return None

    async def quiesce(self) -> None:
        self._check_lifecycle_task()
        self._shutdown_started = True
        async with self._lifecycle_lock:
            current_loop = asyncio.get_running_loop()
            tasks = [task for group in self.plugin_tasks.values() for task in group]
            for task in tasks:
                task.cancel()
            active_tasks = {
                task
                for task in tasks
                if not task.done() and task.get_loop() is current_loop
            }
            pending: set[asyncio.Task[Any]] = set()
            if active_tasks:
                timeout = float(
                    self.settings.get("lifecycle.plugin_timeout_seconds", 10.0)
                )
                _, pending = await asyncio.wait(active_tasks, timeout=timeout)
            for key in list(self.plugin_tasks):
                remaining = [task for task in self.plugin_tasks[key] if not task.done()]
                if remaining:
                    self.plugin_tasks[key] = remaining
                else:
                    self.plugin_tasks.pop(key, None)
            if pending:
                raise TimeoutError(
                    "Plugin background tasks did not drain during quiesce."
                )

    def accepts_owned_work(self, plugin_name: str) -> bool:
        """Reject new scheduler work while the owning plugin is stopping."""
        return not self._shutdown_started and plugin_name not in self._unloading

    @property
    def has_pending_plugin_tasks(self) -> bool:
        """Retain application dependencies until owned tasks have drained."""
        return any(
            not task.done() for tasks in self.plugin_tasks.values() for task in tasks
        )

    @property
    def has_pending_lifespans(self) -> bool:
        """Keep resource dependencies alive until router cleanup actually exits."""
        return any(not owner.task.done() for owner in self._router_lifespans.values())

    async def shutdown(self) -> None:
        """Gracefully shuts down the PluginManager, unloading all plugins and cleaning up resources."""
        await self.quiesce()
        await self.unload_plugins()

    def get_native_ui_routes(
        self, *, mount_base: str | None = None
    ) -> List[Dict[str, str]]:
        """Return a list of routes that are tagged for native UI rendering."""
        resolved_base = (mount_base or self._primary_plugin_ext_prefix).rstrip("/")
        ui_routes = []
        for owner, routers in self._router_owners.items():
            ext_prefix = plugin_ext_prefix(owner, mount_base=resolved_base)
            for router in routers:
                for route in router.routes:
                    if not isinstance(route, Route):
                        continue
                    tags = getattr(route, "tags", None)
                    if not tags:
                        continue

                    if self.ui_render_tags["json"] in tags:
                        rel_path = route.path.lstrip("/")
                        full_path = (
                            f"{ext_prefix.rstrip('/')}/{rel_path}"
                            if rel_path
                            else ext_prefix.rstrip("/")
                        )
                        route_name = route.name or getattr(route, "summary", full_path)
                        ui_routes.append(
                            {"name": route_name, "path": full_path, "type": "json"}
                        )
        return ui_routes

    @staticmethod
    def _event_owners(plugin: PluginBase) -> tuple[str, ...]:
        owners: list[str] = []
        for name in (
            getattr(getattr(plugin, "api", None), "_plugin_name", None),
            getattr(plugin, "name", None),
        ):
            if name:
                owner = f"plugin:{name}"
                if owner not in owners:
                    owners.append(owner)
        return tuple(owners)

    async def dispatch_event(
        self, target_plugin: PluginBase, event_name: str, *args: Any, **kwargs: Any
    ) -> None:
        """Deliver lifecycle hooks through the bus before publishing the plugin."""
        owners = self._event_owners(target_plugin)
        if not owners:
            return
        temporary = None
        lifecycle = event_name in {"on_load", "on_unload"}
        method = getattr(target_plugin, event_name, None)
        if (
            lifecycle
            and callable(method)
            and not getattr(method, "_app_event_name", None)
            and not getattr(method, "_app_event_names", None)
        ):
            temporary = self.events.subscribe(
                event_name, method, owner=owners[0], active=False
            )
        try:
            await self.events.emit(
                event_name,
                kwargs,
                *args,
                target_owners=set(owners),
                strict=lifecycle,
                public=False,
            )
        finally:
            if temporary is not None:
                self.events.unsubscribe(temporary)

    def _start_plugin_task_loops(self, plugin_key: str, instance: PluginBase) -> None:
        """Create and register @task_loop tasks for a single plugin instance."""
        for method_name, method in inspect.getmembers(
            instance, predicate=inspect.ismethod
        ):
            interval_raw = getattr(method, "_task_loop_interval", None)
            if interval_raw is not None:
                interval = max(float(interval_raw), 0.1)

                async def run_task_loop(
                    m: Callable[..., Any] = method,
                    intv: float = interval,
                    p_name: str = plugin_key,
                    m_name: str = method_name,
                ) -> None:
                    consecutive_failures = 0
                    while True:
                        try:
                            sleep_time = (
                                intv
                                if consecutive_failures == 0
                                else min(
                                    intv * (2 ** min(consecutive_failures, 6)),
                                    300.0,
                                )
                            )
                            await asyncio.sleep(sleep_time)
                            if inspect.iscoroutinefunction(m):
                                await m()
                            else:
                                await run_in_thread(m)
                            consecutive_failures = 0
                        except asyncio.CancelledError:
                            logger.debug(
                                "Task loop %s.%s cancelled cleanly.",
                                p_name,
                                m_name,
                            )
                            break
                        except Exception as e:
                            consecutive_failures += 1
                            log_operation_error(
                                logger,
                                "Error in task loop %s.%s (failure #%s): %s",
                                p_name,
                                m_name,
                                consecutive_failures,
                                e,
                                error=e,
                            )

                task = asyncio.create_task(
                    run_task_loop(),
                    name=f"task_loop_{plugin_key}_{method_name}",
                )
                self.plugin_tasks.setdefault(plugin_key, []).append(task)

    async def start_plugin_tasks(self) -> None:
        """Start background tasks for all plugins that have methods decorated with
        @task_loop.

        Includes idempotency checks to prevent duplicate task loops if called multiple
        times.
        """
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            if self._shutdown_started:
                raise RuntimeError("Cannot start plugins during shutdown.")
            logger.debug("Starting background tasks for plugins.")
            try:
                current_loop = asyncio.get_running_loop()
            except RuntimeError:
                current_loop = None

            for plugin_instance in self.plugins:
                plugin_key = (
                    getattr(getattr(plugin_instance, "api", None), "_plugin_name", None)
                    or plugin_instance.name
                )

                # Keep only tasks that are alive AND belong to the current running event loop
                existing_tasks = self.plugin_tasks.get(plugin_key, [])
                valid_existing_tasks = [
                    t
                    for t in existing_tasks
                    if not t.done()
                    and (current_loop is None or t.get_loop() is current_loop)
                ]

                if valid_existing_tasks:
                    self.plugin_tasks[plugin_key] = valid_existing_tasks
                    continue

                # Reset task list for this plugin on the active loop
                self.plugin_tasks[plugin_key] = []

                try:
                    self._start_plugin_task_loops(plugin_key, plugin_instance)
                except Exception as e:
                    log_operation_error(
                        logger,
                        "Error auto-registering tasks for plugin '%s': %s",
                        plugin_key,
                        e,
                        error=e,
                    )

    async def _reconcile_plugin_settings(
        self,
        valid_plugin_names: Set[str] | None = None,
        target_plugin: str | None = None,
        removed_plugin_names: Set[str] | None = None,
    ) -> None:
        """Reconcile and prune orphaned or dropped settings as plugins and their schemas evolve.

        This handles:
        1. Pruning settings for uninstalled plugins (plugins removed from disk).
        2. Pruning settings for scopes dropped by existing plugins (e.g. global_settings_model removed).
        3. Pruning individual dropped/renamed fields from stored settings when a plugin evolves its model.
        """
        async with self.storage.write_lock:
            async with self.state.settings.get_lock("global"):
                settings = self.state.settings
                current_plugin_settings = copy.deepcopy(settings.plugin_settings)
                current_custom = copy.deepcopy(settings.custom)
                settings_changed = False
                updated_servers: Dict[str, Any] = {}

                # Custom namespaces can belong to integrations outside the plugin system.
                # Only remove those with evidence of prior plugin ownership.
                orphaned_plugins = set(current_plugin_settings) | (
                    removed_plugin_names or set()
                )
                if valid_plugin_names is not None:
                    orphaned_plugins -= valid_plugin_names

                # 1. Prune uninstalled plugins across settings and servers
                if valid_plugin_names is not None and target_plugin is None:
                    for p_name in list(current_plugin_settings):
                        if p_name not in valid_plugin_names:
                            current_plugin_settings.pop(p_name, None)
                            settings_changed = True
                            logger.info(
                                "Pruned orphaned plugin settings for uninstalled plugin '%s'",
                                p_name,
                            )
                    for p_name in list(current_custom):
                        if p_name in orphaned_plugins:
                            current_custom.pop(p_name, None)
                            settings_changed = True
                            logger.info(
                                "Pruned orphaned global custom settings for uninstalled plugin '%s'",
                                p_name,
                            )
                    for s_name, s_cfg in self.state.servers.servers.items():
                        if isinstance(s_cfg.custom, dict):
                            s_custom = dict(s_cfg.custom)
                            s_changed = False
                            for p_name in list(s_custom):
                                if p_name in orphaned_plugins:
                                    s_custom.pop(p_name, None)
                                    s_changed = True
                                    logger.info(
                                        "Pruned orphaned server custom settings for uninstalled plugin '%s' on server '%s'",
                                        p_name,
                                        s_name,
                                    )
                            if s_changed:
                                updated_servers[s_name] = s_cfg.model_copy(
                                    update={"custom": s_custom}
                                )

                # 2. Prune dropped scopes and dropped fields for installed plugins
                plugins_to_check = (
                    {target_plugin: self._discovered_classes[target_plugin]}
                    if target_plugin and target_plugin in self._discovered_classes
                    else self._discovered_classes
                )

                for p_name, p_class in plugins_to_check.items():
                    if (
                        valid_plugin_names is not None
                        and p_name not in valid_plugin_names
                    ):
                        continue

                    # Scope: plugin
                    p_model = getattr(p_class, "settings_model", None)
                    if (
                        p_model is not None
                        and isinstance(p_model, type)
                        and issubclass(p_model, BaseModel)
                    ):
                        if p_name in current_plugin_settings and isinstance(
                            current_plugin_settings[p_name], dict
                        ):
                            pruned, dropped = prune_dropped_fields(
                                p_model, current_plugin_settings[p_name]
                            )
                            if dropped:
                                logger.info(
                                    "Pruned dropped settings for plugin '%s' (plugin scope): %s",
                                    p_name,
                                    sorted(dropped),
                                )
                                current_plugin_settings[p_name] = pruned
                                settings_changed = True

                    # Scope: global
                    g_model = getattr(p_class, "global_settings_model", None)
                    if g_model is None:
                        if p_name in current_custom:
                            current_custom.pop(p_name, None)
                            settings_changed = True
                            logger.info(
                                "Pruned orphaned global custom settings for plugin '%s' (scope dropped)",
                                p_name,
                            )
                    elif isinstance(g_model, type) and issubclass(g_model, BaseModel):
                        if p_name in current_custom and isinstance(
                            current_custom[p_name], dict
                        ):
                            pruned, dropped = prune_dropped_fields(
                                g_model, current_custom[p_name]
                            )
                            if dropped:
                                logger.info(
                                    "Pruned dropped settings for plugin '%s' (global scope): %s",
                                    p_name,
                                    sorted(dropped),
                                )
                                current_custom[p_name] = pruned
                                settings_changed = True

                    # Scope: server
                    s_model = getattr(p_class, "server_settings_model", None)
                    for s_name, s_cfg in self.state.servers.servers.items():
                        s_server_cfg = updated_servers.get(s_name, s_cfg)
                        if (
                            isinstance(s_server_cfg.custom, dict)
                            and p_name in s_server_cfg.custom
                        ):
                            if s_model is None:
                                s_custom = dict(s_server_cfg.custom)
                                s_custom.pop(p_name, None)
                                updated_servers[s_name] = s_server_cfg.model_copy(
                                    update={"custom": s_custom}
                                )
                                logger.info(
                                    "Pruned orphaned server custom settings for plugin '%s' on server '%s' (scope dropped)",
                                    p_name,
                                    s_name,
                                )
                            elif isinstance(s_model, type) and issubclass(
                                s_model, BaseModel
                            ):
                                if isinstance(s_server_cfg.custom[p_name], dict):
                                    pruned, dropped = prune_dropped_fields(
                                        s_model, s_server_cfg.custom[p_name]
                                    )
                                    if dropped:
                                        logger.info(
                                            "Pruned dropped settings for plugin '%s' on server '%s' (server scope): %s",
                                            p_name,
                                            s_name,
                                            sorted(dropped),
                                        )
                                        s_custom = dict(s_server_cfg.custom)
                                        s_custom[p_name] = pruned
                                        updated_servers[s_name] = (
                                            s_server_cfg.model_copy(
                                                update={"custom": s_custom}
                                            )
                                        )

                # 3. Persist pruned state atomically
                if settings_changed or updated_servers:
                    candidate = type(settings).model_validate(settings.model_dump())
                    if settings_changed:
                        candidate.set("plugin_settings", current_plugin_settings)
                        candidate.set("custom", current_custom)

                    async with self.storage.transaction() as session:
                        if settings_changed:
                            await self.storage.settings_repo.save_settings(
                                session, candidate.to_dict()
                            )
                        for updated_cfg in updated_servers.values():
                            await self.storage.server_repo.save_server(
                                session, updated_cfg
                            )

                    if settings_changed:
                        candidate.clear_dirty()
                        self.state.settings = candidate
                    for updated_cfg in updated_servers.values():
                        self.state.servers.publish(updated_cfg)

    def _record_discovery_failure(
        self,
        plugin_name: str,
        *,
        version: str | None = None,
        clear_permissions: bool = False,
    ) -> None:
        """Preserve config and mark a discovered plugin as ERROR when import or validation fails."""
        existing = self.plugin_config.get(plugin_name)
        if existing is None:
            config: Dict[str, Any] = {
                "enabled": plugin_name in DEFAULT_ENABLED_PLUGINS,
                "description": "",
                "version": version or "",
                "author": "",
                "permissions": [],
            }
            self.plugin_config[plugin_name] = config
        elif isinstance(existing, bool):
            config = {
                "enabled": existing,
                "description": "",
                "version": version or "",
                "author": "",
                "permissions": [],
            }
            self.plugin_config[plugin_name] = config
        else:
            config = existing
            config.setdefault("enabled", plugin_name in DEFAULT_ENABLED_PLUGINS)
            config.setdefault("description", "")
            config.setdefault("author", "")
            config.setdefault("permissions", [])
            if version and not config.get("version"):
                config["version"] = version
            else:
                config.setdefault("version", "")

        if clear_permissions:
            config["permissions"] = []

        self._discovered_classes.pop(plugin_name, None)
        if self.settings_models is not None:
            self.settings_models.pop(plugin_name, None)
            self.global_settings_models.pop(plugin_name, None)
            self.server_settings_models.pop(plugin_name, None)
            self.credentials_models.pop(plugin_name, None)

        runtime_record = self._runtime_records.get(plugin_name)
        already_discovery_errored = (
            plugin_name in self._discovery_failed_plugins
            and runtime_record is not None
            and runtime_record.status == "ERROR"
        )
        self._api_compatibility.pop(plugin_name, None)
        self._discovery_failed_plugins.add(plugin_name)
        if not already_discovery_errored:
            self._set_runtime_status(
                plugin_name,
                "ERROR",
                error_message="Plugin failed to import or initialize during discovery.",
            )

    async def _synchronize_config_with_disk(self) -> None:
        """Synchronizes the in-memory plugin configuration with the actual plugin files on disk."""
        self.plugin_config = await self._load_config()
        self._discovered_classes.clear()
        discovered_plugin_names: Set[str] = set()

        def _scan_dir(directory: Path) -> List[Tuple[Path, Optional[str]]]:
            found: List[Tuple[Path, Optional[str]]] = []
            resolved_dir = directory.resolve()
            if not resolved_dir.exists() or not resolved_dir.is_dir():
                return found
            for item in sorted(resolved_dir.iterdir(), key=lambda p: p.name):
                resolved_item = item.resolve()
                try:
                    if not resolved_item.is_relative_to(resolved_dir):
                        continue
                except ValueError:
                    continue
                if resolved_item.name.startswith(("_", ".")):
                    continue
                if resolved_item.is_file() and resolved_item.suffix == ".py":
                    found.append((resolved_item, None))
                elif (
                    resolved_item.is_dir() and (resolved_item / "__init__.py").is_file()
                ):
                    found.append((resolved_item / "__init__.py", resolved_item.name))
            return found

        def _scan_disk_for_plugins() -> List[Tuple[Path, Optional[str], str, bool]]:
            user_entries = _scan_dir(self.user_plugin_dir) if self.plugin_dirs else []
            default_dir = self.default_plugin_dir
            builtin_entries = _scan_dir(default_dir) if default_dir is not None else []
            builtin_names = {
                override if override else path.stem
                for path, override in builtin_entries
            }
            seen: Set[str] = set()
            seen_fold: dict[str, str] = {}
            merged: List[Tuple[Path, Optional[str], str, bool]] = []
            for path, override in user_entries:
                name = override if override else path.stem
                folded = name.casefold()
                if name in seen:
                    continue
                if folded in seen_fold:
                    logger.warning(
                        "Skipping plugin '%s' because its identifier collides case-insensitively with '%s'.",
                        name,
                        seen_fold[folded],
                    )
                    continue
                seen.add(name)
                seen_fold[folded] = name
                merged.append((path, override, "user", name in builtin_names))
            for path, override in builtin_entries:
                name = override if override else path.stem
                folded = name.casefold()
                if name in seen:
                    continue
                if folded in seen_fold:
                    logger.warning(
                        "Skipping built-in plugin '%s' because its identifier collides case-insensitively with '%s'.",
                        name,
                        seen_fold[folded],
                    )
                    continue
                seen.add(name)
                seen_fold[folded] = name
                merged.append((path, override, "builtin", False))
            # Support any extra custom plugin directories beyond index 1.
            for extra_dir in self.plugin_dirs[2:]:
                for path, override in _scan_dir(extra_dir):
                    name = override if override else path.stem
                    folded = name.casefold()
                    if name in seen:
                        continue
                    if folded in seen_fold:
                        logger.warning(
                            "Skipping plugin '%s' because its identifier collides case-insensitively with '%s'.",
                            name,
                            seen_fold[folded],
                        )
                        continue
                    seen.add(name)
                    seen_fold[folded] = name
                    merged.append((path, override, "user", name in builtin_names))
            return merged

        found_paths = await run_in_thread(_scan_disk_for_plugins)
        self._plugin_sources.clear()
        self._plugin_overrides_builtin.clear()
        self._plugin_types.clear()
        existing_modules = set(sys.modules)

        try:
            for path, override_name, source_kind, overrides_builtin in found_paths:
                p_name = override_name if override_name else path.stem
                discovered_plugin_names.add(p_name)
                self._plugin_sources[p_name] = source_kind
                if overrides_builtin:
                    self._plugin_overrides_builtin.add(p_name)
                self._plugin_types[p_name] = (
                    "package" if path.name == "__init__.py" else "standalone"
                )
                p_class = await run_in_thread(
                    self._get_plugin_class_from_path, path, override_name
                )
                if not p_class:
                    self._record_discovery_failure(p_name)
                    continue

                try:
                    version = validate_plugin_version(getattr(p_class, "version", None))
                except ValueError as error:
                    logger.error("Plugin '%s' has invalid version: %s", p_name, error)
                    self._record_discovery_failure(p_name)
                    continue

                compat = check_plugin_api_compatibility(
                    getattr(p_class, "plugin_api_version", None)
                )
                self._api_compatibility[p_name] = compat
                if not compat.compatible:
                    logger.error(
                        "Plugin '%s' is incompatible with Plugin API %s: %s",
                        p_name,
                        PLUGIN_API_VERSION,
                        compat.reason,
                    )
                    description = (
                        p_class.__doc__.strip()
                        if p_class.__doc__
                        else str(getattr(p_class, "description", "") or "").strip()
                    )
                    author = getattr(p_class, "author", "N/A")
                    existing = self.plugin_config.get(p_name)
                    enabled_val = (
                        False
                        if existing is None
                        else (
                            existing
                            if isinstance(existing, bool)
                            else existing.get("enabled", False)
                        )
                    )
                    self.plugin_config[p_name] = {
                        "enabled": enabled_val,
                        "description": description,
                        "version": str(version),
                        "author": author,
                        "permissions": [],
                    }
                    self._discovered_classes.pop(p_name, None)
                    self._discovery_failed_plugins.discard(p_name)
                    self._incompatible_plugins.add(p_name)
                    self._loader.purge_plugin_modules(p_name)
                    self._set_runtime_status(
                        p_name, "INCOMPATIBLE", error_message=compat.reason
                    )
                    continue

                was_incompatible = p_name in self._incompatible_plugins
                self._incompatible_plugins.discard(p_name)
                if compat.deprecated_legacy:
                    logger.warning(
                        "Plugin '%s' does not declare 'plugin_api_version'; defaulting "
                        "to legacy '%s' compatibility (core Plugin API %s).",
                        p_name,
                        compat.effective_specifier,
                        PLUGIN_API_VERSION,
                    )

                try:
                    permissions = sorted(
                        plugin_permissions(p_class, validate_known=True)
                    )
                except (TypeError, ValueError) as error:
                    logger.error(
                        "Invalid permissions for plugin '%s': %s", p_name, error
                    )
                    self._record_discovery_failure(
                        p_name, version=str(version), clear_permissions=True
                    )
                    continue

                if not self._register_settings_models(p_name, p_class):
                    self._record_discovery_failure(p_name, version=str(version))
                    continue

                self._discovered_classes[p_name] = p_class
                was_discovery_failed = p_name in self._discovery_failed_plugins
                self._discovery_failed_plugins.discard(p_name)
                description = (
                    p_class.__doc__.strip()
                    if p_class.__doc__
                    else str(getattr(p_class, "description", "") or "").strip()
                )
                author = getattr(p_class, "author", "N/A")
                existing = self.plugin_config.get(p_name)
                enabled_val = (
                    p_name in DEFAULT_ENABLED_PLUGINS
                    if existing is None
                    else (
                        existing
                        if isinstance(existing, bool)
                        else existing.get("enabled", False)
                    )
                )
                status_val = self.get_plugin_status(p_name)
                if (
                    status_val == "UNKNOWN"
                    or (was_discovery_failed and status_val == "ERROR")
                    or (was_incompatible and status_val == "INCOMPATIBLE")
                ):
                    status_val = "DISABLED" if not enabled_val else "UNLOADED"

                if existing is None or isinstance(existing, bool):
                    self.plugin_config[p_name] = {
                        "enabled": enabled_val,
                        "description": description,
                        "version": str(version),
                        "author": author,
                        "permissions": permissions,
                    }
                else:
                    existing["description"] = description
                    existing["version"] = str(version)
                    existing["author"] = author
                    existing["enabled"] = enabled_val
                    existing["permissions"] = permissions
                prev_record = self._runtime_records.get(p_name)
                preserved_error = (
                    prev_record.error_message
                    if prev_record is not None
                    and prev_record.status == status_val
                    and status_val in ("ERROR", "INCOMPATIBLE")
                    else None
                )
                self._set_runtime_status(
                    p_name, status_val, error_message=preserved_error
                )

            plugins_to_remove = [
                p for p in self.plugin_config if p not in discovered_plugin_names
            ]
            for plugin_name in plugins_to_remove:
                del self.plugin_config[plugin_name]
                self._runtime_records.pop(plugin_name, None)
                self._discovery_failed_plugins.discard(plugin_name)
                self._incompatible_plugins.discard(plugin_name)
                self._api_compatibility.pop(plugin_name, None)
                if self.settings_models is not None:
                    self.settings_models.pop(plugin_name, None)
                    self.global_settings_models.pop(plugin_name, None)
                    self.server_settings_models.pop(plugin_name, None)
                    self.credentials_models.pop(plugin_name, None)

            await self._save_config()
            await self._reconcile_plugin_settings(
                valid_plugin_names=discovered_plugin_names,
                removed_plugin_names=set(plugins_to_remove),
            )
        except BaseException:
            self._discovered_classes.clear()
            for mod_name in list(sys.modules):
                if (
                    mod_name.startswith("bsm_plugins.")
                    and mod_name not in existing_modules
                ):
                    sys.modules.pop(mod_name, None)
            raise

    def _sort_plugin_dependencies(
        self, plugin_classes: Dict[str, Type[PluginBase]]
    ) -> List[str]:
        """Performs a topological sort on plugins taking dependencies and optional dependencies into account."""
        return sort_plugin_dependencies(
            plugin_classes,
            on_error=lambda name: self._set_runtime_status(name, "ERROR"),
        )

    def get_granted_permissions(self, plugin_name: str) -> frozenset[str] | None:
        """Return the immutable capability permission set granted to a loaded plugin, or None if unknown."""
        return self._granted_permissions.get(plugin_name)

    def _validate_plugin_permissions(
        self, plugin_name: str, instance: PluginBase, plugin_logger: logging.Logger
    ) -> None:
        granted = normalize_permissions(instance.permissions, validate_known=True)
        self._granted_permissions[plugin_name] = granted
        instance._capability_permissions = granted

    def _validate_static_mounts(
        self, plugin_name: str, mounts: list[Any], *, warn_invalid: bool = False
    ) -> list[tuple[str, Path, str]]:
        return validate_static_mounts(
            plugin_name,
            mounts,
            plugin_dirs=self.plugin_dirs,
            config_dir=getattr(self.settings, "config_dir", None),
            warn_invalid=warn_invalid,
        )

    async def load_plugins(self) -> None:
        """Discovers, loads, initializes, and starts tasks for all enabled plugins."""
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            if self._shutdown_started:
                raise RuntimeError("Cannot start plugins during shutdown.")
            logger.debug("Starting plugin loading process...")
            if self.plugins:
                await self.unload_plugins()
            await self._synchronize_config_with_disk()

            self.plugins.clear()
            self.plugin_fastapi_routers.clear()
            self.plugin_static_mounts.clear()

            # Retrieve enabled classes that were already imported during disk synchronization
            enabled_plugins_data: Dict[str, Type[PluginBase]] = {
                name: cls
                for name, cls in self._discovered_classes.items()
                if isinstance(self.plugin_config.get(name), dict)
                and self.plugin_config[name].get("enabled")
            }

            sorted_plugin_names = self._sort_plugin_dependencies(enabled_plugins_data)

            for plugin_name in sorted_plugin_names:
                if not self._can_replace_plugin(plugin_name):
                    continue
                plugin_class = enabled_plugins_data[plugin_name]
                instance = None
                try:
                    plugin_logger = logging.getLogger(f"plugin.{plugin_name}")
                    self.events.open_owner(f"plugin:{plugin_name}")
                    api_instance = self.api_factory(plugin_name)

                    with use_plugin_ext_prefix(self._primary_plugin_ext_prefix):
                        instance = plugin_class(
                            plugin_name, api_instance, plugin_logger
                        )
                    self._pending_plugins[plugin_name] = instance
                    self._validate_plugin_permissions(
                        plugin_name, instance, plugin_logger
                    )
                    task_manager = self.task_manager_provider()
                    if task_manager is not None:
                        task_manager.allow_plugin(plugin_name)

                    # Support both single (_app_event_name) and stacked/multi (_app_event_names) decorators
                    for _, method in inspect.getmembers(
                        instance, predicate=inspect.ismethod
                    ):
                        event_names = getattr(method, "_app_event_names", None) or (
                            [getattr(method, "_app_event_name", None)]
                            if getattr(method, "_app_event_name", None)
                            else []
                        )
                        for event_name in event_names:
                            instance.api.events.listen(
                                event_name,
                                method,
                                priority=getattr(method, "_app_event_priority", 0),
                                **getattr(method, "_app_event_options", {}),
                            )

                    # Auto-initialize declarative auto_init=True credentials before on_load
                    if plugin_name in self.credentials_models:
                        await instance.ensure_plugin_credentials()

                    # Dispatch on_load so plugins initialize internal state (e.g. self.router)
                    await self.dispatch_event(instance, "on_load")
                    await self._register_plugin_extensions(
                        plugin_name, instance, warn_invalid_mounts=True
                    )

                    self.plugins.append(instance)
                    for owner in self._event_owners(instance):
                        self.events.activate_owner(owner)
                    self._pending_plugins.pop(plugin_name, None)
                    if plugin_name in self.plugin_config:
                        self._set_runtime_status(plugin_name, "LOADED")

                except BaseException as e:
                    if instance is not None:
                        try:
                            await self.unload_plugin_by_name(plugin_name)
                        except Exception:
                            logger.exception(
                                "Rollback unload failed for plugin '%s'.",
                                plugin_name,
                            )
                    else:
                        self.events.remove_owner(f"plugin:{plugin_name}")
                        self._loader.purge_plugin_modules(plugin_name)
                    if plugin_name in self.plugin_config:
                        self._set_runtime_status(
                            plugin_name, "ERROR", error_message=str(e)
                        )
                    if not isinstance(e, Exception):
                        raise
                    log_operation_error(
                        logger,
                        "Failed to instantiate plugin '%s': %s",
                        plugin_name,
                        e,
                        error=e,
                    )

            logger.info("Loaded %s plugins.", len(self.plugins))

            # Auto-start background tasks
            await self.start_plugin_tasks()

    async def unload_plugins(self) -> None:
        """Unloads all currently loaded plugins, cleans up background tasks, and purges imported modules."""
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            logger.debug("Unloading all plugins.")
            tasks_to_await: List[asyncio.Task[Any]] = []
            errors: list[Exception] = []
            for plugin_instance in reversed(list(self.plugins)):
                plugin_key = (
                    getattr(getattr(plugin_instance, "api", None), "_plugin_name", None)
                    or plugin_instance.name
                )
                try:
                    await self.unload_plugin_by_name(plugin_key)
                except Exception as error:
                    errors.append(error)

            # Cancel any remaining background tasks across all plugin keys
            for plugin_key, tasks in list(self.plugin_tasks.items()):
                for task in tasks:
                    try:
                        task.cancel()
                        tasks_to_await.append(task)
                    except Exception:
                        pass

            # Ensure only tasks belonging to the current running event loop are gathered
            if tasks_to_await:
                try:
                    current_loop = asyncio.get_running_loop()
                    active_tasks = [
                        t
                        for t in tasks_to_await
                        if not t.done()
                        and (
                            t.get_loop() is current_loop or t.get_loop() == current_loop
                        )
                    ]
                    if active_tasks:
                        await asyncio.gather(*active_tasks, return_exceptions=True)
                except RuntimeError:
                    # No active running loop, tasks are already cancelled
                    pass

            self.plugin_tasks.clear()
            for owner in list(self._runtime_records):
                self.events.remove_owner(f"plugin:{owner}")
            self._discovered_classes.clear()

            # Purge every module, submodule, and bytecode cache under bsm_plugins (preserve root)
            self._loader.purge_all_modules(preserve_root=True)
            if errors:
                raise ExceptionGroup("Plugin cleanup failed", errors)

    async def reload(self) -> None:
        """Gracefully reloads all plugins and restarts background tasks."""
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            if self._shutdown_started:
                raise RuntimeError("Cannot start plugins during shutdown.")
            logger.debug("Reloading plugins.")
            await self.unload_plugins()
            self.plugin_fastapi_routers.clear()
            self.plugin_static_mounts.clear()
            await self.load_plugins()
            logger.debug("PluginManager reload complete.")

    def bind_web_app(
        self,
        app: FastAPI,
        *,
        plugin_ext_prefixes: Sequence[str] | None = None,
        primary_plugin_ext_prefix: str | None = None,
    ) -> None:
        self._web_app = app
        self._web_lifespan_base = app.router.lifespan_context
        self._web_startup_handlers = list(app.router.on_startup)
        self._web_shutdown_handlers = list(app.router.on_shutdown)
        if plugin_ext_prefixes:
            cleaned = tuple(
                dict.fromkeys(p.rstrip("/") for p in plugin_ext_prefixes if p)
            )
            self._plugin_ext_prefixes = cleaned or (PLUGIN_EXT_API_PREFIX,)
        else:
            self._plugin_ext_prefixes = (PLUGIN_EXT_API_PREFIX,)
        self._primary_plugin_ext_prefix = (
            primary_plugin_ext_prefix.rstrip("/")
            if primary_plugin_ext_prefix
            else self._plugin_ext_prefixes[-1]
        )
        # Keep pre-loaded plugin instances' PluginContext.api_prefix aligned with
        # the web app's configured primary extension mount prefix.
        for inst in self.plugins:
            ctx = getattr(inst, "context", None)
            if isinstance(ctx, PluginContext):
                expected_prefix = plugin_ext_prefix(
                    ctx.plugin_id, mount_base=self._primary_plugin_ext_prefix
                )
                if ctx.api_prefix != expected_prefix:
                    inst.context = PluginContext(
                        plugin_id=ctx.plugin_id,
                        api=ctx.api,
                        logger=ctx.logger,
                        api_version=ctx.api_version,
                        api_prefix=expected_prefix,
                    )
        # Validate each plugin's pre-registered routers individually so one
        # misbehaving plugin cannot prevent the web application from starting.
        core_roots = extract_core_api_roots(self._web_app, self._mounted_routes)
        valid_owners: dict[str, list[APIRouter]] = {}
        for owner, routers in list(self._router_owners.items()):
            try:
                # Re-verify any pre-registered legacy aliases against live core roots.
                owner_aliases = self._legacy_router_aliases.get(owner, {})
                for legacy_prefix in owner_aliases:
                    slug = legacy_prefix.removeprefix("/api/").split("/", 1)[0].lower()
                    if slug in core_roots:
                        raise ValueError(
                            f"Legacy plugin '{owner}' cannot claim reserved core API "
                            f"prefix '{legacy_prefix}'."
                        )
                validate_web_routers(
                    self._web_app,
                    self._mounted_routes,
                    valid_owners,
                    self.access_policy,
                    extra_owner=owner,
                    extra=routers,
                    validator=self._route_validator,
                    mount_bases=self._plugin_ext_prefixes,
                )
            except Exception as error:
                log_operation_error(
                    logger,
                    "Plugin '%s' HTTP routers failed validation during web app bind; isolating plugin: %s",
                    owner,
                    error,
                    error=error,
                )
                for router in self._router_owners.pop(owner, []):
                    if router in self.plugin_fastapi_routers:
                        self.plugin_fastapi_routers.remove(router)
                self._legacy_router_aliases.pop(owner, None)
                self._set_runtime_status(
                    owner,
                    "ERROR",
                    error_message=str(error),
                )
            else:
                valid_owners[owner] = routers
        self._sync_web_routes("")

    @asynccontextmanager
    async def _web_lifespan(self, app: FastAPI) -> AsyncIterator[dict[str, Any]]:
        state: dict[str, Any] = {}
        try:
            self._check_lifecycle_task()
            async with self._lifecycle_lock:
                self._web_started = True
                for name in self._router_owners:
                    state.update(await self._start_router_lifespans(name))
            if self._web_lifespan_base is not None:
                async with self._web_lifespan_base(app) as base_state:
                    state.update(base_state or {})
                    yield state
            else:
                yield state
        except BaseException as error:
            context = getattr(app.state, "app_context", None)
            if context is not None and context._shutdown_task is None:
                context._startup_failed = True
                try:
                    await context.shutdown()
                except BaseException as cleanup_error:
                    error.add_note(
                        f"Plugin startup rollback also failed: {cleanup_error}"
                    )
            raise
        finally:
            original_error = sys.exc_info()[1]
            self._check_lifecycle_task()
            async with self._lifecycle_lock:
                self._web_started = False
                errors: list[Exception] = []
                for name in reversed(list(self._router_lifespans)):
                    try:
                        await self._close_router_lifespan(name)
                    except (Exception, asyncio.CancelledError) as error:
                        errors.append(
                            error
                            if isinstance(error, Exception)
                            else RuntimeError("Plugin router cleanup cancelled")
                        )
                if errors:
                    failure = ExceptionGroup(
                        "Plugin router lifespan cleanup failed", errors
                    )
                    if original_error is not None:
                        original_error.add_note(str(failure))
                        logger.error("Plugin router cleanup also failed: %s", failure)
                    else:
                        raise failure

    def _check_lifecycle_task(self) -> None:
        if any(
            owner.task is asyncio.current_task()
            for owner in self._router_lifespans.values()
        ):
            raise RuntimeError(
                "Router lifespans cannot recursively change plugin lifecycle."
            )

    async def _start_router_lifespans(self, name: str) -> dict[str, Any]:
        if name in self._router_lifespans or self._web_app is None:
            return {}
        owner = RouterLifespan(
            self._web_app,
            self._router_owners.get(name, []),
            timeout=(self.settings.get("lifecycle.plugin_timeout_seconds", 10.0)),
            grace=(self.settings.get("lifecycle.cancellation_grace_seconds", 2.0)),
        )
        self._router_lifespans[name] = owner
        try:
            return await owner.start()
        except BaseException:
            if owner.task.done():
                self._router_lifespans.pop(name, None)
            raise

    async def _close_router_lifespan(self, name: str) -> None:
        owner = self._router_lifespans.get(name)
        if owner is not None:
            try:
                await owner.close()
            finally:
                if owner.task.done():
                    self._router_lifespans.pop(name, None)

    def _validate_web_routers(self, extra=(), *, extra_owner: str | None = None):
        validate_web_routers(
            self._web_app,
            self._mounted_routes,
            self._router_owners,
            self.access_policy,
            extra_owner=extra_owner,
            extra=extra,
            validator=self._route_validator,
            mount_bases=self._plugin_ext_prefixes,
        )

    async def _register_plugin_extensions(
        self,
        plugin_name: str,
        instance: PluginBase,
        *,
        warn_invalid_mounts: bool = True,
    ) -> None:
        """Discover and register standardized declarative attributes and decorators."""
        owner = f"plugin:{plugin_name}"
        generation = self.events.owner_generation(owner)

        # 1. Declarative HTTP permissions
        permissions = getattr(instance, "http_permissions", None)
        if isinstance(permissions, list) and permissions:
            for perm_entry in permissions:
                if isinstance(perm_entry, dict):
                    raw_perm = perm_entry["permission"]
                    full_perm = (
                        raw_perm
                        if raw_perm.startswith("plugin:")
                        else f"plugin:{plugin_name}:{raw_perm}"
                    )
                    self.access_policy.register(
                        plugin_name,
                        full_perm,
                        perm_entry.get("description", ""),
                        perm_entry["roles"],
                        server_scoped=bool(perm_entry.get("server_scoped", False)),
                    )
                elif isinstance(perm_entry, (tuple, list)) and len(perm_entry) in (
                    3,
                    4,
                ):
                    raw_perm = perm_entry[0]
                    full_perm = (
                        raw_perm
                        if raw_perm.startswith("plugin:")
                        else f"plugin:{plugin_name}:{raw_perm}"
                    )
                    self.access_policy.register(
                        plugin_name,
                        full_perm,
                        perm_entry[1],
                        perm_entry[2],
                        server_scoped=(
                            bool(perm_entry[3]) if len(perm_entry) == 4 else False
                        ),
                    )

        # 2. Declarative method decorators (@scheduled_task, @diagnostic_provider, @data_provider)
        scheduler = self.scheduler_provider()
        diagnostics = self.diagnostics_provider()
        cm = self.connection_manager_provider()

        for _, method in inspect.getmembers(instance, predicate=inspect.ismethod):
            for adapter_cfg in getattr(method, "_target_adapter_configs", ()):
                if scheduler is not None:
                    resolver = adapter_cfg.get("resolver")
                    if isinstance(resolver, str):
                        resolver = getattr(instance, resolver, None)
                    scheduler.targets.register(
                        adapter_cfg["resource_type"],
                        method,
                        resolve_fn=resolver,
                        label=adapter_cfg.get("label", ""),
                        description=adapter_cfg.get("description", ""),
                        owner=owner,
                        generation=generation,
                    )
            for task_cfg in getattr(method, "_scheduled_task_configs", ()):
                if scheduler is not None:
                    reg_kwargs: dict[str, Any] = {
                        "owner": owner,
                        "generation": generation,
                        "options_model": task_cfg.get("options_model"),
                        "execution_modes": task_cfg.get("execution_modes"),
                        "fan_out": task_cfg.get("fan_out", True),
                        "timeout_seconds": task_cfg.get("timeout_seconds", 300),
                        "requires_server_lock": task_cfg.get("requires_server_lock"),
                        "with_context": task_cfg.get("with_context", False),
                        "description": task_cfg.get("description", ""),
                    }
                    if task_cfg.get("target_model_explicit", True):
                        reg_kwargs["target_model"] = task_cfg.get("target_model")
                    scheduler.tasks.register(
                        task_cfg["name"],
                        method,
                        **reg_kwargs,
                    )
            for diag_name in getattr(method, "_diagnostic_provider_names", ()):
                if diagnostics is not None:
                    self.events.check_owner(owner)
                    diagnostics.register(
                        f"plugin:{plugin_name}:{diag_name}",
                        method,
                        owner=owner,
                    )
            for topic_name in getattr(method, "_data_provider_topics", ()):
                if cm is not None:
                    cm.register_data_provider(
                        topic=topic_name,
                        handler=method,
                        plugin_name=plugin_name,
                    )
            for profile_cfg in getattr(method, "_player_profile_provider_configs", ()):
                self.register_player_profile_provider(
                    plugin_name=plugin_name,
                    provider_name=str(profile_cfg["name"]),
                    handler=method,
                    title=str(profile_cfg.get("title") or ""),
                    description=str(profile_cfg.get("description") or ""),
                    timeout_seconds=float(profile_cfg.get("timeout_seconds", 5.0)),
                )

        # 3. Declarative scheduled_apis attribute
        scheduled_apis = getattr(instance, "scheduled_apis", None)
        if (
            isinstance(scheduled_apis, list)
            and scheduled_apis
            and scheduler is not None
        ):
            for api_entry in scheduled_apis:
                if isinstance(api_entry, dict):
                    api_target = api_entry.get("api_method") or api_entry.get("api")
                    if not api_target:
                        continue
                    task_name = api_entry.get("name") or (
                        str(api_target).replace(".", "_")
                        if isinstance(api_target, str)
                        else getattr(api_target, "__name__", "api_task")
                    )
                    register_kwargs: dict[str, Any] = {
                        "owner": owner,
                        "generation": generation,
                        "options_model": api_entry.get("options_model"),
                        "execution_modes": api_entry.get("execution_modes"),
                        "fan_out": api_entry.get("fan_out", True),
                        "default_options": api_entry.get("default_options"),
                        "slot_field": api_entry.get("slot_field"),
                        "timeout_seconds": api_entry.get("timeout_seconds", 300),
                        "requires_server_lock": api_entry.get("requires_server_lock"),
                        "description": api_entry.get("description", ""),
                    }
                    if "target_model" in api_entry:
                        register_kwargs["target_model"] = api_entry["target_model"]
                    scheduler.tasks.register_api_task(
                        task_name,
                        api_target,
                        **register_kwargs,
                    )
                elif isinstance(api_entry, (tuple, list)) and len(api_entry) == 2:
                    task_name, api_target = api_entry
                    scheduler.tasks.register_api_task(
                        task_name,
                        api_target,
                        owner=owner,
                        generation=generation,
                    )

        # 4. FastAPI routers (declarative router / routers)
        collected_routers: list[APIRouter] = []
        seen_router_ids: set[int] = set()

        def _add_router(r: Any) -> None:
            if r is not None and id(r) not in seen_router_ids:
                seen_router_ids.add(id(r))
                collected_routers.append(r)

        single_router = getattr(instance, "router", None)
        if single_router is not None:
            _add_router(single_router)
        multi_routers = getattr(instance, "routers", None)
        if isinstance(multi_routers, list):
            for r in multi_routers:
                _add_router(r)

        if collected_routers:
            await self._register_routers(plugin_name, collected_routers)

        # 5. Static mounts (declarative static_mounts)
        collected_mounts: list[Tuple[str, Path, str]] = []
        decl_mounts = getattr(instance, "static_mounts", None)
        if isinstance(decl_mounts, list) and decl_mounts:
            collected_mounts.extend(decl_mounts)

        if collected_mounts:
            valid_mounts = await run_in_thread(
                self._validate_static_mounts,
                plugin_name,
                collected_mounts,
                warn_invalid=warn_invalid_mounts,
            )
            if valid_mounts:
                self._register_mounts(plugin_name, valid_mounts)

    def _other_legacy_router_aliases(self, exclude_owner: str) -> dict[str, str]:
        merged: dict[str, str] = {}
        for owner, mapping in self._legacy_router_aliases.items():
            if owner != exclude_owner:
                merged.update(mapping)
        return merged

    def _publish_legacy_router_aliases(self) -> None:
        if self._web_app is None:
            return
        merged: dict[str, str] = {}
        for mapping in self._legacy_router_aliases.values():
            merged.update(mapping)
        self._web_app.state.legacy_plugin_router_aliases = merged

    async def _register_routers(self, name: str, routers: list[APIRouter]) -> None:
        compat = self._api_compatibility.get(name)
        aliases: dict[str, str] = {}
        effective_routers = routers
        if compat is not None and compat.deprecated_legacy:
            effective_routers, aliases = normalize_legacy_plugin_routers(
                name,
                routers,
                core_api_roots=extract_core_api_roots(
                    self._web_app, self._mounted_routes
                ),
                existing_aliases=self._other_legacy_router_aliases(name),
                mount_base=self._primary_plugin_ext_prefix,
            )
            if aliases:
                alias_summary = ", ".join(
                    f"{old} -> {new}" for old, new in sorted(aliases.items())
                )
                logger.warning(
                    "Legacy plugin '%s' registered absolute '/api/...' router prefix(es) "
                    "(%s). Normalized temporarily for 4.2.x compatibility; migrate to "
                    "plugin_api_version = '>=1.0,<2.0', self.create_router(), and self.api_prefix.",
                    name,
                    alias_summary,
                )
        self._validate_web_routers(effective_routers, extra_owner=name)
        self._router_owners.setdefault(name, []).extend(effective_routers)
        if aliases:
            self._legacy_router_aliases.setdefault(name, {}).update(aliases)
        self.plugin_fastapi_routers.extend(effective_routers)
        if self._web_started:
            await self._start_router_lifespans(name)
        self._sync_web_routes(name)

    def _register_mounts(self, name: str, mounts: list[Tuple[str, Path, str]]) -> None:
        self._mount_owners.setdefault(name, []).extend(mounts)
        self.plugin_static_mounts.extend(mounts)
        self._sync_web_routes(name)

    def _invalidate_web_openapi(self) -> None:
        if self._web_app is None:
            return
        self._web_app.openapi_schema = None
        self._web_app.state._openapi_latest_schema_ref = None
        schemas = getattr(self._web_app.state, "openapi_schemas", None)
        if isinstance(schemas, dict):
            schemas.clear()

    def _remove_web_routes(self, name: str) -> None:
        routes = self._mounted_routes.pop(name, [])
        if name not in self._router_owners:
            self._legacy_router_aliases.pop(name, None)
        if self._web_app is not None:
            self._web_app.router.routes[:] = [
                route for route in self._web_app.router.routes if route not in routes
            ]
            self._publish_legacy_router_aliases()
            self._invalidate_web_openapi()

    def _sync_web_routes(self, name: str) -> None:
        if self._web_app is None:
            return
        self._validate_web_routers()
        for owner in list(self._mounted_routes):
            self._remove_web_routes(owner)
        self._web_app.router.lifespan_context = self._web_lifespan

        for owner in dict.fromkeys([*self._router_owners, *self._mount_owners]):
            before = {id(route) for route in self._web_app.router.routes}
            try:
                for mount_base in self._plugin_ext_prefixes:
                    ext_prefix = plugin_ext_prefix(owner, mount_base=mount_base)
                    for router in self._router_owners.get(owner, []):
                        self._web_app.include_router(router, prefix=ext_prefix)
                for path, directory, mount_name in self._mount_owners.get(owner, []):
                    self._web_app.mount(
                        path, StaticFiles(directory=directory), name=mount_name
                    )
            finally:
                self._mounted_routes[owner] = [
                    route
                    for route in self._web_app.router.routes
                    if id(route) not in before
                ]
                self._invalidate_web_openapi()
                self._web_app.router.lifespan_context = self._web_lifespan
                self._web_app.router.on_startup[:] = self._web_startup_handlers
                self._web_app.router.on_shutdown[:] = self._web_shutdown_handlers
        self._publish_legacy_router_aliases()

    def _set_runtime_status(
        self,
        plugin_name: str,
        status: PluginStatus,
        *,
        error_message: str | None = None,
    ) -> None:
        observation = self._plugin_observations.setdefault(plugin_name, {})
        observation["last_transition_at"] = time.time()
        if status == "ERROR" and plugin_name not in self._unloading:
            self.access_policy.remove_owner(plugin_name)
            observation["load_failures"] = observation.get("load_failures", 0) + 1
            if self.diagnostic_failure is not None:
                self.diagnostic_failure(plugin_name, "load", None)
        elif status == "INCOMPATIBLE":
            self.access_policy.remove_owner(plugin_name)
        compat = self._api_compatibility.get(plugin_name)
        self._runtime_records[plugin_name] = PluginRuntime(
            plugin_name=plugin_name,
            status=status,
            module_name=f"bsm_plugins.{plugin_name}" if status == "LOADED" else None,
            error_message=error_message,
            plugin_api_version=compat.declared if compat else None,
            api_compatibility=compat.status if compat else "unknown",
            api_compatibility_message=compat.reason if compat else None,
        )

    @staticmethod
    def check_api_version_compatibility(declared: object) -> PluginApiCompatibility:
        """Evaluate a declared ``plugin_api_version`` specifier against core."""
        return check_plugin_api_compatibility(declared)

    def get_plugin_compatibility(self, plugin_name: str) -> dict[str, Any]:
        """Return API compatibility metadata and any runtime error message for a plugin."""
        compat = self._api_compatibility.get(plugin_name)
        runtime_record = self._runtime_records.get(plugin_name)
        return {
            "plugin_api_version": (
                compat.declared
                if compat is not None
                else (runtime_record.plugin_api_version if runtime_record else None)
            ),
            "api_compatibility": (
                compat.status
                if compat is not None
                else (runtime_record.api_compatibility if runtime_record else "unknown")
            ),
            "api_compatibility_message": (
                compat.reason
                if compat is not None
                else (
                    runtime_record.api_compatibility_message if runtime_record else None
                )
            ),
            "error_message": runtime_record.error_message if runtime_record else None,
        }

    def diagnostic_snapshot(
        self, *, event_activity, registered_providers: dict[str, int], managed_tasks
    ):
        """Expose owned plugin capabilities and lifecycle observations without exception text."""
        from ...diagnostics.models import PluginDiagnostic, PluginsDiagnostics

        names = sorted(self.state.plugins.plugins)
        result = []
        for name in names[:100]:
            owner = f"plugin:{name}"
            observation = self._plugin_observations.get(name, {})
            config = self.state.plugins.get(name)
            draining_owners = self._draining_plugins.get(name)
            is_draining = (name in self._unloading) or bool(
                draining_owners is not None
                and (
                    self.diagnostic_pending(name)
                    or any(self.events.owner_pending(o) for o in draining_owners)
                )
            )
            if draining_owners is not None and not is_draining:
                self._draining_plugins.pop(name, None)

            result.append(
                PluginDiagnostic(
                    name=name,
                    status=self.get_plugin_status(name),
                    generation=self.events.owner_generation(owner),
                    active_tasks=sum(
                        not task.done() for task in self.plugin_tasks.get(name, [])
                    ),
                    managed_tasks=sum(
                        task.owner == name
                        and task.status in {"queued", "running", "cancelling"}
                        for task in managed_tasks
                    ),
                    draining=is_draining,
                    version=config.version if config else None,
                    listeners=event_activity.subscriptions_by_owner.get(owner, 0),
                    workers=event_activity.workers_by_owner.get(owner, 0),
                    diagnostic_providers=registered_providers.get(owner, 0),
                    last_transition_at=observation.get("last_transition_at"),
                    load_failures=observation.get("load_failures", 0),
                    drain_failures=observation.get("drain_failures", 0),
                    last_drain_duration_ms=observation.get("last_drain_duration_ms"),
                )
            )
        return PluginsDiagnostics(
            plugins=result, total=len(names), truncated=len(names) > 100
        )

    def get_plugin_runtime(self, plugin_name: str) -> PluginRuntime:
        record = self._runtime_records.get(plugin_name) or PluginRuntime(
            plugin_name=plugin_name, status=self.get_plugin_status(plugin_name)
        )
        data = record.model_dump()
        data["registered_events"] = self.events.events_for_owner(
            f"plugin:{plugin_name}"
        )
        data["active_tasks"] = [
            task.get_name()
            for task in self.plugin_tasks.get(plugin_name, [])
            if not task.done()
        ]
        return PluginRuntime.model_validate(data)

    def get_plugin_status(self, plugin_name: str) -> PluginStatus:
        """Return the runtime status of a given plugin ('LOADED', 'DISABLED', 'ERROR', or
        'UNLOADED').
        """
        cfg = self.plugin_config.get(plugin_name)
        is_loaded = any(
            p.name == plugin_name
            or getattr(getattr(p, "api", None), "_plugin_name", None) == plugin_name
            for p in self.plugins
        )
        if is_loaded:
            return "LOADED"
        if plugin_name in self._runtime_records:
            return self._runtime_records[plugin_name].status
        if isinstance(cfg, dict):
            if cfg.get("status") in ("ERROR", "INCOMPATIBLE", "DISABLED", "UNLOADED"):
                return PluginRuntime(
                    plugin_name=plugin_name, status=cfg["status"]
                ).status
            if not cfg.get("enabled", False):
                return "DISABLED"
        return "UNKNOWN" if cfg is None else "UNLOADED"

    def get_plugin(self, plugin_name: str) -> Optional[PluginBase]:
        """Find a loaded or pending plugin instance by identifier or display name."""
        if plugin_name in self._pending_plugins:
            return self._pending_plugins[plugin_name]
        for p in self.plugins:
            api = getattr(p, "api", None)
            ident = getattr(api, "_plugin_name", None) or getattr(p, "name", None)
            if p.name == plugin_name or ident == plugin_name:
                return p
        return None

    async def unload_plugin_by_name(self, plugin_name: str) -> bool:
        """Measure owned drain work and retain failures without changing propagation."""
        started = time.monotonic()
        target = self.get_plugin(plugin_name)
        canonical_key = (
            getattr(getattr(target, "api", None), "_plugin_name", None)
            or getattr(target, "name", None)
            or plugin_name
        )
        unloading_keys = {plugin_name, canonical_key}
        self._unloading.update(unloading_keys)
        observation = self._plugin_observations.setdefault(canonical_key, {})
        try:
            result = await self._unload_plugin_by_name(plugin_name)
            if not result and self.get_plugin_status(canonical_key) == "ERROR":
                observation["drain_failures"] = observation.get("drain_failures", 0) + 1
                if self.diagnostic_failure is not None:
                    self.diagnostic_failure(canonical_key, "drain", None)
            return result
        except BaseException as error:
            observation["drain_failures"] = observation.get("drain_failures", 0) + 1
            if self.diagnostic_failure is not None:
                self.diagnostic_failure(canonical_key, "drain", error)
            raise
        finally:
            observation["last_drain_duration_ms"] = max(
                0, (time.monotonic() - started) * 1000
            )
            self._unloading.difference_update(unloading_keys)

    async def _unload_plugin_by_name(self, plugin_name: str) -> bool:
        """Unloads a single plugin by name, stopping its tasks and unregistering its listeners."""
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            target_instance = self._pending_plugins.get(plugin_name)
            for p in self.plugins:
                api = getattr(p, "api", None)
                ident = getattr(api, "_plugin_name", None) or getattr(p, "name", None)
                if p.name == plugin_name or ident == plugin_name:
                    target_instance = p
                    break

            if not target_instance:
                logger.warning("Plugin '%s' is not currently loaded.", plugin_name)
                if plugin_name in self.plugin_config:
                    self._set_runtime_status(plugin_name, "UNLOADED")
                return False

            plugin_key = (
                getattr(getattr(target_instance, "api", None), "_plugin_name", None)
                or target_instance.name
            )

            if asyncio.current_task() in self.plugin_tasks.get(plugin_key, []):
                raise RuntimeError("A plugin task cannot unload its own plugin.")
            self.diagnostic_cleanup(plugin_key)
            tasks_to_await = self.plugin_tasks.get(plugin_key, [])
            for task in tasks_to_await:
                task.cancel()
            current_loop = asyncio.get_running_loop()
            active_tasks = {
                task
                for task in tasks_to_await
                if not task.done() and task.get_loop() is current_loop
            }
            if active_tasks:
                timeout = self.settings.get("lifecycle.plugin_timeout_seconds", 10.0)
                _, pending = await asyncio.wait(active_tasks, timeout=timeout)
                if pending:
                    # Preserve the plugin and its modules until its tasks have exited.
                    raise TimeoutError(f"Plugin '{plugin_key}' tasks did not drain")
            self.plugin_tasks.pop(plugin_key, None)

            task_manager = self.task_manager_provider()
            if task_manager is not None:
                await task_manager.drain_plugin(plugin_key)

            unload_errors: list[Exception] = []
            try:
                timeout = self.settings.get("lifecycle.plugin_timeout_seconds", 10.0)
                async with asyncio.timeout(timeout):
                    for owner in self._event_owners(target_instance):
                        self.events.deactivate_owner(owner)
                        await self.events.drain_owner(owner, timeout)
                    await self.dispatch_event(target_instance, "on_unload")
            except Exception as e:
                unload_errors.append(e)
                log_operation_error(
                    logger,
                    "Error during on_unload for '%s': %s",
                    plugin_key,
                    e,
                    error=e,
                )

            owners = set(self._event_owners(target_instance))
            if self.diagnostic_pending(plugin_name) or any(
                self.events.owner_pending(owner) for owner in owners
            ):
                self._draining_plugins[plugin_name] = owners
                self._draining_plugins[plugin_key] = owners
            self.access_policy.remove_owner(plugin_key)
            self._pending_plugins.pop(plugin_key, None)
            if target_instance in self.plugins:
                self.plugins.remove(target_instance)

            try:
                await self._close_router_lifespan(plugin_key)
            except Exception as error:
                unload_errors.append(error)
                logger.exception("Router lifespan cleanup failed for %s", plugin_key)
            self._remove_web_routes(plugin_key)
            for router in self._router_owners.pop(plugin_key, []):
                if router in self.plugin_fastapi_routers:
                    self.plugin_fastapi_routers.remove(router)
            self._legacy_router_aliases.pop(plugin_key, None)
            for mount in self._mount_owners.pop(plugin_key, []):
                if mount in self.plugin_static_mounts:
                    self.plugin_static_mounts.remove(mount)

            self._sync_web_routes(plugin_key)
            for owner in self._event_owners(target_instance):
                self.events.remove_owner(owner)
                scheduler = self.scheduler_provider()
                if scheduler is not None:
                    scheduler.tasks.remove_owner(owner)
                    if hasattr(scheduler, "targets"):
                        scheduler.targets.remove_owner(owner)

            cm = self.connection_manager_provider()
            if cm is not None:
                cm.unregister_plugin_providers(plugin_key)
                cm.unregister_plugin_providers(target_instance.name)
                cm.unregister_plugin_providers(plugin_name)
            self.unregister_player_profile_providers(plugin_key)
            self.unregister_player_profile_providers(target_instance.name)
            self.unregister_player_profile_providers(plugin_name)

            self._granted_permissions.pop(plugin_key, None)
            self._loader.purge_plugin_modules(plugin_key)

            if plugin_key in self.plugin_config:
                self._set_runtime_status(plugin_key, "UNLOADED")

            if unload_errors and self._shutdown_started:
                raise ExceptionGroup(
                    f"Plugin '{plugin_key}' cleanup failed", unload_errors
                )
            if unload_errors:
                self._set_runtime_status(plugin_key, "ERROR")
                return False
            logger.debug("Plugin '%s' unloaded successfully.", plugin_key)
            return True

    def register_player_profile_provider(
        self,
        *,
        plugin_name: str,
        provider_name: str,
        handler: Callable[..., Any],
        title: str = "",
        description: str = "",
        timeout_seconds: float = 5.0,
    ) -> None:
        """Register an asynchronous player profile section provider for a plugin."""
        if not inspect.iscoroutinefunction(handler):
            raise ValueError(
                f"Player profile provider '{plugin_name}:{provider_name}' must be an async function."
            )
        clean_name = provider_name.strip()
        if not clean_name:
            raise ValueError("Player profile provider name cannot be empty.")
        key = f"{plugin_name}:{clean_name}"
        self._player_profile_providers[key] = {
            "plugin_name": plugin_name,
            "provider_name": clean_name,
            "title": title.strip() or clean_name.replace("_", " ").title(),
            "description": description.strip() or None,
            "timeout_seconds": max(0.1, float(timeout_seconds)),
            "handler": handler,
        }

    def unregister_player_profile_providers(self, plugin_name: str) -> None:
        """Remove all player profile providers owned by ``plugin_name``."""
        to_remove = [
            key
            for key, entry in self._player_profile_providers.items()
            if entry.get("plugin_name") == plugin_name
        ]
        for key in to_remove:
            self._player_profile_providers.pop(key, None)

    async def collect_player_profile_sections(
        self, player: Any
    ) -> list[dict[str, Any]]:
        """Invoke registered player profile providers with timeout and error isolation."""
        sections: list[dict[str, Any]] = []
        providers = list(self._player_profile_providers.values())
        for entry in providers:
            handler = entry["handler"]
            timeout = float(entry.get("timeout_seconds", 5.0))
            plugin_name = str(entry["plugin_name"])
            provider_name = str(entry["provider_name"])
            try:
                raw = await asyncio.wait_for(handler(player), timeout=timeout)
            except asyncio.TimeoutError:
                logger.warning(
                    "Player profile provider '%s:%s' timed out after %.1fs.",
                    plugin_name,
                    provider_name,
                    timeout,
                )
                continue
            except Exception as exc:
                logger.warning(
                    "Player profile provider '%s:%s' failed: %s",
                    plugin_name,
                    provider_name,
                    exc,
                )
                continue
            if raw is None:
                continue
            if not isinstance(raw, dict):
                logger.warning(
                    "Player profile provider '%s:%s' returned %s instead of dict; skipping.",
                    plugin_name,
                    provider_name,
                    type(raw).__name__,
                )
                continue
            if not raw:
                continue
            if len(raw) > 50:
                logger.warning(
                    "Player profile provider '%s:%s' returned %d keys (max 50); truncating.",
                    plugin_name,
                    provider_name,
                    len(raw),
                )
                raw = dict(list(raw.items())[:50])
            sections.append(
                {
                    "plugin_name": plugin_name,
                    "provider_name": provider_name,
                    "title": entry["title"],
                    "description": entry["description"],
                    "data": raw,
                }
            )
        return sections

    def _can_replace_plugin(self, plugin_name: str) -> bool:
        owners = self._draining_plugins.get(plugin_name, set())
        if self.diagnostic_pending(plugin_name) or any(
            self.events.owner_pending(owner) for owner in owners
        ):
            self._set_runtime_status(plugin_name, "ERROR")
            logger.warning(
                "Plugin '%s' is still draining its old event generation", plugin_name
            )
            return False
        self._draining_plugins.pop(plugin_name, None)
        return True

    async def load_plugin_by_name(self, plugin_name: str) -> bool:
        """Load and initializes a single plugin by name if discoverable."""
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            if self._shutdown_started:
                raise RuntimeError("Cannot start plugins during shutdown.")
            if not self._can_replace_plugin(plugin_name):
                return False
            for p in self.plugins:
                api = getattr(p, "api", None)
                ident = getattr(api, "_plugin_name", None) or getattr(p, "name", None)
                if p.name == plugin_name or ident == plugin_name:
                    logger.debug("Plugin '%s' is already loaded.", plugin_name)
                    return True

            path = await run_in_thread(self._find_plugin_path, plugin_name)
            if not path:
                logger.error(
                    "Cannot load plugin '%s': File or directory not found.", plugin_name
                )
                if plugin_name in self.plugin_config:
                    self._set_runtime_status(plugin_name, "ERROR")
                return False

            p_class = await run_in_thread(
                self._get_plugin_class_from_path, path, plugin_name
            )
            if not p_class:
                logger.error(
                    "Cannot load plugin '%s': No PluginBase subclass found.",
                    plugin_name,
                )
                self._api_compatibility.pop(plugin_name, None)
                if plugin_name in self.plugin_config:
                    self._set_runtime_status(
                        plugin_name,
                        "ERROR",
                        error_message="Plugin failed to import or no PluginBase subclass was found.",
                    )
                return False

            try:
                validate_plugin_version(getattr(p_class, "version", None))
            except ValueError as error:
                logger.error("Cannot load plugin '%s': %s", plugin_name, error)
                self._discovered_classes.pop(plugin_name, None)
                self._loader.purge_plugin_modules(plugin_name)
                if plugin_name in self.plugin_config:
                    self._set_runtime_status(
                        plugin_name, "ERROR", error_message=str(error)
                    )
                return False

            compat = check_plugin_api_compatibility(
                getattr(p_class, "plugin_api_version", None)
            )
            self._api_compatibility[plugin_name] = compat
            if not compat.compatible:
                logger.error("Cannot load plugin '%s': %s", plugin_name, compat.reason)
                self._incompatible_plugins.add(plugin_name)
                self._discovered_classes.pop(plugin_name, None)
                self._loader.purge_plugin_modules(plugin_name)
                if plugin_name in self.plugin_config:
                    self._set_runtime_status(
                        plugin_name, "INCOMPATIBLE", error_message=compat.reason
                    )
                return False
            self._incompatible_plugins.discard(plugin_name)
            if compat.deprecated_legacy:
                logger.warning(
                    "Plugin '%s' does not declare 'plugin_api_version'; defaulting "
                    "to legacy '%s' compatibility (core Plugin API %s).",
                    plugin_name,
                    compat.effective_specifier,
                    PLUGIN_API_VERSION,
                )

            if not self._register_settings_models(plugin_name, p_class):
                self._loader.purge_plugin_modules(plugin_name)
                if plugin_name in self.plugin_config:
                    self._set_runtime_status(
                        plugin_name,
                        "ERROR",
                        error_message="Failed to register plugin settings models.",
                    )
                return False
            self._discovered_classes[plugin_name] = p_class
            await self._reconcile_plugin_settings(target_plugin=plugin_name)
            instance = None
            try:
                plugin_logger = logging.getLogger(f"plugin.{plugin_name}")
                self.events.open_owner(f"plugin:{plugin_name}")
                api_instance = self.api_factory(plugin_name)

                with use_plugin_ext_prefix(self._primary_plugin_ext_prefix):
                    instance = p_class(plugin_name, api_instance, plugin_logger)
                self._pending_plugins[plugin_name] = instance
                self._validate_plugin_permissions(plugin_name, instance, plugin_logger)
                task_manager = self.task_manager_provider()
                if task_manager is not None:
                    task_manager.allow_plugin(plugin_name)

                for _, method in inspect.getmembers(
                    instance, predicate=inspect.ismethod
                ):
                    event_names = getattr(method, "_app_event_names", None) or (
                        [getattr(method, "_app_event_name", None)]
                        if getattr(method, "_app_event_name", None)
                        else []
                    )
                    for event_name in event_names:
                        instance.api.events.listen(
                            event_name,
                            method,
                            priority=getattr(method, "_app_event_priority", 0),
                            **getattr(method, "_app_event_options", {}),
                        )

                if plugin_name in self.credentials_models:
                    await instance.ensure_plugin_credentials()

                await self.dispatch_event(instance, "on_load")
                await self._register_plugin_extensions(
                    plugin_name, instance, warn_invalid_mounts=False
                )

                self._start_plugin_task_loops(plugin_name, instance)

                self.plugins.append(instance)
                for owner in self._event_owners(instance):
                    self.events.activate_owner(owner)
                self._pending_plugins.pop(plugin_name, None)
                if plugin_name in self.plugin_config:
                    self._set_runtime_status(plugin_name, "LOADED")
                logger.debug("Plugin '%s' loaded successfully.", plugin_name)
                return True
            except BaseException as e:
                if instance is not None:
                    await self.unload_plugin_by_name(plugin_name)
                else:
                    self.events.remove_owner(f"plugin:{plugin_name}")
                    self._loader.purge_plugin_modules(plugin_name)
                if not isinstance(e, Exception):
                    raise
                log_operation_error(
                    logger, "Failed to load plugin '%s': %s", plugin_name, e, error=e
                )
                if plugin_name in self.plugin_config:
                    self._set_runtime_status(plugin_name, "ERROR", error_message=str(e))
                return False

    def is_plugin_active_or_owned(self, plugin_name: str) -> bool:
        """Return ``True`` if ``plugin_name`` is loaded, loading, unloading, or draining.

        Matches identifiers case-insensitively so differently capitalized paths
        cannot bypass ownership checks on case-insensitive filesystems.
        """
        canonical = plugin_name.strip()
        if not canonical:
            return False
        canonical_lower = canonical.lower()
        if any(k.lower() == canonical_lower for k in self._pending_plugins):
            return True
        if any(k.lower() == canonical_lower for k in self._unloading):
            return True
        for plugin in self.plugins:
            owner_name = getattr(
                getattr(plugin, "api", None), "_plugin_name", None
            ) or getattr(plugin, "name", None)
            if (
                isinstance(owner_name, str) and owner_name.lower() == canonical_lower
            ) or (
                isinstance(getattr(plugin, "name", None), str)
                and plugin.name.lower() == canonical_lower
            ):
                return True
        for inst in self._pending_plugins.values():
            owner_name = getattr(
                getattr(inst, "api", None), "_plugin_name", None
            ) or getattr(inst, "name", None)
            if (
                isinstance(owner_name, str) and owner_name.lower() == canonical_lower
            ) or (
                isinstance(getattr(inst, "name", None), str)
                and inst.name.lower() == canonical_lower
            ):
                return True
        for key, draining_owners in list(self._draining_plugins.items()):
            if key.lower() != canonical_lower:
                continue
            still_draining = self.diagnostic_pending(key) or any(
                self.events.owner_pending(o) for o in draining_owners
            )
            if still_draining:
                return True
            self._draining_plugins.pop(key, None)
        return False

    @asynccontextmanager
    async def guard_plugin_data_purge(self, plugin_name: str) -> AsyncIterator[None]:
        """Hold the plugin lifecycle lock and reject purging an owned or active plugin."""
        async with self._lifecycle_lock:
            if self.is_plugin_active_or_owned(plugin_name):
                raise UserInputError(
                    f"Cannot purge data for active plugin '{plugin_name}'. Disable or unload it first."
                )
            yield

    async def reload_plugin(self, plugin_name: str) -> bool:
        """Reloads a single plugin by name."""
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            if self._shutdown_started:
                raise RuntimeError("Cannot start plugins during shutdown.")
            logger.info("Reloading plugin '%s'...", plugin_name)
            loaded = (
                any(
                    (
                        getattr(getattr(plugin, "api", None), "_plugin_name", None)
                        or plugin.name
                    )
                    == plugin_name
                    for plugin in self.plugins
                )
                or plugin_name in self._pending_plugins
            )
            if loaded and not await self.unload_plugin_by_name(plugin_name):
                return False
            return await self.load_plugin_by_name(plugin_name)

    async def enable_plugin(
        self, plugin_name: str, load_immediately: bool = True
    ) -> bool:
        """Enables a plugin in config and optionally loads it immediately."""
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            if self._shutdown_started:
                raise RuntimeError("Cannot start plugins during shutdown.")
            await self._synchronize_config_with_disk()
            if plugin_name not in self.plugin_config:
                logger.error("Cannot enable unknown plugin '%s'.", plugin_name)
                return False

            if plugin_name in self._incompatible_plugins:
                compat = self._api_compatibility.get(plugin_name)
                logger.error(
                    "Cannot enable incompatible plugin '%s': %s",
                    plugin_name,
                    compat.reason if compat else "incompatible Plugin API version",
                )
                return False

            self.plugin_config[plugin_name]["enabled"] = True
            await self._save_config()

            if load_immediately:
                return await self.load_plugin_by_name(plugin_name)
            self._set_runtime_status(plugin_name, "UNLOADED")
            return True

    async def disable_plugin(
        self, plugin_name: str, unload_immediately: bool = True
    ) -> bool:
        """Disables a plugin in config and optionally unloads it immediately."""
        self._check_lifecycle_task()
        async with self._lifecycle_lock:
            await self._synchronize_config_with_disk()
            if plugin_name not in self.plugin_config:
                logger.error("Cannot disable unknown plugin '%s'.", plugin_name)
                return False

            self.plugin_config[plugin_name]["enabled"] = False
            await self._save_config()

            if unload_immediately and self.get_plugin(plugin_name) is not None:
                unloaded = await self.unload_plugin_by_name(plugin_name)
                if not unloaded:
                    return False
            if (
                plugin_name not in self._discovery_failed_plugins
                and plugin_name not in self._incompatible_plugins
            ):
                self._set_runtime_status(plugin_name, "DISABLED")
            return True
