"""Uvicorn source-reload supervisor, watch safeguards, and worker launch state."""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import signal
from pathlib import Path
from socket import socket
from typing import TYPE_CHECKING, Callable, Sequence, cast

import uvicorn
from pydantic import BaseModel, ConfigDict, Field
from uvicorn._subprocess import get_subprocess
from uvicorn.supervisors import ChangeReload
from uvicorn.supervisors.basereload import BaseReload

from ...error import BSMError
from ...logging import configure_web_logging
from .runtime import HostingMode, WebRunOptions

if TYPE_CHECKING:
    from ...context import AppContext
    from .control import ControlFiles

logger = logging.getLogger(__name__)

RELOAD_LAUNCH_ENV = "BSM_WEB_RELOAD_LAUNCH_JSON"

DEFAULT_RELOAD_EXCLUDES: tuple[str, ...] = (
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "*.sqlite",
    "*.sqlite3",
    "*.log",
    "*.pid",
    "*.lock",
    "*.control.json",
    "*.mcworld",
    "*.mcpack",
    "*.mcaddon",
    "*.zip",
    "*.tar*",
    "__pycache__",
    ".git",
    ".venv",
    "node_modules",
    "runtime/*",
    "logs/*",
    "backups/*",
    "worlds/*",
    "servers/*",
)

_active_worker_exit_hook: Callable[[], None] | None = None


class ReloadLaunchState(BaseModel):
    """Serializable CLI launch state passed across Uvicorn spawn boundaries."""

    model_config = ConfigDict(extra="forbid")
    config_dir: str
    data_dir: str
    db_url: str
    log_level: str | None = None
    host: str
    port: int = Field(ge=1, le=65535)
    debug: bool = False
    hosting_mode: HostingMode = "direct"
    supervisor_pid: int = Field(gt=0)
    shutdown_file: str


def default_reload_dir() -> Path:
    """Return the installed ``bedrock_server_manager`` package directory."""
    return Path(__file__).resolve().parent.parent.parent


def resolve_reload_watch_config(
    *,
    reload_dirs: Sequence[str] = (),
    reload_includes: Sequence[str] = (),
    reload_excludes: Sequence[str] = (),
    config_dir: str | Path,
    data_dir: str | Path,
) -> tuple[list[str], list[str] | None, list[str]]:
    """Validate reload watch directories and build safe include/exclude patterns.

    Defaults ``reload_dirs`` to the installed BSM package directory instead of the
    current working directory, refuses to watch ``config_dir`` or ``data_dir``
    directly, and excludes runtime/data paths and volatile file patterns.

    :raises BSMError: If a requested reload directory does not exist or points into
        BSM's configuration or data directories.
    """
    protected = [Path(config_dir).resolve(), Path(data_dir).resolve()]
    raw_dirs = list(reload_dirs) if reload_dirs else [str(default_reload_dir())]
    resolved_dirs: list[str] = []
    extra_excludes: list[str] = []

    for entry in raw_dirs:
        candidate = Path(entry).resolve()
        if not candidate.exists() or not candidate.is_dir():
            raise BSMError(f"Reload directory does not exist: '{entry}'")
        for protected_dir in protected:
            if candidate == protected_dir or candidate.is_relative_to(protected_dir):
                raise BSMError(
                    f"Refusing to watch BSM runtime/data directory '{candidate}' for reload."
                )
            if protected_dir.is_relative_to(candidate):
                rel = protected_dir.relative_to(candidate).as_posix()
                extra_excludes.extend([rel, f"{rel}/*"])
                logger.warning(
                    "Excluding BSM runtime/data directory '%s' inside watched reload path '%s'.",
                    rel,
                    candidate,
                )
        resolved_str = str(candidate)
        if resolved_str not in resolved_dirs:
            resolved_dirs.append(resolved_str)

    merged_excludes = list(
        dict.fromkeys([*DEFAULT_RELOAD_EXCLUDES, *extra_excludes, *reload_excludes])
    )
    includes = list(dict.fromkeys(reload_includes)) if reload_includes else None
    return resolved_dirs, includes, merged_excludes


def load_reload_launch_state() -> ReloadLaunchState | None:
    """Read and validate reload launch state from the worker environment, if present."""
    raw = os.environ.get(RELOAD_LAUNCH_ENV)
    if not raw:
        return None
    return ReloadLaunchState.model_validate_json(raw)


def get_active_worker_exit_hook() -> Callable[[], None] | None:
    """Return the active reload worker's graceful-exit hook, if running under reload."""
    return _active_worker_exit_hook


def notify_supervisor_shutdown(launch: ReloadLaunchState) -> None:
    """Signal the reload supervisor parent to stop cleanly instead of respawning."""
    shutdown_path = Path(launch.shutdown_file)
    try:
        shutdown_path.parent.mkdir(parents=True, exist_ok=True)
        shutdown_path.write_text("shutdown\n", encoding="utf-8")
    except OSError:
        logger.debug("Could not write reload shutdown sentinel.", exc_info=True)
    if os.name != "nt" and launch.supervisor_pid > 0:
        try:
            os.kill(launch.supervisor_pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass


def serve_reload_worker(
    config: uvicorn.Config, sockets: list[socket] | None = None
) -> None:
    """Top-level picklable Uvicorn reload worker target binding graceful shutdown."""
    global _active_worker_exit_hook
    launch = load_reload_launch_state()
    configure_web_logging(debug=launch.debug if launch is not None else False)
    server = uvicorn.Server(config)

    def _request_exit() -> None:
        if launch is not None:
            notify_supervisor_shutdown(launch)
        server.should_exit = True

    previous_hook = _active_worker_exit_hook
    _active_worker_exit_hook = _request_exit
    try:
        server.run(sockets=sockets)
    finally:
        _active_worker_exit_hook = previous_hook


def _create_reload_supervisor(
    config: uvicorn.Config,
    target: Callable[[list[socket] | None], None],
    sockets: list[socket],
    *,
    shutdown_file: Path,
) -> BaseReload:
    """Create a Uvicorn ChangeReload supervisor with cross-platform shutdown coordination."""
    supervisor: BaseReload = ChangeReload(config, target=target, sockets=sockets)
    original_should_restart = supervisor.should_restart

    def _should_restart() -> list[Path] | None:
        if shutdown_file.exists():
            supervisor.should_exit.set()
            raise StopIteration()
        return cast("list[Path] | None", original_should_restart())

    setattr(supervisor, "should_restart", _should_restart)

    if os.name == "nt":

        def _windows_restart() -> None:
            supervisor.is_restarting = True
            supervisor.process.terminate()
            supervisor.process.join(timeout=10)
            if supervisor.process.is_alive():
                supervisor.process.kill()
                supervisor.process.join(timeout=5)
            supervisor.process = get_subprocess(
                config=supervisor.config,
                target=supervisor.target,
                sockets=supervisor.sockets,
            )
            supervisor.process.start()

        setattr(supervisor, "restart", _windows_restart)

    return supervisor


def run_reload_supervisor(
    app_context: AppContext,
    options: WebRunOptions,
    control: ControlFiles,
) -> None:
    """Run Uvicorn's reload supervisor while retaining the parent exclusive runtime lock."""
    settings = app_context.settings
    host = options.host or settings.get("web.host", "127.0.0.1")
    port = options.port or settings.get("web.port", 11325)
    forwarded_allow_ips = settings.get("web.forwarded_allow_ips", "127.0.0.1")
    drain_timeout = settings.get("lifecycle.request_drain_timeout_seconds", 10.0)

    watch_dirs, watch_includes, watch_excludes = resolve_reload_watch_config(
        reload_dirs=options.reload_dirs,
        reload_includes=options.reload_includes,
        reload_excludes=options.reload_excludes,
        config_dir=app_context.config_dir,
        data_dir=app_context.data_dir,
    )

    if app_context._db is not None:
        asyncio.run(app_context._db.shutdown())

    shutdown_file = control.directory / f"web_server.reload_shutdown.{os.getpid()}"
    shutdown_file.unlink(missing_ok=True)

    launch_state = ReloadLaunchState(
        config_dir=str(app_context.config_dir),
        data_dir=str(app_context.data_dir),
        db_url=str(app_context.db_url),
        log_level=app_context._log_level,
        host=host,
        port=port,
        debug=options.debug,
        hosting_mode=options.hosting_mode,
        supervisor_pid=os.getpid(),
        shutdown_file=str(shutdown_file),
    )

    config = uvicorn.Config(
        "bedrock_server_manager.web.app:create_app",
        host=host,
        port=port,
        factory=True,
        reload=True,
        reload_dirs=watch_dirs,
        reload_includes=watch_includes,
        reload_excludes=watch_excludes,
        reload_delay=options.reload_delay,
        log_config=None,
        log_level="debug" if options.debug else None,
        access_log=True,
        forwarded_allow_ips=forwarded_allow_ips,
        proxy_headers=False,
        timeout_graceful_shutdown=drain_timeout,
        lifespan="on",
    )
    configure_web_logging(debug=options.debug)

    previous_env = os.environ.get(RELOAD_LAUNCH_ENV)
    os.environ[RELOAD_LAUNCH_ENV] = launch_state.model_dump_json()
    sock: socket | None = None
    try:
        logger.info(
            "Web server starting in reload mode at http://%s:%s (watching %s).",
            host,
            port,
            ", ".join(watch_dirs),
        )
        sock = config.bind_socket()
        supervisor = _create_reload_supervisor(
            config,
            target=functools.partial(serve_reload_worker, config),
            sockets=[sock],
            shutdown_file=shutdown_file,
        )
        supervisor.run()
    except KeyboardInterrupt:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        shutdown_file.unlink(missing_ok=True)
        if previous_env is None:
            os.environ.pop(RELOAD_LAUNCH_ENV, None)
        else:
            os.environ[RELOAD_LAUNCH_ENV] = previous_env
