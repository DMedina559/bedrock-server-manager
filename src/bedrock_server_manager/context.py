# src/bedrock_server_manager/context.py
"""Define the central application context."""

from __future__ import annotations

import asyncio
import os
import platform
import time
from collections.abc import Sequence
from logging import getLogger
from typing import TYPE_CHECKING, Any, Dict, Optional

from sqlalchemy import inspect, select

from .error import (
    AppFileNotFoundError,
    BSMError,
    ConfigurationError,
    ResourceNotFoundError,
)
from .services.lifecycle import LifecyclePhase, is_application_ready, run_stage

logger = getLogger(__name__)

if TYPE_CHECKING:
    from asyncio import AbstractEventLoop

    from .bedrock.process_manager import BedrockProcessManager
    from .bedrock.server_instance import BedrockServer
    from .config.settings import Settings
    from .credentials.service import CredentialsService
    from .db.database import Database
    from .db.storage import Storage
    from .diagnostics.service import Diagnostics
    from .events import EventBus
    from .events.operations import OperationService
    from .marketplace.service import MarketplaceService
    from .plugins.bridge.api_bridge import AppAPI
    from .plugins.host.plugin_manager import PluginManager
    from .services.auth.user_service import UserService
    from .services.metrics_service import MetricsService, ResourceMonitor
    from .services.plugin_service import PluginService
    from .services.server_service import ServerService
    from .services.settings_service import SettingsService
    from .services.tasks.task_service import TaskManager
    from .state.app_state import AppState
    from .web.hosting.runtime import WebRuntime
    from .web.realtime.log_streamer import LogStreamer
    from .web.realtime.websocket_manager import ConnectionManager


class AppContext:
    """
    A context object that holds application-wide instances and caches.
    """

    def __init__(
        self,
        config_dir: Optional[str] = None,
        data_dir: Optional[str] = None,
        db_url: Optional[str] = None,
        log_level: Optional[str] = None,
    ):
        """Initialize the AppContext."""

        self._explicit_config_dir: Optional[str] = config_dir
        self._explicit_data_dir: Optional[str] = data_dir
        self._explicit_db_url: Optional[str] = db_url
        self._explicit_log_level: Optional[str] = log_level
        self._config_dir: Optional[str] = config_dir
        self._data_dir: Optional[str] = data_dir
        self._log_dir: Optional[str] = None
        self._db_url: Optional[str] = db_url
        self._log_level: Optional[str] = log_level
        self._settings: Optional["Settings"] = None
        self._db: Optional["Database"] = None
        self._state: Optional["AppState"] = None
        self._storage: Optional["Storage"] = None
        self._bedrock_process_manager: Optional["BedrockProcessManager"] = None
        self._plugin_manager: Optional["PluginManager"] = None
        self._task_manager: Optional["TaskManager"] = None
        self._connection_manager: Optional["ConnectionManager"] = None
        from .scheduler.service import Scheduler

        self.scheduler = Scheduler(self)
        self._metrics_service: Optional["MetricsService"] = None
        self._resource_monitor: Optional["ResourceMonitor"] = None
        self._log_streamer: Optional["LogStreamer"] = None
        self._api: Optional["AppAPI"] = None
        self._events: EventBus | None = None
        self._diagnostics: Diagnostics | None = None
        self._web_runtime: WebRuntime | None = None

        self.loop: Optional["AbstractEventLoop"] = None
        self._shutdown_task: asyncio.Task[None] | None = None
        self.lifecycle_phase = LifecyclePhase.STOPPED
        self._startup_task: asyncio.Task[None] | None = None
        self._started_components: set[str] | None = None
        self._startup_failed = False
        self._lifecycle_tasks: set[asyncio.Task] = set()

        self._servers: Dict[str, "BedrockServer"] = {}
        self.stopped_running_servers: list[str] = []
        self._pending_server_restores: list[str] = []
        self._restore_servers_task: asyncio.Task[None] | None = None
        self.splash_txt: Optional[str] = None
        self._needs_setup: Optional[bool] = None

        self._pre_app_config_cache: Optional[Dict[str, Any]] = None
        self._settings_service: Optional["SettingsService"] = None
        self._server_service: Optional["ServerService"] = None
        self._plugin_service: Optional["PluginService"] = None
        self._user_service: Optional["UserService"] = None
        self._access_service = None
        self._session_service = None
        self._trusted_device_service = None
        self._credentials: Optional["CredentialsService"] = None
        self._marketplace: Optional["MarketplaceService"] = None

    async def load(self):
        """Load the application context by initializing the settings, AppState, and
        Storage.
        """
        from . import api  # noqa: F401
        from .config.settings import Settings
        from .db.storage import Storage
        from .state.app_state import AppState

        if self.lifecycle_phase in {
            LifecyclePhase.STARTING,
            LifecyclePhase.READY,
            LifecyclePhase.STOPPING,
        }:
            raise RuntimeError("Cannot reload context while its runtime is active.")
        if any(not task.done() for task in self._lifecycle_tasks):
            raise RuntimeError("Cannot reload while lifecycle work is still running.")
        if self._events is not None and self._events.has_pending_work:
            raise RuntimeError("Cannot reload while event work is still running.")
        if (
            self._plugin_manager is not None
            and self._plugin_manager.has_pending_lifespans
        ):
            raise RuntimeError(
                "Cannot reload while plugin router work is still running."
            )
        if (
            self._plugin_manager is not None
            and self._plugin_manager.has_pending_plugin_tasks
        ):
            raise RuntimeError("Cannot reload while plugin tasks are still running.")
        if self._diagnostics is not None and self._diagnostics.has_pending_providers:
            raise RuntimeError(
                "Cannot reload while diagnostic providers are still running."
            )
        if self._shutdown_task is not None:
            for name in (
                "_task_manager",
                "_plugin_manager",
                "_bedrock_process_manager",
                "_metrics_service",
                "_resource_monitor",
                "_log_streamer",
                "_connection_manager",
                "_player_identity_writer",
                "_events",
                "_api",
                "_diagnostics",
                "_marketplace",
            ):
                setattr(self, name, None)
            from .scheduler.service import Scheduler

            self.scheduler = Scheduler(self)
            self._servers.clear()
            self.stopped_running_servers.clear()
            self._pending_server_restores.clear()
            self._restore_servers_task = None
            self._shutdown_task = None
            self._startup_task = None
            self._started_components = None
            self._startup_failed = False
            self.lifecycle_phase = LifecyclePhase.STOPPED
        self.db.initialize()

        self._storage = Storage(db=self.db, data_dir=self.data_dir)
        self._storage.on_player_renames = self._handle_player_renames
        self._storage.on_player_first_joins = self._handle_player_first_joins
        self._state = AppState()
        self._settings_service = None
        self._server_service = None
        self._plugin_service = None
        self._user_service = None
        self._access_service = None
        self._session_service = None
        self._trusted_device_service = None
        self._credentials = None
        legacy_web = self.pre_app_config.get("web")
        if isinstance(legacy_web, dict) and "cors_origins" in legacy_web:
            from .services.settings_service import migrate_bootstrap_cors

            await migrate_bootstrap_cors(self._storage, legacy_web["cors_origins"])
        if self._settings is not None:
            self._settings.app_context = self
        else:
            self._settings = Settings(
                config_dir=self.config_dir,
                data_dir=self.data_dir,
                app_context=self,
            )
        await self._settings.load()

        from .credentials.jwt import signing_key

        await signing_key(self._settings, create=False)

        from .api import system as system_api
        from .diagnostics.composition import configure_diagnostics
        from .models.system import GetApplicationHealthRequest
        from .scheduler import engine as _scheduler_engine  # noqa: F401

        if self._diagnostics is not None:
            await self._diagnostics.close()
        self._diagnostics = configure_diagnostics(
            self,
            health_provider=lambda: system_api.get_application_health(
                GetApplicationHealthRequest(), app_context=self
            ),
        )
        self._storage.diagnostics = self._diagnostics

        from .config.splash_text import get_splash_text

        self.splash_txt = get_splash_text()

    async def reload(self):
        """
        Reloads the application context by reloading settings and all components.
        """
        self._pre_app_config_cache = None
        self._needs_setup = None
        self._config_dir = self._explicit_config_dir
        self._data_dir = self._explicit_data_dir
        self._db_url = self._explicit_db_url
        self._log_level = self._explicit_log_level
        self._log_dir = None

        from .logging import apply_logging_config

        cfg = self.pre_app_config
        apply_logging_config(
            logging_level=str(cfg.get("logging_level", "DEBUG")),
            console_logging_level=str(cfg.get("console_logging_level", "INFO")),
            log_max_bytes=int(cfg["log_max_bytes"]) if "log_max_bytes" in cfg else None,
            log_backup_count=(
                int(cfg["log_backup_count"]) if "log_backup_count" in cfg else None
            ),
        )

        await self.settings.reload()

        if self._plugin_manager is not None:
            await self._plugin_manager.reload()

        if self._resource_monitor is not None:
            await self._resource_monitor.shutdown()
            self._resource_monitor.start()

        if self._log_streamer is not None:
            await self._log_streamer.shutdown()
            self._log_streamer.start()

    def clone_for_restart(self) -> "AppContext":
        """Create a fresh context preserving explicit bootstrap overrides for a new runtime generation."""
        return AppContext(
            config_dir=self._config_dir,
            data_dir=self._data_dir,
            db_url=self._db_url,
            log_level=self._log_level,
        )

    async def _snapshot_running_servers(self) -> list[str]:
        """Capture managed servers that are running or awaiting post-restart restoration."""
        running: list[str] = []
        if self._bedrock_process_manager is not None:
            for server_name, server in list(
                self._bedrock_process_manager.servers.items()
            ):
                if server.process.intentionally_stopped:
                    continue
                try:
                    if await server.is_running():
                        running.append(server_name)
                except Exception:
                    logger.warning(
                        "Could not inspect running state of '%s' before shutdown.",
                        server_name,
                        exc_info=True,
                    )
        for server_name in list(self._pending_server_restores):
            if server_name not in running:
                running.append(server_name)
        return running

    def start_server_restoration(
        self,
        server_names: Sequence[str],
        *,
        restart_id: str | None = None,
    ) -> asyncio.Task[None] | None:
        """Schedule best-effort restoration of servers running before a web runtime restart."""
        unique_names = list(dict.fromkeys(server_names))
        if not unique_names:
            return None
        self._pending_server_restores = unique_names
        task = asyncio.create_task(
            self._restore_servers(unique_names, restart_id=restart_id),
            name="runtime-restore-servers",
        )
        self._restore_servers_task = task
        return task

    async def _restore_servers(
        self,
        server_names: list[str],
        *,
        restart_id: str | None = None,
    ) -> None:

        started = time.monotonic()
        max_concurrent = max(
            1, int(self.settings.get("scheduler.max_concurrent_servers", 4))
        )
        semaphore = asyncio.Semaphore(max_concurrent)
        failures: list[str] = []
        cancelled = False

        async def _restore_one(name: str) -> None:
            async with semaphore:
                if self.lifecycle_phase != LifecyclePhase.READY:
                    return
                item_started = time.monotonic()
                try:
                    if self.state.servers.get(name) is None:
                        logger.warning(
                            "Skipping post-restart restore for unregistered server '%s'.",
                            name,
                        )
                        if name in self._pending_server_restores:
                            self._pending_server_restores.remove(name)
                        return
                    response = await self.api.server.start({"server_name": name})
                    if response.outcome == "already_running":
                        server = self.get_server(name, require_installation=False)
                        await self.bedrock_process_manager.add_server(server)
                    if name in self._pending_server_restores:
                        self._pending_server_restores.remove(name)
                    logger.info("Restored server '%s' after web runtime restart.", name)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    failures.append(name)
                    if name in self._pending_server_restores:
                        self._pending_server_restores.remove(name)
                    logger.error(
                        "Failed to restore server '%s' after web runtime restart: %s",
                        name,
                        error,
                        exc_info=True,
                    )
                    if self._diagnostics is not None and self._diagnostics.accepting:
                        self._diagnostics.record(
                            "runtime",
                            "restore_server",
                            started=item_started,
                            error=error,
                            owner=name,
                            operation_id=restart_id,
                            code="runtime_restore_server_failed",
                        )

        try:
            await asyncio.gather(*(_restore_one(name) for name in server_names))
        except asyncio.CancelledError:
            cancelled = True
            logger.info("Post-restart server restoration cancelled during shutdown.")
            raise
        finally:
            if self._diagnostics is not None and self._diagnostics.accepting:
                if cancelled:
                    self._diagnostics.record(
                        "runtime",
                        "restore_servers",
                        started=started,
                        error=asyncio.CancelledError(),
                        operation_id=restart_id,
                        code="runtime_restore_servers_cancelled",
                    )
                else:
                    self._diagnostics.record(
                        "runtime",
                        "restore_servers",
                        started=started,
                        error=(
                            RuntimeError(
                                f"Failed to restore {len(failures)} server(s): {', '.join(failures)}"
                            )
                            if failures
                            else None
                        ),
                        operation_id=restart_id,
                        code=(
                            "runtime_restore_servers_partial"
                            if failures
                            else "runtime_restore_servers_completed"
                        ),
                    )

    async def flush(self):
        """
        Flushes any unpersisted application state to storage.
        """
        if self._storage and self._state:
            await self._storage.flush(self._state)

    async def startup(self) -> None:
        """Start runtime dependencies once; roll back partial startup on failure."""
        if self.lifecycle_phase == LifecyclePhase.READY:
            return
        if (
            self._shutdown_task is not None
            or self.lifecycle_phase == LifecyclePhase.FAILED
        ):
            raise RuntimeError("Reload the context before restarting its runtime.")
        if self._startup_task is None:
            self._startup_task = asyncio.create_task(
                self._startup_components(), name="application-startup"
            )
        await self._startup_task

    async def _startup_components(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.lifecycle_phase = LifecyclePhase.STARTING
        if self._diagnostics is not None:
            self._diagnostics.start()
        self._started_components = set()
        timeout = self.settings.get("lifecycle.startup_timeout_seconds", 30.0)
        grace = self.settings.get("lifecycle.cancellation_grace_seconds", 2.0)

        async def startup_hooks() -> None:

            from .config.const import GUARD_VARIABLE

            if not os.environ.get(GUARD_VARIABLE):
                await self.events.emit("on_manager_startup", public=False)

        async def recover_backups() -> None:
            for name in self.state.servers.servers:
                try:
                    await self.get_server(
                        name, require_installation=False
                    ).backups.recover_pending_restore()
                except Exception:
                    logger.warning(
                        "Restore recovery for '%s' requires attention; the server remains blocked from starting.",
                        name,
                        exc_info=True,
                    )

        steps = (
            ("authentication retention", lambda: self.session_service.start()),
            ("backup recovery", recover_backups),
            ("plugins", lambda: self.plugin_manager.load_plugins()),
            ("servers", lambda: self.bedrock_process_manager.start()),
            (
                "server discovery",
                lambda: self.api.application.update_server_statuses(request={}),
            ),
            ("resources", lambda: self.resource_monitor.start()),
            ("metrics", lambda: self.metrics_service.start()),
            ("scheduler", lambda: self.scheduler.start()),
            ("metrics readiness", lambda: self.metrics_service.snapshot()),
            (
                "startup hooks",
                startup_hooks,
            ),
            ("plugin tasks", lambda: self.plugin_manager.start_plugin_tasks()),
            ("logs", lambda: self.log_streamer.start()),
        )
        try:
            for name, action in steps:
                self._started_components.add(name)
                await run_stage(
                    f"start {name}",
                    action,
                    timeout,
                    grace,
                    owned_tasks=self._lifecycle_tasks,
                    diagnostics=self._diagnostics,
                )
            self.lifecycle_phase = LifecyclePhase.READY
            self.scheduler._wake.set()
            logger.info("Application runtime ready.")
        except BaseException as error:
            self._startup_failed = True
            try:
                await self.shutdown()
            except BaseException as cleanup_error:
                error.add_note(f"Startup rollback also failed: {cleanup_error}")
                logger.error("Startup rollback failed.", exc_info=True)
            self.lifecycle_phase = LifecyclePhase.FAILED
            raise

    async def shutdown(self) -> None:
        """Finish cleanup before propagating cancellation to the caller."""
        startup = self._startup_task
        if (
            startup is not None
            and not startup.done()
            and startup is not asyncio.current_task()
        ):
            startup.cancel()
            await asyncio.wait(
                {startup},
                timeout=self.settings.get("lifecycle.shutdown_timeout_seconds", 15.0),
            )
            if not startup.done():
                raise TimeoutError("Application startup did not stop before shutdown.")
            if not startup.cancelled():
                startup.exception()
        task = self._shutdown_task
        if (
            task is not None
            and task.done()
            and not task.cancelled()
            and task.exception() is not None
            and self._db is not None
            and self._db.engine is not None
        ):
            if any(not pending.done() for pending in self._lifecycle_tasks):
                task.result()
            task = None
        if task is asyncio.current_task():
            raise RuntimeError(
                "Application cleanup cannot recursively shut down itself."
            )
        if task is None:
            task = asyncio.create_task(
                self._shutdown_components(), name="application-shutdown"
            )
            self._shutdown_task = task
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def _shutdown_components(self) -> None:
        """Quiesce producers, drain operations, and persist state before disposal."""
        errors: list[Exception] = []
        self.lifecycle_phase = LifecyclePhase.STOPPING
        logger.info("Application runtime stopping.")
        timeout = self.settings.get("lifecycle.shutdown_timeout_seconds", 15.0)
        grace = self.settings.get("lifecycle.cancellation_grace_seconds", 2.0)
        started = self._started_components

        async def stop(name: str, action: Any, deadline: float = timeout) -> None:
            try:
                await run_stage(
                    name,
                    action,
                    deadline,
                    grace,
                    owned_tasks=self._lifecycle_tasks,
                    diagnostics=self._diagnostics if name != "close database" else None,
                )
            except (Exception, asyncio.CancelledError) as error:
                failure = (
                    error
                    if isinstance(error, Exception)
                    else RuntimeError(f"{name} cancelled")
                )
                errors.append(failure)
                if any(not task.done() for task in self._lifecycle_tasks):
                    self.lifecycle_phase = LifecyclePhase.FAILED
                    logger.error(
                        "Shutdown paused while lifecycle work drains; dependencies remain available."
                    )
                    raise ExceptionGroup("Application shutdown failed", errors)

        if self._task_manager is not None:
            self._task_manager.begin_shutdown()
        # Observers release process and websocket dependencies before teardown.
        for name, component in (
            ("authentication retention", self._session_service),
            ("scheduler", self.scheduler),
            ("metrics", self._metrics_service),
            ("resources", self._resource_monitor),
            ("logs", self._log_streamer),
        ):
            if component is not None and (started is None or name in started):
                await stop(f"stop {name}", component.shutdown)
        if self._bedrock_process_manager is not None and (
            started is None or "servers" in started
        ):
            await stop("quiesce servers", self._bedrock_process_manager.quiesce)
        if self._plugin_manager is not None and (
            started is None or "plugins" in started
        ):
            await stop("quiesce plugins", self._plugin_manager.quiesce)
        if self._task_manager is not None:
            await stop(
                "drain operations",
                self._task_manager.shutdown,
                self.settings.get("lifecycle.task_drain_timeout_seconds", 30.0),
            )
        if (
            self._restore_servers_task is not None
            and not self._restore_servers_task.done()
        ):
            self._restore_servers_task.cancel()
            restore_task = self._restore_servers_task
            await stop(
                "cancel server restoration",
                lambda: asyncio.gather(restore_task, return_exceptions=True),
            )
        skip_server_teardown = (
            self._web_runtime is not None
            and self._web_runtime.reload_enabled
            and not self._web_runtime.snapshot().shutdown_requested
        )
        if skip_server_teardown:
            self.stopped_running_servers = []
            logger.info(
                "Reload mode active; skipping managed Bedrock server teardown during worker reload."
            )
        else:
            self.stopped_running_servers = await self._snapshot_running_servers()
            # Priority 2: stop managed servers and drain their process workers while
            # plugins, event listeners, and WebSocket transports are still active.
            if self._bedrock_process_manager is not None and (
                started is None or "servers" in started
            ):
                server_stop_deadline = max(
                    timeout,
                    float(
                        self.settings.get("lifecycle.server_stop_timeout_seconds", 10.0)
                    )
                    + float(
                        self.settings.get("lifecycle.output_drain_timeout_seconds", 2.0)
                    )
                    + 10.0,
                )
                await stop(
                    "stop servers",
                    self._bedrock_process_manager.shutdown,
                    server_stop_deadline,
                )
        for server in list(self._servers.values()):
            await stop(f"drain process {server.server_name}", server.process.drain)
        if any(server.process.has_pending_work for server in self._servers.values()):
            self.lifecycle_phase = LifecyclePhase.FAILED
            raise ExceptionGroup(
                "Application shutdown paused; process workers remain active",
                errors or [RuntimeError("Process workers are still draining.")],
            )
        # Priority 3: unload plugins and flush queued identities before closing events.
        if self._plugin_manager is not None and (
            started is None or "plugins" in started
        ):
            await stop("unload plugins", self._plugin_manager.shutdown)
            if self._plugin_manager.has_pending_plugin_tasks:
                self.lifecycle_phase = LifecyclePhase.FAILED
                errors.append(RuntimeError("Plugin tasks are still draining."))
                raise ExceptionGroup("Application shutdown failed", errors)
            if self._plugin_manager.has_pending_lifespans:
                self.lifecycle_phase = LifecyclePhase.FAILED
                errors.append(
                    RuntimeError("Plugin router lifespans are still draining.")
                )
                raise ExceptionGroup("Application shutdown failed", errors)
        if getattr(self, "_player_identity_writer", None) is not None:
            await stop("flush player identities", self._player_identity_writer.shutdown)
        # Priority 4: drain event bus while WebSocket transports are still open.
        if self._events is not None:
            await stop("drain events", self._events.close)
            if self._events.has_pending_work:
                self.lifecycle_phase = LifecyclePhase.FAILED
                errors.append(RuntimeError("Event workers are still draining."))
                raise ExceptionGroup("Application shutdown failed", errors)
        # Priority 5: close transports, persist state, and dispose diagnostics/DB.
        if self._connection_manager is not None:
            await stop("close websockets", self._connection_manager.shutdown)
        await stop("flush state", self.flush)
        if self._diagnostics is not None:
            await stop("close diagnostics", self._diagnostics.close)
            if self._diagnostics.has_pending_providers:
                self.lifecycle_phase = LifecyclePhase.FAILED
                errors.append(RuntimeError("Diagnostic providers are still draining."))
                raise ExceptionGroup("Application shutdown failed", errors)
        if self._db is not None:
            await stop("close database", self._db.shutdown)
        self.lifecycle_phase = (
            LifecyclePhase.FAILED
            if errors or self._startup_failed
            else LifecyclePhase.STOPPED
        )
        if errors:
            raise ExceptionGroup("Application shutdown failed", errors)
        logger.info("Application runtime stopped.")

    @property
    def pre_app_config(self) -> Dict[str, Any]:
        """
        Lazily loads and caches the pre-application configuration dictionary
        from bedrock_server_manager.json (resolving CLI and Env overrides).
        """
        if self._pre_app_config_cache is None:
            from .config import bcm_config

            self._pre_app_config_cache = bcm_config.load_config()
        return self._pre_app_config_cache

    @property
    def config_dir(self) -> str:
        """str: The absolute path to the application's configuration directory."""
        if self._config_dir is None:
            from .config import bcm_config

            self._config_dir = bcm_config.get_config_dir()
        return self._config_dir

    @property
    def data_dir(self) -> str:
        """str: The absolute path to the application's data directory."""
        if self._data_dir is None:
            self._data_dir = str(self.pre_app_config["data_dir"])
        return self._data_dir

    @property
    def db_url(self) -> str:
        """str: The application's configured database URL."""
        if self._db_url is None:
            raw_db_url = self.pre_app_config.get("db_url")
            if not raw_db_url:

                raise ConfigurationError("Database URL ('db_url') is not configured.")
            self._db_url = str(raw_db_url)
        return self._db_url

    @property
    def log_level(self) -> str:
        """str: The application's configured log level."""
        if self._log_level is None:
            self._log_level = str(self.pre_app_config.get("logging_level", "DEBUG"))
        return self._log_level

    @property
    def log_dir(self) -> str:
        """str: The absolute path to the application's logs directory."""
        if self._log_dir is None:

            self._log_dir = os.path.join(self.config_dir, "logs")
        return self._log_dir

    async def check_setup(self) -> bool:
        """
        bool: Indicates whether the application requires initial setup.

        Evaluates to True if no user with the role 'admin' exists in the database.
        The result is cached internally after the first check that returns False.
        """
        if self._needs_setup is False:
            return False

        if not self._db and not self.pre_app_config.get("db_url"):
            return True

        from .db.models import User

        async def _check():
            if not self.db.engine:
                self.db.initialize()
            assert self.db.engine is not None
            async with self.db.engine.connect() as conn:

                def _sync_inspect_and_query(sync_conn):
                    inspector = inspect(sync_conn)
                    if not inspector.has_table("users"):
                        return True
                    res = sync_conn.execute(
                        select(User).filter(
                            User.role == "admin", User.is_active.is_(True)
                        )
                    )
                    return res.scalars().first() is None

                return await conn.run_sync(_sync_inspect_and_query)

        try:
            needs = bool(await _check())
            if not needs:
                self._needs_setup = False
            return needs
        except Exception as error:
            from .error import DependencyUnavailableError

            raise DependencyUnavailableError(
                "Setup status could not be determined."
            ) from error

    @property
    def needs_setup(self) -> bool:
        """Synchronous CLI adapter; async consumers use check_setup()."""
        if self._needs_setup is False:
            return False
        from .utils.general import run_async

        return bool(run_async(self.check_setup()))

    @property
    def api(self) -> "AppAPI":
        """
        Lazily loads and returns the API instance.
        """
        if not hasattr(self, "_api") or self._api is None:
            from .plugins.bridge.api_bridge import create_app_api

            self._api = create_app_api("CoreAPI", self, is_core=True)
        return self._api

    @property
    def db(self) -> "Database":
        """
        Lazily loads and returns the Database instance.
        """
        if self._db is None:
            from .db.database import Database

            self._db = Database(self.db_url)
        return self._db

    @property
    def state(self) -> "AppState":
        """Return the AppState instance."""
        if self._state is None:

            raise BSMError(
                "AppContext.state accessed before AppContext.load() was called."
            )
        return self._state

    @property
    def diagnostics(self) -> "Diagnostics":
        """Return diagnostics after application configuration has loaded."""
        if self._diagnostics is None:
            raise RuntimeError("Diagnostics require a loaded application context")
        return self._diagnostics

    @property
    def is_ready(self) -> bool:
        """Observe readiness using loaded state and existing runtimes only."""
        return is_application_ready(
            self.lifecycle_phase,
            state_loaded=self.state_loaded,
            web_phase=(
                self._web_runtime.snapshot().phase
                if self._web_runtime is not None
                else None
            ),
        )

    @property
    def state_loaded(self) -> bool:
        """Whether the persistent state has been loaded into this context."""
        return self._state is not None and self._storage is not None

    @property
    def storage(self) -> "Storage":
        """Return the Storage instance."""
        if self._storage is None:

            raise BSMError(
                "AppContext.storage accessed before AppContext.load() was called."
            )
        return self._storage

    @property
    def settings(self) -> "Settings":
        """Return the Settings instance."""
        if self._settings is None:
            from .config.settings import Settings

            self._settings = Settings(
                config_dir=self.config_dir,
                data_dir=self.data_dir,
                app_context=self,
            )
        return self._settings

    @property
    def operations(self) -> "OperationService":
        """Application-owned live operation sequences."""
        return self.events.operations

    @property
    def events(self) -> EventBus:
        """Application-owned events remain available without plugins or HTTP."""
        if self._events is None:
            from .events import EventBus, EventOptions

            options = (
                self.settings.get("events", {}) if self._settings is not None else {}
            )
            from .foundation.revision import revision_clock

            self._events = EventBus(
                EventOptions.model_validate(options),
                revision_provider=revision_clock.capture,
            )
            if self._diagnostics is not None:
                self._events.diagnostic_recorder = self._diagnostics.record_event
        return self._events

    def _cleanup_plugin_capabilities(self, owner: str) -> None:
        key = owner if owner.startswith("plugin:") else f"plugin:{owner}"
        self.diagnostics.remove_owner(key)
        self.scheduler.tasks.remove_owner(key)

    @property
    def plugin_manager(self) -> "PluginManager":
        """
        Lazily loads and returns the PluginManager instance.
        """
        if self._plugin_manager is None:
            from .plugins.bridge.api_bridge import create_app_api
            from .plugins.host.plugin_manager import PluginManager

            self._plugin_manager = PluginManager(
                state=self.state,
                storage=self.storage,
                settings=self.settings,
                events=self.events,
                api_factory=lambda name: create_app_api(name, self),
                settings_models=self.plugin_service.settings_models,
                global_settings_models=self.plugin_service.global_settings_models,
                server_settings_models=self.plugin_service.server_settings_models,
                credentials_models=self.plugin_service.credentials_models,
                task_manager_provider=lambda: self._task_manager,
                connection_manager_provider=lambda: self.connection_manager,
                scheduler_provider=lambda: self.scheduler,
                diagnostics_provider=lambda: self.diagnostics,
                diagnostic_cleanup=self._cleanup_plugin_capabilities,
                diagnostic_failure=(
                    self._diagnostics.record_plugin_failure
                    if self._diagnostics
                    else None
                ),
                diagnostic_pending=lambda owner: self.diagnostics.owner_pending(
                    owner if owner.startswith("plugin:") else f"plugin:{owner}"
                ),
            )
        return self._plugin_manager

    @property
    def task_manager(self) -> "TaskManager":
        """
        Lazily loads and returns the TaskManager instance.
        """
        if self._task_manager is None:
            from .failures import error_response
            from .services.tasks.task_service import TaskManager
            from .web.security.authorization import capture_http_task_access

            self._task_manager = TaskManager(
                connection_manager=self.connection_manager,
                diagnostics=self._diagnostics,
                access_capture=capture_http_task_access,  # type: ignore[arg-type]
                error_formatter=error_response,
            )
        return self._task_manager

    @property
    def connection_manager(self) -> "ConnectionManager":
        """
        Lazily loads and returns the ConnectionManager instance.
        """
        if self._connection_manager is None:
            from .web.realtime.websocket_manager import ConnectionManager

            self._connection_manager = ConnectionManager(
                user_provider=self.state.users.get,
                authorization_resolver=self.access_service.snapshot,
                topic_authorizer=self.access_service.topic_allowed,
                message_filter=self.access_service.filter_message,
                policy_revision_provider=lambda: self.plugin_manager.access_policy.revision,
                outbound_queue_limit=self.settings.get("web.outbound_queue_limit", 64),
                record_failure=(
                    self._diagnostics.record_transport_failure
                    if self._diagnostics
                    else None
                ),
            )
            from .events.websocket import attach_websocket_observer

            attach_websocket_observer(self.events, self._connection_manager)
        return self._connection_manager

    @property
    def metrics_service(self) -> "MetricsService":
        if self._metrics_service is None:
            from .services.metrics_service import MetricsService

            self._metrics_service = MetricsService(self)
        return self._metrics_service

    @property
    def resource_monitor(self) -> "ResourceMonitor":
        """
        Lazily loads and returns the ResourceMonitor instance.
        """
        if self._resource_monitor is None:
            from .services.metrics_service import ResourceMonitor

            self._resource_monitor = ResourceMonitor(
                connection_manager=self.connection_manager,
                server_provider=self.get_server,
                interval_provider=lambda: float(
                    self.settings.get("monitoring.bedrock_metrics_interval_sec", 3)
                ),
            )
        return self._resource_monitor

    @property
    def log_streamer(self) -> "LogStreamer":
        """
        Lazily loads and returns the LogStreamer instance.
        """
        if self._log_streamer is None:
            from .web.realtime.log_streamer import LogStreamer

            self._log_streamer = LogStreamer(
                connection_manager=self.connection_manager,
                log_dir=self.log_dir,
                server_provider=lambda name: self.get_server(
                    name, require_installation=False
                ),
            )
        return self._log_streamer

    @log_streamer.setter
    def log_streamer(self, value: Optional["LogStreamer"]) -> None:
        self._log_streamer = value

    @property
    def settings_service(self) -> "SettingsService":
        """Return the SettingsService instance."""
        if self._settings_service is None:
            from .services.settings_service import SettingsService

            self._settings_service = SettingsService(
                state=self.state,
                storage=self.storage,
                settings=self.settings,
                plugin_service=self.plugin_service,
            )
        return self._settings_service

    @property
    def server_service(self) -> "ServerService":
        """Return the ServerService instance."""
        if self._server_service is None:
            from .services.server_service import ServerService

            self._server_service = ServerService(
                state=self.state, storage=self.storage, ban_changed=self._ban_changed
            )
        return self._server_service

    @property
    def plugin_service(self) -> "PluginService":
        """Return the PluginService instance."""
        if self._plugin_service is None:
            from .services.plugin_service import PluginService

            self._plugin_service = PluginService(
                state=self.state, storage=self.storage, config_dir=self.config_dir
            )
        return self._plugin_service

    @property
    def trusted_device_service(self):
        if self._trusted_device_service is None:
            from .services.auth.trusted_device_service import TrustedDeviceService

            self._trusted_device_service = TrustedDeviceService(self)
        return self._trusted_device_service

    @property
    def session_service(self):
        if self._session_service is None:
            from .services.auth.session_service import SessionService

            self._session_service = SessionService(self)
        return self._session_service

    @property
    def access_service(self):
        """Persisted credential and server authorization service."""
        if self._access_service is None:
            from .services.auth.access_service import AccessService

            self._access_service = AccessService(self)
        return self._access_service

    @property
    def credentials(self) -> "CredentialsService":
        """Dedicated host and plugin credentials subsystem."""
        if self._credentials is None:
            from .credentials.service import CredentialsService

            self._credentials = CredentialsService(self)
        return self._credentials

    @property
    def marketplace(self) -> "MarketplaceService":
        """Dedicated BSM Marketplace and sources subsystem."""
        if self._marketplace is None:
            from .marketplace.service import MarketplaceService
            from .services.marketplace_handlers import default_bsm_artifact_handlers

            self._marketplace = MarketplaceService(
                self,
                artifact_handlers=default_bsm_artifact_handlers(),
            )
        return self._marketplace

    @property
    def user_service(self) -> "UserService":
        """Return the UserService instance."""
        if self._user_service is None:
            from .services.auth.user_service import UserService

            self._user_service = UserService(
                state=self.state,
                storage=self.storage,
                revoke_connections=self._revoke_user_connections,
                credentials_changed=self.session_service.close_revoked,
                security_event=self.session_service.publish,
            )
        return self._user_service

    async def _revoke_user_connections(self, username: str) -> None:
        record = self.state.users.get(username)
        if record is not None and not record.is_active:
            await self.session_service.revoke_owner(username, "account_disabled")
        await self.access_service.notify(username)
        if self._connection_manager is not None:
            await self._connection_manager.revoke_user(username)

    async def _stop_monitored_server(self, server_name: str) -> None:
        await self.api.server.stop({"server_name": server_name})

    async def _start_monitored_server(self, server_name: str) -> None:
        await self.api.server.start({"server_name": server_name})

    @property
    def bedrock_process_manager(self) -> "BedrockProcessManager":
        """
        Lazily loads and returns the BedrockProcessManager instance.
        """
        if self._bedrock_process_manager is None:
            from .bedrock.process_manager import BedrockProcessManager

            self._bedrock_process_manager = BedrockProcessManager(
                settings=self.settings,
                server_provider=lambda name: self.get_server(
                    name, require_installation=False
                ),
                registered_servers=lambda: list(self.state.servers.servers),
                runtime=self.state.runtime,
                stop_server=self._stop_monitored_server,
                start_server=self._start_monitored_server,
                record_failure=(
                    self._diagnostics.record_monitor_failure
                    if self._diagnostics is not None
                    else None
                ),
            )
        return self._bedrock_process_manager

    def get_server(
        self, server_name: str, *, require_installation: bool = True
    ) -> "BedrockServer":
        """Retrieve a registered server, rejecting invalid and unknown names."""
        from .utils.server import core_validate_server_name_format

        core_validate_server_name_format(server_name)
        if self.state.servers.get(server_name) is None:
            raise ResourceNotFoundError(f"Unknown server '{server_name}'.")
        if not require_installation:
            return self.prepare_server(server_name)
        # Recheck files even for cached handles, since an installation can disappear.

        server = self._servers.get(server_name)
        if server is None:

            from .bedrock.server.paths import ServerPaths

            paths = ServerPaths(
                server_name,
                self.settings.get("paths.servers"),
                self.settings.config_dir,
                platform.system(),
            )
        else:
            paths = server.paths
        for path, label in (
            (paths.bedrock_executable_path, "Server executable"),
            (paths.server_properties_path, "Server properties file"),
        ):
            if not os.path.isfile(path):
                raise AppFileNotFoundError(path, label)
        return self.prepare_server(server_name)

    def get_valid_server_names(self) -> list[str]:
        """Registered installations with an executable and server.properties."""
        from .utils.server import valid_server_names

        return valid_server_names(self.state)

    @property
    def player_identity_writer(self):
        from .bedrock.server.runtime import PlayerIdentityWriter

        writer = getattr(self, "_player_identity_writer", None)
        if writer is None:
            writer = PlayerIdentityWriter(self.storage, self._state)
            self._player_identity_writer = writer
        return writer

    def _ban_changed(self, server_name: str | None) -> None:
        if server_name is None:
            for srv in self._servers.values():
                if srv.process.run is not None:
                    srv.process.run.invalidate_bans()
            return
        server = self._servers.get(server_name)
        if server is not None and server.process.run is not None:
            server.process.run.invalidate_bans()

    async def _handle_player_first_joins(self, first_joins: list[dict]) -> None:
        """Emit ``after_server_player_first_join`` when a player joins a server for the first time."""
        events = getattr(self, "_events", None)
        if events is None or not events.accepting:
            return
        for item in first_joins:
            try:
                await events.emit(
                    "after_server_player_first_join",
                    {
                        "server_name": str(item["server_name"]),
                        "player_id": int(item["player_id"]),
                        "player_name": str(item["player_name"]),
                        "xuid": item.get("xuid"),
                        "connected_at": str(item["connected_at"]),
                    },
                )
            except Exception as error:
                logger.warning(
                    "Failed to emit 'after_server_player_first_join': %s", error
                )

    async def _handle_player_renames(self, renames: list[dict]) -> None:
        """Auto-sync allowlist.json entries across servers and emit rename events."""
        from datetime import datetime, timezone

        auto_sync = bool(
            self.settings.get("general.auto_sync_allowlist_on_rename", True)
        )
        state = getattr(self, "_state", None)
        server_names = sorted(state.servers.servers.keys()) if state is not None else []
        events = getattr(self, "_events", None)

        for item in renames:
            xuid = str(item.get("xuid") or "").strip()
            old_name = str(item.get("old_name") or "").strip()
            new_name = str(item.get("new_name") or "").strip()
            if not xuid or not old_name or not new_name:
                continue
            raw_changed = item.get("changed_at")
            if isinstance(raw_changed, datetime):
                changed_at = (
                    raw_changed.replace(tzinfo=timezone.utc)
                    if raw_changed.tzinfo is None
                    else raw_changed.astimezone(timezone.utc)
                ).isoformat()
            elif isinstance(raw_changed, str) and raw_changed.strip():
                changed_at = raw_changed.strip()
            else:
                changed_at = datetime.now(timezone.utc).isoformat()

            synced_servers: list[str] = []
            if auto_sync:
                for srv_name in server_names:
                    try:
                        srv = self.prepare_server(srv_name)
                        if await srv.allowlist.sync_player_rename(xuid, new_name):
                            synced_servers.append(srv_name)
                    except Exception as error:
                        logger.warning(
                            "Failed to sync allowlist rename for XUID %s on '%s': %s",
                            xuid,
                            srv_name,
                            error,
                        )

            if events is not None and events.accepting:
                try:
                    await events.emit(
                        "after_player_renamed",
                        {
                            "xuid": xuid,
                            "old_name": old_name,
                            "new_name": new_name,
                            "changed_at": changed_at,
                            "synced_servers": synced_servers,
                        },
                    )
                except Exception as error:
                    logger.warning("Failed to emit 'after_player_renamed': %s", error)

    def prepare_server(self, server_name: str) -> "BedrockServer":
        """
        Create a server handle for installation or disk discovery.
        """
        from .bedrock.server_instance import BedrockServer
        from .utils.server import core_validate_server_name_format

        core_validate_server_name_format(server_name)

        if server_name not in self._servers:
            self._servers[server_name] = BedrockServer(
                server_name=server_name,
                events=self.events,
                operations=self.operations,
                settings=self.settings,
                state=self._state,
                storage=self._storage,
                identity_writer=self.player_identity_writer,
            )
        return self._servers[server_name]

    async def remove_server(self, server_name: str):
        """Stop a server, removes it from the process manager, and discards it from the
        context cache.
        """
        # 1. Get the server instance from the cache.
        if server_name in self._servers:
            server = self._servers[server_name]

            # 2. Stop the server if it is running (do not reconcile state back into memory).
            if await server.is_running(reconcile=False):
                await server.stop()

            if self.loop is not None:
                await self.bedrock_process_manager.remove_server(server_name)

            # 3. Remove from the AppContext cache.
            del self._servers[server_name]
