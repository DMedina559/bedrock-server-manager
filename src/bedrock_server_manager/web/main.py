"""Compose Uvicorn servers and own multi-generation runtime/control-file lifetime."""

import asyncio
import logging
import signal
import threading
import time
from typing import Any

import uvicorn

from ..context import AppContext
from ..error import BSMError
from ..logging import apply_logging_config, configure_web_logging
from ..services.lifecycle import LifecyclePhase
from ..utils.general import startup_checks
from .app import create_app
from .hosting.control import ControlFiles
from .hosting.runtime import HostingMode, WebHostController, WebRunOptions, WebRuntime

logger = logging.getLogger(__name__)


def create_server(
    app_context: AppContext, options: WebRunOptions, runtime: WebRuntime
) -> uvicorn.Server:
    """Assemble one Uvicorn server bound to ``runtime`` without starting it."""
    settings = app_context.settings
    host = options.host or settings.get("web.host", "127.0.0.1")
    port = options.port or settings.get("web.port", 11325)
    runtime.configure(
        hosting_mode=options.hosting_mode,
        debug=options.debug,
        reload_enabled=options.reload,
    )
    app = create_app(app_context, runtime, configure_logging=False)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_config=None,
        log_level="debug" if options.debug else None,
        access_log=True,
        workers=1,
        forwarded_allow_ips=settings.get("web.forwarded_allow_ips", "127.0.0.1"),
        proxy_headers=False,
        timeout_graceful_shutdown=settings.get(
            "lifecycle.request_drain_timeout_seconds", 10.0
        ),
        lifespan="on",
    )
    configure_web_logging(debug=options.debug)
    server = uvicorn.Server(config)

    original_handle_exit = server.handle_exit

    def _handle_exit(sig: int, frame: Any) -> None:
        if runtime._host is not None:
            runtime._host.cancel_restart("signal")
        else:
            runtime.cancel_restart("signal")
        original_handle_exit(sig, frame)

    setattr(server, "handle_exit", _handle_exit)
    runtime.attach(lambda: setattr(server, "should_exit", True))
    return server


def _reapply_bootstrap_logging(app_context: AppContext) -> None:
    cfg = app_context.pre_app_config
    apply_logging_config(
        logging_level=str(cfg.get("logging_level", "DEBUG")),
        console_logging_level=str(cfg.get("console_logging_level", "INFO")),
        log_max_bytes=int(cfg["log_max_bytes"]) if "log_max_bytes" in cfg else None,
        log_backup_count=(
            int(cfg["log_backup_count"]) if "log_backup_count" in cfg else None
        ),
    )


def _cleanup_aborted_next_context(
    context: AppContext,
    restart_id: str,
    cancelled_by: str,
) -> None:
    """Close a freshly loaded successor context when an external stop cancels restart."""

    async def _close() -> None:
        if context._diagnostics is not None and context._diagnostics.accepting:
            context._diagnostics.start()
            context._diagnostics.record(
                "runtime",
                "runtime_restart",
                started=time.monotonic(),
                error=asyncio.CancelledError(),
                owner=cancelled_by,
                operation_id=restart_id,
                code="runtime_restart_cancelled",
            )
            await context._diagnostics.close()
        if context._db is not None:
            await context._db.shutdown()

    try:
        asyncio.run(_close())
    except Exception:
        logger.debug("Cleanup of cancelled successor context failed.", exc_info=True)


def run_web_server(
    app_context: AppContext,
    host: str | None = None,
    port: int | None = None,
    debug: bool = False,
    *,
    reload: bool = False,
    reload_dirs: list[str] | None = None,
    reload_includes: list[str] | None = None,
    reload_excludes: list[str] | None = None,
    reload_delay: float = 0.25,
    hosting_mode: HostingMode = "direct",
    runtime: WebRuntime | None = None,
    host_controller: WebHostController | None = None,
    instance_id: str | None = None,
) -> None:
    """Run one or more consecutive web runtime generations under a single exclusive lock."""
    options = WebRunOptions(
        host=host,
        port=port,
        debug=debug,
        reload=reload,
        reload_dirs=list(reload_dirs or ()),
        reload_includes=list(reload_includes or ()),
        reload_excludes=list(reload_excludes or ()),
        reload_delay=reload_delay,
        hosting_mode=hosting_mode,
        instance_id=instance_id,
    )
    if options.reload and options.hosting_mode != "direct":

        raise BSMError("--reload is only supported in direct foreground mode.")
    restart_supported = not options.reload
    controller = host_controller or WebHostController(
        hosting_mode=options.hosting_mode,
        debug=options.debug,
        reload_enabled=options.reload,
        restart_supported=restart_supported,
    )
    current_context = app_context
    current_runtime = runtime or WebRuntime(options.instance_id)
    controller.bind_runtime(current_runtime)

    control = ControlFiles(current_context.config_dir, current_runtime)
    control.acquire()
    try:
        if options.reload:
            from .hosting.reload import run_reload_supervisor

            run_reload_supervisor(current_context, options, control)
            return
        while True:
            failed = False
            try:
                server = create_server(current_context, options, current_runtime)
                current_runtime.on_ready = lambda srv=server: control.publish(
                    srv.config.host, srv.config.port
                )
                logger.info(
                    "Web server starting at http://%s:%s.",
                    server.config.host,
                    server.config.port,
                )
                server.run()
                snapshot = current_runtime.snapshot()
                if (
                    not server.started
                    and not snapshot.shutdown_requested
                    and not snapshot.restart_requested
                ):
                    raise RuntimeError("Web server failed to start")
                if current_context.lifecycle_phase == LifecyclePhase.FAILED:
                    raise RuntimeError("Application lifecycle failed")
            except BaseException:
                failed = True
                raise
            finally:
                current_runtime.finish(failed=failed)

            if not current_runtime.should_restart or controller.external_stop_requested:
                break

            servers_to_restore = tuple(current_context.stopped_running_servers)
            pending_meta = current_runtime.pending_restart_metadata(
                restore_servers=servers_to_restore
            )
            if pending_meta is None or controller.external_stop_requested:
                break

            control.clear_record()
            logger.info(
                "Web runtime preparing fresh generation for restart '%s'.",
                pending_meta.restart_id,
            )

            previous_sigterm = None
            installed_sigterm = False
            if threading.current_thread() is threading.main_thread() and hasattr(
                signal, "SIGTERM"
            ):
                previous_sigterm = signal.getsignal(signal.SIGTERM)
                signal.signal(
                    signal.SIGTERM,
                    lambda _sig, _frame: controller.cancel_restart("signal"),
                )
                installed_sigterm = True
            try:
                next_context = current_context.clone_for_restart()
                asyncio.run(next_context.load())
                try:
                    startup_checks(next_context)
                    _reapply_bootstrap_logging(next_context)
                except BaseException:
                    if next_context._db is not None:
                        asyncio.run(next_context._db.shutdown())
                    raise
            finally:
                if installed_sigterm:
                    signal.signal(signal.SIGTERM, previous_sigterm)

            if controller.external_stop_requested:
                _cleanup_aborted_next_context(
                    next_context,
                    pending_meta.restart_id,
                    controller.external_stop_reason or "signal",
                )
                logger.info(
                    "Pending web runtime restart '%s' cancelled before successor startup.",
                    pending_meta.restart_id,
                )
                break

            next_runtime = WebRuntime(previous_restart=pending_meta)
            controller.bind_runtime(next_runtime)
            control.runtime = next_runtime
            current_context = next_context
            current_runtime = next_runtime
    finally:
        control.close()
