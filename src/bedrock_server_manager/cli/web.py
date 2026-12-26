"""Web hosting commands call the runtime directly, outside AppAPI."""

import asyncio
import json

import click

from ..config import bcm_config
from ..context import AppContext
from ..error import BSMError
from ..web.hosting.process import (
    WebProcessPaths,
    check_local_health,
    restart_local,
    start_detached,
    stop_local,
)
from ..web.hosting.runtime import WebRunOptions


def run_web_server(*args, **kwargs):
    from ..web.main import run_web_server as run

    return run(*args, **kwargs)


@click.group()
def web():
    """Manage the local web runtime."""


def _paths(ctx: click.Context) -> WebProcessPaths:
    obj = ctx.obj or {}
    context = obj.get("app_context")
    if context is not None:
        return WebProcessPaths(
            config_dir=context.config_dir,
            data_dir=context.data_dir,
            db_url=context.db_url,
        )
    unloaded = AppContext(
        config_dir=obj.get("config_dir"),
        data_dir=obj.get("data_dir"),
        db_url=obj.get("db_url"),
    )
    return WebProcessPaths(
        config_dir=unloaded.config_dir,
        data_dir=unloaded.data_dir,
        db_url=unloaded.db_url,
    )


def _config_dir(ctx: click.Context) -> str:
    obj = ctx.obj or {}
    context = obj.get("app_context")
    if context is not None:
        return str(context.config_dir)
    override = obj.get("config_dir")
    return str(override) if override else bcm_config.get_config_dir()


@web.command("start")
@click.option("-H", "--host", type=str, help="Host address to bind to.")
@click.option(
    "-p", "--port", type=click.IntRange(1, 65535), help="Override the configured port."
)
@click.option(
    "-d",
    "--debug",
    is_flag=True,
    help="Enable Uvicorn debug logging without enabling source reload.",
)
@click.option(
    "--reload",
    is_flag=True,
    help="Enable Uvicorn automatic source reload for development (direct mode only).",
)
@click.option(
    "--reload-dir",
    "reload_dirs",
    multiple=True,
    type=click.Path(file_okay=False, dir_okay=True, resolve_path=True),
    help="Directory to watch for reload changes (defaults to the BSM package).",
)
@click.option(
    "--reload-include",
    "reload_includes",
    multiple=True,
    type=str,
    help="Glob pattern of files to include when watching for reload changes.",
)
@click.option(
    "--reload-exclude",
    "reload_excludes",
    multiple=True,
    type=str,
    help="Glob pattern of files to exclude when watching for reload changes.",
)
@click.option(
    "--reload-delay",
    type=click.FloatRange(min=0.05, max=30.0),
    default=0.25,
    show_default=True,
    help="Delay in seconds between file-change checks in reload mode.",
)
@click.option(
    "-m",
    "--mode",
    type=click.Choice(["direct", "detached"]),
    default="direct",
    show_default=True,
)
@click.option("--instance-id", hidden=True)
@click.option(
    "--hosting-mode",
    type=click.Choice(["direct", "detached"]),
    default="direct",
    hidden=True,
)
@click.pass_context
def start_web_server(
    ctx,
    host,
    port,
    debug,
    reload,
    reload_dirs,
    reload_includes,
    reload_excludes,
    reload_delay,
    mode,
    instance_id,
    hosting_mode,
):
    """Start directly or detach and wait for HTTP readiness."""
    if reload and mode != "direct":
        raise click.UsageError("--reload is only supported in direct foreground mode.")
    if not reload and (reload_dirs or reload_includes or reload_excludes):
        raise click.UsageError(
            "--reload-dir, --reload-include, and --reload-exclude require --reload."
        )
    options = WebRunOptions(
        host=host,
        port=port,
        debug=debug,
        reload=reload,
        reload_dirs=list(reload_dirs),
        reload_includes=list(reload_includes),
        reload_excludes=list(reload_excludes),
        reload_delay=reload_delay,
        hosting_mode=hosting_mode if mode == "direct" else "direct",
        instance_id=instance_id,
    )
    click.echo(f"Attempting to start web server in '{mode}' mode...")
    try:
        if mode == "direct":
            obj = ctx.obj or {}
            context = obj.get("app_context")
            if context is None:
                ensure = obj.get("ensure_app_context")
                if ensure is None:
                    raise BSMError("Application context is not initialized.")
                context = ensure(load=True)
            click.secho(
                "Server will run in this terminal. Press Ctrl+C to stop.", fg="cyan"
            )
            run_web_server(context, **options.model_dump())
        else:
            pid = asyncio.run(start_detached(_paths(ctx), options))
            click.echo(f"Web server started (PID: {pid}).")
    except (BSMError, RuntimeError, TimeoutError) as error:
        raise click.ClickException(f"Failed to start web server: {error}") from error


@web.command("stop")
@click.option(
    "--force",
    is_flag=True,
    help="Allow verified process termination if graceful shutdown fails.",
)
@click.option(
    "--timeout", type=click.FloatRange(min=1, max=3600), default=180, show_default=True
)
@click.pass_context
def stop_web_server(ctx, force, timeout):
    """Request graceful shutdown of the local runtime and await cleanup."""
    try:
        message = asyncio.run(stop_local(_paths(ctx), timeout=timeout, force=force))
        click.echo(message)
    except BSMError as error:
        raise click.ClickException(f"Failed to stop web server: {error}") from error


@web.command("restart")
@click.option(
    "--timeout",
    type=click.FloatRange(min=1, max=3600),
    default=180,
    show_default=True,
    help="Maximum seconds to wait for the restarted runtime to become ready.",
)
@click.pass_context
def restart_web_server(ctx, timeout):
    """Request graceful restart of the local runtime and await readiness."""
    try:
        message = asyncio.run(restart_local(_config_dir(ctx), timeout=timeout))
        click.echo(message)
    except BSMError as error:
        raise click.ClickException(f"Failed to restart web server: {error}") from error


@web.command("health")
@click.option(
    "--timeout",
    type=click.FloatRange(min=0.1, max=60),
    default=5.0,
    show_default=True,
    help="HTTP probe timeout in seconds.",
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    help="Print the health check result as JSON.",
)
@click.option(
    "--quiet",
    "-q",
    is_flag=True,
    help="Suppress output and communicate status only via exit code.",
)
@click.pass_context
def web_health(ctx, timeout, as_json, quiet):
    """Probe the local web runtime's /api/health endpoint using its control record."""
    result = asyncio.run(check_local_health(_config_dir(ctx), timeout=timeout))
    if not quiet:
        if as_json:
            click.echo(json.dumps(result.model_dump(), indent=2))
        elif result.healthy:
            click.secho(f"Healthy: {result.reason}", fg="green")
        else:
            click.secho(f"Unhealthy: {result.reason}", fg="red", err=True)
    ctx.exit(0 if result.healthy else 1)
