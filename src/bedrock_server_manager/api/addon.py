# bedrock_server_manager/api/addon.py
"""API functions for managing addons on Bedrock servers."""

import asyncio
import logging
import os
from typing import Awaitable, Callable, TypeVar

from ..context import AppContext
from ..error import (
    AppFileNotFoundError,
    SendCommandError,
    ServerNotRunningError,
)
from ..events import trigger_event
from ..models.addon import (
    DisableAddonRequest,
    DisableAddonResponse,
    EnableAddonRequest,
    EnableAddonResponse,
    ImportAddonRequest,
    ImportAddonResponse,
    ListAvailableAddonsRequest,
    ListAvailableAddonsResponse,
    ListInstalledAddonsRequest,
    ListInstalledAddonsResponse,
    ReorderAddonsRequest,
    ReorderAddonsResponse,
    UninstallAddonRequest,
    UninstallAddonResponse,
    UpdateSubpackRequest,
    UpdateSubpackResponse,
)
from ..plugins.api_bridge import api_method
from ..plugins.scopes import PluginScope
from ..utils import list_content_files
from .server import server_lifecycle_manager

logger = logging.getLogger(__name__)
_AddonResponseT = TypeVar(
    "_AddonResponseT",
    EnableAddonResponse,
    DisableAddonResponse,
    UpdateSubpackResponse,
    UninstallAddonResponse,
    ReorderAddonsResponse,
)


async def _run_locked_addon_op(
    *,
    server_name: str,
    app_context: AppContext,
    response_cls: type[_AddonResponseT],
    action: Callable[[object], Awaitable[None]],
    success_message: str,
) -> _AddonResponseT:
    """Run an addon mutation under the server operation lock and lifecycle manager."""
    server = app_context.get_server(server_name)
    try:
        await server.operation_lock.acquire(timeout=300)
    except asyncio.TimeoutError:
        return response_cls(
            server_name=server_name,
            status="skipped",
            message="An addon operation is already in progress.",
        )
    try:
        async with server_lifecycle_manager(
            server_name,
            stop_before=True,
            start_after=True,
            restart_on_success_only=True,
            app_context=app_context,
        ):
            await action(server.addons)
        return response_cls(
            server_name=server_name,
            status="success",
            message=success_message,
        )
    finally:
        server.operation_lock.release()


@api_method("list_available_addons", required_scope=PluginScope.CONTENT_READ)
async def list_available_addons(
    request: ListAvailableAddonsRequest, *, app_context: AppContext
) -> ListAvailableAddonsResponse:
    """Lists available .mcaddon and .mcpack files from the content directory."""
    logger.debug("Requesting list of available addons.")
    content_dir = app_context.settings.get("paths.content")
    addons = await list_content_files(content_dir, "addons", [".mcpack", ".mcaddon"])
    return ListAvailableAddonsResponse.model_validate(
        {"status": "success", "files": addons}
    )


@api_method("import_addon", required_scope=PluginScope.ADDONS_MANAGE)
@trigger_event(
    before="before_addon_import",
    after="after_addon_import",
    identity_keys=("server_name", "addon_file_path"),
)
async def import_addon(
    request: ImportAddonRequest,
    *,
    app_context: AppContext,
    plugin_name: str | None = None,
) -> ImportAddonResponse:
    """Installs an addon to a specified Bedrock server."""
    from pathlib import Path

    import aiofiles.ospath

    server_name = request.server_name
    addon_file_path = request.addon_file_path
    stop_start_server = request.stop_start_server
    restart_only_on_success = request.restart_only_on_success
    if plugin_name is not None:
        content_base = app_context.settings.get("paths.content")
        if not content_base:
            raise PermissionError(
                "Content directory is not configured for plugin addon imports."
            )
        allowed = (Path(content_base).expanduser().resolve() / "addons").resolve()
        requested = Path(addon_file_path).expanduser().resolve()
        if not requested.is_relative_to(allowed):
            raise PermissionError(
                "Plugins may only import addons from the configured content addons directory."
            )
        addon_file_path = str(requested)
    if not await aiofiles.ospath.isfile(addon_file_path):
        raise AppFileNotFoundError(addon_file_path, "Addon file")
    server = app_context.get_server(server_name)
    try:
        await server.operation_lock.acquire(timeout=300)
    except asyncio.TimeoutError:
        logger.warning(
            "An operation for '%s' is already in progress. Skipping concurrent import.",
            server_name,
        )
        return ImportAddonResponse(
            server_name=server_name,
            status="skipped",
            message="An addon operation is already in progress.",
        )
    try:
        addon_filename = os.path.basename(addon_file_path)
        logger.debug(
            "Initiating addon import for '%s' from '%s'. Stop/Start: %s, RestartOnSuccess: %s",
            server_name,
            addon_filename,
            stop_start_server,
            restart_only_on_success,
        )
        if await server.is_running():
            try:
                await server.send_command("say Installing addon...")
            except (SendCommandError, ServerNotRunningError) as e:
                logger.warning(
                    "Failed to send addon installation warning to '%s': %s",
                    server_name,
                    e,
                )
        async with server_lifecycle_manager(
            server_name,
            stop_before=stop_start_server,
            start_after=stop_start_server,
            restart_on_success_only=restart_only_on_success,
            app_context=app_context,
        ):
            logger.debug(
                "Processing addon file '%s' for server '%s'...",
                addon_filename,
                server_name,
            )
            await server.addons.process_addon_file(addon_file_path)
            logger.debug(
                "Core addon processing completed for '%s' on '%s'.",
                addon_filename,
                server_name,
            )
        message = f"Addon '{addon_filename}' installed successfully for server '{server_name}'."
        if stop_start_server:
            message += " Server stop/start cycle handled."
        return ImportAddonResponse(
            server_name=server_name, status="success", message=message
        )
    finally:
        server.operation_lock.release()


@api_method("list_installed_addons", required_scope=PluginScope.ADDONS_READ)
async def list_installed_addons(
    request: ListInstalledAddonsRequest, *, app_context: AppContext
) -> ListInstalledAddonsResponse:
    """Lists all addons for a server's active world."""
    server_name = request.server_name
    server = app_context.get_server(server_name)
    return ListInstalledAddonsResponse.model_validate(
        {"status": "success", "addons": await server.addons.list_installed_addons()}
    )


@api_method("enable_addon", required_scope=PluginScope.ADDONS_MANAGE)
@trigger_event(
    before="before_addon_enable",
    after="after_addon_enable",
    identity_keys=("server_name", "pack_uuid"),
)
async def enable_addon(
    request: EnableAddonRequest, *, app_context: AppContext
) -> EnableAddonResponse:
    """Enables a disabled addon for a server's active world."""
    return await _run_locked_addon_op(
        server_name=request.server_name,
        app_context=app_context,
        response_cls=EnableAddonResponse,
        action=lambda addons: addons.enable_addon(  # type: ignore[attr-defined]
            pack_uuid=request.pack_uuid, pack_type=request.pack_type
        ),
        success_message=f"Successfully enabled pack '{request.pack_uuid}'.",
    )


@api_method("disable_addon", required_scope=PluginScope.ADDONS_MANAGE)
@trigger_event(
    before="before_addon_disable",
    after="after_addon_disable",
    identity_keys=("server_name", "pack_uuid"),
)
async def disable_addon(
    request: DisableAddonRequest, *, app_context: AppContext
) -> DisableAddonResponse:
    """Disables an active addon for a server's active world, preserving files."""
    return await _run_locked_addon_op(
        server_name=request.server_name,
        app_context=app_context,
        response_cls=DisableAddonResponse,
        action=lambda addons: addons.disable_addon(  # type: ignore[attr-defined]
            pack_uuid=request.pack_uuid, pack_type=request.pack_type
        ),
        success_message=f"Successfully disabled pack '{request.pack_uuid}'.",
    )


@api_method("update_subpack", required_scope=PluginScope.ADDONS_MANAGE)
@trigger_event(
    before="before_addon_subpack_update",
    after="after_addon_subpack_update",
    identity_keys=("server_name", "pack_uuid"),
)
async def update_subpack(
    request: UpdateSubpackRequest, *, app_context: AppContext
) -> UpdateSubpackResponse:
    """Updates the active subpack for an addon on a server's active world."""
    return await _run_locked_addon_op(
        server_name=request.server_name,
        app_context=app_context,
        response_cls=UpdateSubpackResponse,
        action=lambda addons: addons.update_subpack(  # type: ignore[attr-defined]
            pack_uuid=request.pack_uuid,
            pack_type=request.pack_type,
            subpack_name=request.subpack_name,
        ),
        success_message=f"Successfully updated subpack for pack '{request.pack_uuid}'.",
    )


@api_method("uninstall_addon", expose_to_plugins=False)
@trigger_event(
    before="before_addon_uninstall",
    after="after_addon_uninstall",
    identity_keys=("server_name", "pack_uuid"),
)
async def uninstall_addon(
    request: UninstallAddonRequest, *, app_context: AppContext
) -> UninstallAddonResponse:
    """Uninstalls an addon for a server's active world, deleting its files."""
    return await _run_locked_addon_op(
        server_name=request.server_name,
        app_context=app_context,
        response_cls=UninstallAddonResponse,
        action=lambda addons: addons.remove_addon(  # type: ignore[attr-defined]
            pack_uuid=request.pack_uuid, pack_type=request.pack_type
        ),
        success_message=f"Successfully uninstalled pack '{request.pack_uuid}'.",
    )


@api_method("reorder_addons", required_scope=PluginScope.ADDONS_MANAGE)
@trigger_event(
    before="before_addon_reorder",
    after="after_addon_reorder",
    identity_keys=("server_name",),
)
async def reorder_addons(
    request: ReorderAddonsRequest, *, app_context: AppContext
) -> ReorderAddonsResponse:
    """Reorder the active addons for a server's active world."""
    return await _run_locked_addon_op(
        server_name=request.server_name,
        app_context=app_context,
        response_cls=ReorderAddonsResponse,
        action=lambda addons: addons.reorder_addons(  # type: ignore[attr-defined]
            uuids=request.uuids, pack_type=request.pack_type
        ),
        success_message=f"Successfully reordered {request.pack_type} packs.",
    )
