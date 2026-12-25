"""Nonserializable integration capabilities, separate from the data API."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

if TYPE_CHECKING:
    from ..context import AppContext
    from .files import (
        PluginDataPathScope,
        PluginFileFormat,
        PluginFileScope,
        PluginFileStat,
    )

logger = logging.getLogger(__name__)


async def run_task(
    target_function: Callable,
    *args: Any,
    app_context: AppContext,
    username: Optional[str] = None,
    plugin_name: str | None = None,
    **kwargs: Any,
) -> str:
    """Submit owned background work and return its task ID.

    Pass positional and keyword arguments through to the target function.
    """
    if "_plugin_owner" in kwargs:
        raise TypeError("Plugin ownership is injected by the runtime.")
    # Safely get the name, unwrapping functools.partial if necessary
    actual_func = getattr(target_function, "func", target_function)
    task_name = getattr(actual_func, "__name__", str(target_function))

    logger.debug("Running task in background: %s", task_name)

    return await app_context.task_manager.run_task(
        target_function, username, *args, _plugin_owner=plugin_name, **kwargs
    )


async def report_task_progress(
    percent: float, *, app_context: AppContext, plugin_name: str | None = None
) -> None:
    """Report progress for the plugin's current managed task without exposing a context."""
    app_context.task_manager.report_progress(percent, plugin_owner=plugin_name)


async def report_task_stage(
    message: str, *, app_context: AppContext, plugin_name: str | None = None
) -> None:
    """Publish a safe, short description for the plugin's current managed task."""
    await app_context.task_manager.report_plugin_stage(
        message, plugin_owner=plugin_name
    )


async def read_plugin_file(
    filename: str,
    *,
    scope: PluginFileScope = "private",
    format: PluginFileFormat = "json",
    app_context: AppContext,
    plugin_name: str,
):
    """Read a file from this plugin's private, shared public, or credentials directory."""
    from ..utils.threads import run_in_thread
    from .files import read_plugin_content

    return await run_in_thread(
        read_plugin_content,
        app_context.config_dir,
        plugin_name,
        filename,
        scope=scope,
        format=format,
    )


async def write_plugin_file(
    filename: str,
    value: Any,
    *,
    scope: PluginFileScope = "private",
    format: PluginFileFormat = "json",
    app_context: AppContext,
    plugin_name: str,
) -> None:
    """Atomically write a file inside this plugin's private, shared public, or credentials directory."""
    from ..credentials.plugins import MANAGED_CREDENTIALS_FILENAME
    from ..error import UserInputError
    from ..utils.threads import run_in_thread
    from .files import write_plugin_content

    if (
        scope == "credentials"
        and filename.strip().strip("/\\") == MANAGED_CREDENTIALS_FILENAME
        and app_context.credentials.plugins.has_model(plugin_name)
    ):
        raise UserInputError(
            f"'{MANAGED_CREDENTIALS_FILENAME}' is managed by credentials_model and cannot be written directly."
        )

    await run_in_thread(
        write_plugin_content,
        app_context.config_dir,
        plugin_name,
        filename,
        value,
        scope=scope,
        format=format,
    )


async def delete_plugin_file(
    filename: str,
    *,
    scope: PluginFileScope = "private",
    missing_ok: bool = False,
    app_context: AppContext,
    plugin_name: str,
) -> bool:
    """Delete a regular file from this plugin's private, shared public, or credentials directory."""
    from ..credentials.plugins import MANAGED_CREDENTIALS_FILENAME
    from ..error import UserInputError
    from ..utils.threads import run_in_thread
    from .files import delete_plugin_file as _delete_plugin_file

    if (
        scope == "credentials"
        and filename.strip().strip("/\\") == MANAGED_CREDENTIALS_FILENAME
        and app_context.credentials.plugins.has_model(plugin_name)
    ):
        raise UserInputError(
            f"'{MANAGED_CREDENTIALS_FILENAME}' is managed by credentials_model and cannot be deleted directly."
        )

    return await run_in_thread(
        _delete_plugin_file,
        app_context.config_dir,
        plugin_name,
        filename,
        scope=scope,
        missing_ok=missing_ok,
    )


async def ensure_plugin_credentials(
    *,
    app_context: AppContext,
    plugin_name: str,
) -> Any:
    """Auto-generate any unset ``auto_init=True`` credential fields and return the validated model."""
    await app_context.credentials.plugins.generate(
        plugin_name,
        fields=None,
        force=False,
        only_auto_init=True,
    )
    return await app_context.credentials.plugins.load_validated(plugin_name)


async def regenerate_plugin_credential(
    field_name: str,
    *,
    app_context: AppContext,
    plugin_name: str,
) -> Any:
    """Regenerate one declarative generatable credential field and return its new ``SecretStr``."""
    from pydantic import SecretStr

    generated, revealed, _ = await app_context.credentials.plugins.generate(
        plugin_name,
        fields=[field_name],
        force=True,
        return_all_generated=True,
    )
    if not generated:
        return None
    return SecretStr(revealed[generated[0]])


async def list_plugin_files(
    prefix: str = "",
    *,
    scope: PluginFileScope = "private",
    recursive: bool = True,
    app_context: AppContext,
    plugin_name: str,
) -> list[str]:
    """List regular files in this plugin's private, shared public, or credentials directory."""
    from ..utils.threads import run_in_thread
    from .files import list_plugin_files as _list_plugin_files

    return await run_in_thread(
        _list_plugin_files,
        app_context.config_dir,
        plugin_name,
        prefix,
        scope=scope,
        recursive=recursive,
    )


async def plugin_file_exists(
    filename: str,
    *,
    scope: PluginFileScope = "private",
    app_context: AppContext,
    plugin_name: str,
) -> bool:
    """Return whether a regular file exists in this plugin's private, shared public, or credentials directory."""
    from ..utils.threads import run_in_thread
    from .files import plugin_file_exists as _plugin_file_exists

    return await run_in_thread(
        _plugin_file_exists,
        app_context.config_dir,
        plugin_name,
        filename,
        scope=scope,
    )


async def stat_plugin_file(
    filename: str,
    *,
    scope: PluginFileScope = "private",
    app_context: AppContext,
    plugin_name: str,
) -> PluginFileStat:
    """Return metadata for a regular file in this plugin's private, shared public, or credentials directory."""
    from ..utils.threads import run_in_thread
    from .files import stat_plugin_file as _stat_plugin_file

    return await run_in_thread(
        _stat_plugin_file,
        app_context.config_dir,
        plugin_name,
        filename,
        scope=scope,
    )


async def get_plugin_data_path(
    filename: str = "",
    *,
    scope: PluginDataPathScope = "private",
    app_context: AppContext,
    plugin_name: str,
):
    """Return a validated path inside this plugin's private directory or the shared public plugin directory."""
    from ..error import UserInputError
    from ..utils.threads import run_in_thread
    from .files import plugin_path

    if scope == "credentials":
        raise UserInputError(
            "Credentials scope is not accessible via get_plugin_data_path; use scoped runtime file helpers instead."
        )

    def _resolve():
        target = plugin_path(
            app_context.config_dir,
            plugin_name,
            filename,
            scope=scope,
        )
        base = plugin_path(
            app_context.config_dir,
            plugin_name,
            scope=scope,
        )
        base.mkdir(parents=True, exist_ok=True)
        return target

    return await run_in_thread(_resolve)


async def get_system_path(
    scope: str,
    *,
    app_context: AppContext,
    plugin_name: str,
) -> Path:
    """Return a validated host storage path for a granted path scope."""
    from .scopes import GRANTABLE_PATH_SCOPES

    if scope not in GRANTABLE_PATH_SCOPES:
        raise PermissionError(f"Scope '{scope}' is not a grantable system path.")

    from .scopes import require_plugin_permission

    require_plugin_permission(app_context, plugin_name, f"path:{scope}")

    raw_path = app_context.settings.get(GRANTABLE_PATH_SCOPES[scope])
    if not raw_path:
        raise FileNotFoundError(
            f"Host filesystem path for scope '{scope}' is not configured."
        )

    return Path(raw_path).expanduser().resolve()


def register_api_task(
    name: str,
    api_method: Callable[..., Any] | str,
    *,
    app_context: AppContext,
    plugin_name: str,
    options_model=None,
    default_options: dict[str, Any] | None = None,
    slot_field: str | None = None,
    timeout_seconds: float = 300,
    requires_server_lock: bool = True,
    description: str = "",
):
    """Register an API method or callable to run as a scheduled plugin task."""
    owner = f"plugin:{plugin_name}"
    bus = app_context.events
    return app_context.scheduler.tasks.register_api_task(
        name,
        api_method,
        owner=owner,
        generation=bus.owner_generation(owner),
        options_model=options_model,
        default_options=default_options,
        slot_field=slot_field,
        timeout_seconds=timeout_seconds,
        requires_server_lock=requires_server_lock,
        description=description,
    )
