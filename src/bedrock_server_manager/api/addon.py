# bedrock_server_manager/api/addon.py
"""API functions for managing addons on Bedrock servers."""

import asyncio
import logging
import os
from pathlib import Path
from typing import Awaitable, Callable, TypeVar

import aiofiles.ospath

from ..context import AppContext
from ..error import (
    AppFileNotFoundError,
    SendCommandError,
    ServerNotRunningError,
    UserInputError,
)
from ..events import trigger_event
from ..failures import classify_failure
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
from ..models.common import FailureInfo
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope
from ..utils import list_content_files
from .server import server_lifecycle_manager

logger = logging.getLogger(__name__)
_AddonResponseT = TypeVar(
    "_AddonResponseT",
    UpdateSubpackResponse,
    ReorderAddonsResponse,
)
_BatchAddonResponseT = TypeVar(
    "_BatchAddonResponseT",
    ImportAddonResponse,
    EnableAddonResponse,
    DisableAddonResponse,
    UninstallAddonResponse,
)


async def _run_locked_addon_op(
    *,
    server_name: str,
    app_context: AppContext,
    response_cls: type[_AddonResponseT],
    action: Callable[[object], Awaitable[None]],
    success_message: str,
    stop_start_server: bool = False,
    restart_only_on_success: bool = True,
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
            stop_before=stop_start_server,
            start_after=stop_start_server,
            restart_on_success_only=restart_only_on_success,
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


async def _run_locked_batch_addon_op(
    *,
    server_name: str,
    app_context: AppContext,
    response_cls: type[_BatchAddonResponseT],
    item_keys: list[str],
    action: Callable[
        [object], Awaitable[tuple[list[str], list[str], dict[str, FailureInfo]]]
    ],
    verb_past: str,
    stop_start_server: bool = False,
    restart_only_on_success: bool = True,
    pre_stop_announcement: str | None = None,
) -> _BatchAddonResponseT:
    """Run a batch addon mutation under one operation lock and lifecycle cycle."""
    server = app_context.get_server(server_name)
    try:
        await server.operation_lock.acquire(timeout=300)
    except asyncio.TimeoutError:
        logger.warning(
            "An operation for '%s' is already in progress. Skipping concurrent addon batch.",
            server_name,
        )
        return response_cls(
            server_name=server_name,
            message="An addon operation is already in progress.",
            applied=[],
            skipped=item_keys,
            failed={},
        )
    try:
        if pre_stop_announcement and stop_start_server and await server.is_running():
            try:
                await server.send_command(f"say {pre_stop_announcement}")
            except (SendCommandError, ServerNotRunningError) as exc:
                logger.warning(
                    "Failed to send addon warning to '%s': %s", server_name, exc
                )
        async with server_lifecycle_manager(
            server_name,
            stop_before=stop_start_server,
            start_after=stop_start_server,
            restart_on_success_only=restart_only_on_success,
            app_context=app_context,
        ) as lifecycle:
            applied, skipped, failed = await action(server.addons)
            if failed and not applied:
                lifecycle.mark_failed()
        message = (
            f"{verb_past} {len(applied)} addon(s) for server '{server_name}' "
            f"({len(skipped)} skipped, {len(failed)} failed)."
        )
        if stop_start_server:
            message += " Server stop/start cycle handled."
        return response_cls(
            server_name=server_name,
            message=message,
            applied=applied,
            skipped=skipped,
            failed=failed,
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
    identity_keys=("server_name",),
)
async def import_addon(
    request: ImportAddonRequest,
    *,
    app_context: AppContext,
    plugin_name: str | None = None,
) -> ImportAddonResponse:
    """Installs one or more addons to a specified Bedrock server in a single batch."""

    server_name = request.server_name
    addon_file_paths = list(request.addon_file_paths)
    if plugin_name is not None:
        content_base = app_context.settings.get("paths.content")
        if not content_base:
            raise PermissionError(
                "Content directory is not configured for plugin addon imports."
            )
        allowed = (Path(content_base).expanduser().resolve() / "addons").resolve()
        validated_paths: list[str] = []
        for addon_file_path in addon_file_paths:
            requested = Path(addon_file_path).expanduser().resolve()
            if not requested.is_relative_to(allowed):
                raise PermissionError(
                    "Plugins may only import addons from the configured content addons directory."
                )
            validated_paths.append(str(requested))
        addon_file_paths = validated_paths

    addon_file_paths = list(dict.fromkeys(addon_file_paths))
    basenames = [os.path.basename(p) for p in addon_file_paths]
    item_keys = addon_file_paths if len(set(basenames)) != len(basenames) else basenames
    valid_paths: list[str] = []
    valid_keys: list[str] = []
    preflight_failed: dict[str, FailureInfo] = {}
    for path, key in zip(addon_file_paths, item_keys):
        if not await aiofiles.ospath.isfile(path):
            preflight_failed[key] = classify_failure(
                AppFileNotFoundError(path, "Addon file")
            ).error
        elif not path.lower().endswith((".mcaddon", ".mcpack")):
            preflight_failed[key] = classify_failure(
                UserInputError(
                    f"Unsupported addon file type: '{os.path.basename(path)}'. Only .mcaddon and .mcpack are supported."
                )
            ).error
        else:
            valid_paths.append(path)
            valid_keys.append(key)
    if addon_file_paths and not valid_paths:
        return ImportAddonResponse(
            server_name=server_name,
            message=(
                f"Installed 0 addon(s) for server '{server_name}' "
                f"(0 skipped, {len(preflight_failed)} failed)."
            ),
            applied=[],
            skipped=[],
            failed=preflight_failed,
        )

    async def _import_action(
        addons: object,
    ) -> tuple[list[str], list[str], dict[str, FailureInfo]]:
        applied, skipped, failed = await addons.process_addon_files_batch(  # type: ignore[attr-defined]
            valid_paths
        )
        if preflight_failed:
            merged_failed = dict(preflight_failed)
            merged_failed.update(failed)
            failed = merged_failed
        return applied, skipped, failed

    return await _run_locked_batch_addon_op(
        server_name=server_name,
        app_context=app_context,
        response_cls=ImportAddonResponse,
        item_keys=valid_keys,
        action=_import_action,
        verb_past="Installed",
        stop_start_server=request.stop_start_server,
        restart_only_on_success=request.restart_only_on_success,
        pre_stop_announcement="Installing addons...",
    )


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
    identity_keys=("server_name",),
)
async def enable_addon(
    request: EnableAddonRequest, *, app_context: AppContext
) -> EnableAddonResponse:
    """Enables one or more disabled addons for a server's active world."""
    pairs = [(item.pack_uuid, item.pack_type) for item in request.addons]
    return await _run_locked_batch_addon_op(
        server_name=request.server_name,
        app_context=app_context,
        response_cls=EnableAddonResponse,
        item_keys=[item.pack_uuid for item in request.addons],
        action=lambda addons: addons.enable_addons_batch(pairs),  # type: ignore[attr-defined]
        verb_past="Enabled",
        stop_start_server=request.stop_start_server,
        restart_only_on_success=request.restart_only_on_success,
    )


@api_method("disable_addon", required_scope=PluginScope.ADDONS_MANAGE)
@trigger_event(
    before="before_addon_disable",
    after="after_addon_disable",
    identity_keys=("server_name",),
)
async def disable_addon(
    request: DisableAddonRequest, *, app_context: AppContext
) -> DisableAddonResponse:
    """Disables one or more active addons for a server's active world, preserving files."""
    pairs = [(item.pack_uuid, item.pack_type) for item in request.addons]
    return await _run_locked_batch_addon_op(
        server_name=request.server_name,
        app_context=app_context,
        response_cls=DisableAddonResponse,
        item_keys=[item.pack_uuid for item in request.addons],
        action=lambda addons: addons.disable_addons_batch(pairs),  # type: ignore[attr-defined]
        verb_past="Disabled",
        stop_start_server=request.stop_start_server,
        restart_only_on_success=request.restart_only_on_success,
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
        stop_start_server=request.stop_start_server,
        restart_only_on_success=request.restart_only_on_success,
    )


@api_method("uninstall_addon", expose_to_plugins=False)
@trigger_event(
    before="before_addon_uninstall",
    after="after_addon_uninstall",
    identity_keys=("server_name",),
)
async def uninstall_addon(
    request: UninstallAddonRequest, *, app_context: AppContext
) -> UninstallAddonResponse:
    """Uninstalls one or more addons for a server's active world, deleting their files."""
    pairs = [(item.pack_uuid, item.pack_type) for item in request.addons]
    return await _run_locked_batch_addon_op(
        server_name=request.server_name,
        app_context=app_context,
        response_cls=UninstallAddonResponse,
        item_keys=[item.pack_uuid for item in request.addons],
        action=lambda addons: addons.remove_addons_batch(pairs),  # type: ignore[attr-defined]
        verb_past="Uninstalled",
        stop_start_server=request.stop_start_server,
        restart_only_on_success=request.restart_only_on_success,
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
        stop_start_server=request.stop_start_server,
        restart_only_on_success=request.restart_only_on_success,
    )
