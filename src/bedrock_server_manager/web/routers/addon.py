"""
Router for addon-related endpoints.
"""

import logging
import os

import aiofiles.ospath
import bsm_frontend
from fastapi import APIRouter, Depends, HTTPException, Query, Security, status
from fastapi.responses import FileResponse

from ...api import addon as addon_api
from ...context import AppContext
from ...error import AppFileNotFoundError
from ...filesystem.storage import list_file_sizes
from ...foundation.concurrency import run_in_thread
from ...models import (
    AddonBatchActionPayload,
    AddonInstallPayload,
    AddonReorderPayload,
    AddonSubpackPayload,
    ContentFileInfo,
    DisableAddonRequest,
    EnableAddonRequest,
    ImportAddonRequest,
    ListAvailableAddonsRequest,
    ListAvailableAddonsResponse,
    ListInstalledAddonsRequest,
    ListInstalledAddonsResponse,
    ReorderAddonsRequest,
    TaskAcceptedResponse,
    UninstallAddonRequest,
    UpdateSubpackRequest,
)
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions
from ..schemas.users import UserResponse
from ..security.access_policy import Permission
from ..security.authorization import current_authorization
from .content import resolve_content_file

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Addon Management"])
STATIC_DIR = bsm_frontend.get_static_dir()


@router.get(
    "/content/addons",
    operation_id="list_available_addons",
    response_model=ListAvailableAddonsResponse,
)
async def get_addons(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CONTENT_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ListAvailableAddonsResponse:
    """Return a list of available .mcaddon or .mcpack template files."""
    identity = current_user.username
    logger.debug("List available addons request by user '%s'.", identity)
    api_result = await addon_api.list_available_addons(
        request=ListAvailableAddonsRequest(), app_context=app_context
    )

    basenames = [os.path.basename(f) for f in api_result.files]
    file_sizes = await run_in_thread(list_file_sizes, api_result.files)
    items = [
        ContentFileInfo(filename=name, size_bytes=size, modified_at=mtime)
        for name, size, mtime in file_sizes
    ]
    return ListAvailableAddonsResponse(files=basenames, items=items)


@router.get(
    "/server/{server_name}/addons",
    operation_id="list_server_addons",
    response_model=ListInstalledAddonsResponse,
)
async def get_server_addons(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ADDONS_READ]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> ListInstalledAddonsResponse:
    """Return a list of addons installed on a server's active world."""
    identity = current_user.username
    logger.debug(
        "List world addons for '%s' requested by user '%s'.", server_name, identity
    )
    result = await addon_api.list_installed_addons(
        request=ListInstalledAddonsRequest.model_validate({"server_name": server_name}),
        app_context=app_context,
    )
    authorization = current_authorization.get()
    addons = result.addons
    if authorization is not None and not authorization.allows(
        Permission.ADDONS_MANAGE, server_name
    ):
        # Read-only consumers need inventory and icon availability, not host paths.
        addons = addons.model_copy(
            update={
                group: [
                    pack.model_copy(
                        update={
                            "path": None,
                            "icon": "pack_icon.png" if pack.icon else None,
                        }
                    )
                    for pack in getattr(addons, group)
                ]
                for group in ("behavior_packs", "resource_packs")
            }
        )
    return ListInstalledAddonsResponse(status="success", addons=addons)


@router.post(
    "/server/{server_name}/addon/enable",
    operation_id="enable_addon",
    response_model=TaskAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_enable_addon(
    payload: AddonBatchActionPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ADDONS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """
    Initiates a background task to enable one or more addons on a server.
    """
    identity = current_user.username
    logger.info(
        "Enable %s addon(s) for '%s' requested by user '%s'.",
        len(payload.addons),
        server_name,
        identity,
    )
    task_id = await app_context.task_manager.run_task(
        addon_api.enable_addon,
        username=current_user.username,
        app_context=app_context,
        request=EnableAddonRequest(
            server_name=server_name,
            addons=payload.addons,
            stop_start_server=payload.stop_start_server,
            restart_only_on_success=payload.restart_only_on_success,
        ),
    )
    return TaskAcceptedResponse(
        status="accepted",
        message=f"Addon enable for server '{server_name}' initiated in background.",
        task_id=task_id,
    )


@router.post(
    "/server/{server_name}/addon/disable",
    operation_id="disable_addon",
    response_model=TaskAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_disable_addon(
    payload: AddonBatchActionPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ADDONS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """
    Initiates a background task to disable one or more addons on a server.
    """
    identity = current_user.username
    logger.info(
        "Disable %s addon(s) for '%s' requested by user '%s'.",
        len(payload.addons),
        server_name,
        identity,
    )
    task_id = await app_context.task_manager.run_task(
        addon_api.disable_addon,
        username=current_user.username,
        app_context=app_context,
        request=DisableAddonRequest(
            server_name=server_name,
            addons=payload.addons,
            stop_start_server=payload.stop_start_server,
            restart_only_on_success=payload.restart_only_on_success,
        ),
    )
    return TaskAcceptedResponse(
        status="accepted",
        message=f"Addon disable for server '{server_name}' initiated in background.",
        task_id=task_id,
    )


@router.post(
    "/server/{server_name}/addon/subpack",
    operation_id="update_addon_subpack",
    response_model=TaskAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_update_subpack(
    payload: AddonSubpackPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ADDONS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """
    Initiates a background task to update an addon's active subpack.
    """
    identity = current_user.username
    logger.info(
        "Update addon subpack for '%s' requested by user '%s'.", server_name, identity
    )
    subpack_name = payload.subpack_name
    task_id = await app_context.task_manager.run_task(
        addon_api.update_subpack,
        username=current_user.username,
        app_context=app_context,
        request=UpdateSubpackRequest(
            server_name=server_name,
            pack_uuid=payload.pack_uuid,
            pack_type=payload.pack_type,
            subpack_name=subpack_name,
            stop_start_server=payload.stop_start_server,
            restart_only_on_success=payload.restart_only_on_success,
        ),
    )
    return TaskAcceptedResponse(
        status="accepted",
        message=f"Addon subpack update for server '{server_name}' initiated in background.",
        task_id=task_id,
    )


@router.delete(
    "/server/{server_name}/addon/uninstall",
    operation_id="uninstall_addon",
    response_model=TaskAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_uninstall_addon(
    payload: AddonBatchActionPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ADDONS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """
    Initiates a background task to uninstall one or more addons on a server.
    """
    identity = current_user.username
    logger.info(
        "Uninstall %s addon(s) for '%s' requested by user '%s'.",
        len(payload.addons),
        server_name,
        identity,
    )
    task_id = await app_context.task_manager.run_task(
        addon_api.uninstall_addon,
        username=current_user.username,
        app_context=app_context,
        request=UninstallAddonRequest(
            server_name=server_name,
            addons=payload.addons,
            stop_start_server=payload.stop_start_server,
            restart_only_on_success=payload.restart_only_on_success,
        ),
    )
    return TaskAcceptedResponse(
        status="accepted",
        message=f"Addon uninstall for server '{server_name}' initiated in background.",
        task_id=task_id,
    )


@router.post(
    "/server/{server_name}/addon/reorder",
    operation_id="reorder_addons",
    response_model=TaskAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_reorder_addons(
    payload: AddonReorderPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ADDONS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """
    Initiates a background task to reorder active addons on a server.
    """
    identity = current_user.username
    logger.info(
        "Reorder addons for '%s' requested by user '%s'.", server_name, identity
    )
    task_id = await app_context.task_manager.run_task(
        addon_api.reorder_addons,
        username=current_user.username,
        app_context=app_context,
        request=ReorderAddonsRequest(
            server_name=server_name,
            uuids=payload.uuids,
            pack_type=payload.pack_type,
            stop_start_server=payload.stop_start_server,
            restart_only_on_success=payload.restart_only_on_success,
        ),
    )
    return TaskAcceptedResponse(
        status="accepted",
        message=f"Addon reorder for server '{server_name}' initiated in background.",
        task_id=task_id,
    )


@router.post(
    "/server/{server_name}/addon/install",
    operation_id="install_addon",
    response_model=TaskAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_install_addon(
    payload: AddonInstallPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ADDONS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """
    Initiates a background task to install one or more addons from .mcaddon or .mcpack files.
    """
    identity = current_user.username
    selected_filenames = payload.files
    logger.info(
        "Addon install of %s file(s) for '%s' by user '%s'.",
        len(selected_filenames),
        server_name,
        identity,
    )

    resolved_paths = [
        str(await resolve_content_file(app_context, "addons", filename))
        for filename in selected_filenames
    ]

    task_id = await app_context.task_manager.run_task(
        addon_api.import_addon,
        username=current_user.username,
        app_context=app_context,
        request=ImportAddonRequest(
            server_name=server_name,
            addon_file_paths=resolved_paths,
            stop_start_server=payload.stop_start_server,
            restart_only_on_success=payload.restart_only_on_success,
        ),
    )

    return TaskAcceptedResponse(
        status="accepted",
        message=f"Addon install of {len(selected_filenames)} file(s) for server '{server_name}' initiated in background.",
        task_id=task_id,
    )


@router.get(
    "/server/{server_name}/addon/icon",
    operation_id="get_server_addon_icon",
    responses={
        200: {
            "content": {
                media: {"schema": {"type": "string", "format": "binary"}}
                for media in ("image/png", "image/jpeg", "image/vnd.microsoft.icon")
            }
        }
    },
    response_class=FileResponse,
)
async def get_server_addon_icon(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ADDONS_READ]
    ),
    server_name: str = Depends(validate_server_exists),
    pack_type: str = Query(...),
    uuid: str = Query(...),
    app_context: AppContext = Depends(get_app_context),
):
    """
    Serves the pack_icon.png image file for a specified addon, or a default icon if not found.
    """
    logger.debug("Get addon icon for '%s' requested.", server_name)

    try:
        result = await addon_api.list_installed_addons(
            request=ListInstalledAddonsRequest.model_validate(
                {"server_name": server_name}
            ),
            app_context=app_context,
        )

        # Determine the key to search in based on pack_type
        addons_data = result.addons
        packs = (
            addons_data.behavior_packs
            if pack_type == "behavior"
            else addons_data.resource_packs
        )

        icon_path = None
        for pack in packs:
            if pack.uuid == uuid and pack.icon:
                icon_path = pack.icon
                break

        if icon_path and await aiofiles.ospath.isfile(icon_path):
            return FileResponse(
                icon_path,
                media_type="image/png",
                headers={"Cache-Control": "private, no-store"},
            )

        logger.debug(
            "Addon icon not found for uuid '%s'. Serving default world icon.", uuid
        )
        raise AppFileNotFoundError("Addon Icon not found", "Addon Icon")

    except AppFileNotFoundError:
        # Fallback to the default world icon
        default_icon_path = os.path.join(STATIC_DIR, "image", "icon", "favicon.ico")
        if await aiofiles.ospath.isfile(default_icon_path):
            return FileResponse(
                default_icon_path,
                media_type="image/vnd.microsoft.icon",
                headers={"Cache-Control": "private, no-store"},
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Default icon not found.",
            )
