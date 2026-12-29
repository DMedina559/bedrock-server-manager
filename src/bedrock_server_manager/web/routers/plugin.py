"""FastAPI router for managing the application's plugin system."""

import logging
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Security,
    UploadFile,
    status,
)

from ...api import plugins as plugins_api
from ...context import AppContext
from ...filesystem.operations import DEFAULT_PLUGIN_UPLOAD_BYTES, FileSizeLimitError
from ...models import (
    DeletePluginResponse,
    GetPluginSettingsRequest,
    GetPluginSettingsResponse,
    GetPluginStatusesRequest,
    GetPluginStatusesResponse,
    PluginSettingsPayload,
    PluginStatusSetPayload,
    PluginUploadResponse,
    ReloadPluginsRequest,
    ReloadPluginsResponse,
    ReloadSinglePluginRequest,
    ReloadSinglePluginResponse,
    SetPluginSettingResponse,
    SetPluginStatusRequest,
    SetPluginStatusResponse,
    TriggerEventPayload,
    TriggerExternalAppEventRequest,
    TriggerExternalAppEventResponse,
    UpdatePluginSettingsRequest,
)
from ...plugins.host.installer import delete_user_plugin, install_uploaded_plugin
from ..deps import get_app_context
from ..deps.auth import require_context_permission, require_permissions
from ..schemas import (
    PluginPagesResponse,
    UserResponse,
)
from ..security.access_metadata import describe_access
from ..security.access_policy import Permission
from ..security.authorization import server_collection

# bedrock_server_manager/web/routers/plugin.py


logger = logging.getLogger(__name__)

router = APIRouter(tags=["Plugin Management"])


SETTINGS_PERMISSIONS = {
    "plugin": (Permission.PLUGINS_READ, Permission.PLUGINS_MANAGE),
    "global": (Permission.SETTINGS_READ, Permission.SETTINGS_MANAGE),
    "server": (Permission.SERVERS_READ, Permission.SERVERS_CONFIGURE),
}


def settings_alternatives(index):
    return [
        {
            "condition": f"scope={scope}",
            "schemes": ["OAuth2PasswordBearer", "APIKeyCookie", "IntegrationToken"],
            "permissions": [permissions[index]],
        }
        for scope, permissions in SETTINGS_PERMISSIONS.items()
    ]


# --- API Route ---
@router.get(
    "/plugins/pages",
    operation_id="get_plugin_pages",
    response_model=PluginPagesResponse,
)
async def get_plugin_pages(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_PAGES]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> PluginPagesResponse:
    """Return a list of custom native UI pages registered by plugins."""
    pages = app_context.plugin_manager.get_native_ui_routes()
    return PluginPagesResponse.model_validate({"status": "success", "pages": pages})


@router.get(
    "/plugins",
    operation_id="list_plugins",
    response_model=GetPluginStatusesResponse,
)
async def get_plugins_status(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPluginStatusesResponse:
    """Return the statuses and metadata of all discovered plugins."""
    identity = current_user.username
    logger.debug("Get plugin statuses request by '%s'.", identity)
    return await plugins_api.get_plugin_statuses(
        request=GetPluginStatusesRequest(), app_context=app_context
    )


@router.post(
    "/plugins/trigger_event",
    operation_id="trigger_plugin_event",
    response_model=TriggerExternalAppEventResponse,
)
async def post_trigger_event(
    payload: TriggerEventPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> TriggerExternalAppEventResponse:
    """
    Allows an external source to trigger a custom plugin event within the system.
    """
    identity = current_user.username
    logger.debug(
        "Custom plugin event '%s' trigger request by '%s'.",
        payload.event_name,
        identity,
    )

    return await plugins_api.trigger_external_app_event(
        request=TriggerExternalAppEventRequest(
            event_name=payload.event_name, payload=payload.payload
        ),
        app_context=app_context,
    )


@router.post(
    "/plugins/upload",
    operation_id="upload_plugin",
    response_model=PluginUploadResponse,
)
async def post_upload_plugin(
    file: UploadFile = File(..., json_schema_extra={"format": "binary"}),
    overwrite: bool = Query(
        default=False,
        description="Overwrite an existing user plugin with the same name.",
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> PluginUploadResponse:
    """Upload, validate, and install a standalone ``.py`` or package ``.zip`` plugin."""
    primary: BaseException | None = None
    try:
        max_upload_bytes = int(
            app_context.settings.get(
                "web.max_plugin_upload_bytes", DEFAULT_PLUGIN_UPLOAD_BYTES
            )
        )
        async with app_context.marketplace.plugin_lock:
            try:
                result = await install_uploaded_plugin(
                    app_context.plugin_manager,
                    file.file,
                    file.filename,
                    overwrite=overwrite,
                    max_bytes=max_upload_bytes,
                )
            except FileSizeLimitError as error:
                raise HTTPException(
                    status_code=413,
                    detail="Uploaded plugin file exceeds the maximum allowed size.",
                ) from error
            except FileExistsError as error:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=str(error),
                ) from error
            # Manual uploads supersede any previous marketplace provenance for this plugin.
            async with app_context.storage.write_lock:
                async with app_context.storage.transaction() as session:
                    await app_context.storage.marketplace_repo.delete_installation(
                        session, result.plugin_name
                    )
        logger.info(
            "User '%s' uploaded %s plugin '%s' v%s (overrides_builtin=%s).",
            current_user.username,
            result.plugin_type,
            result.plugin_name,
            result.version,
            result.overrides_builtin,
        )
        return result
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            await file.close()
        except Exception as cleanup_error:
            if primary is None:
                raise
            primary.add_note(
                f"Upload close also failed: {type(cleanup_error).__name__}"
            )


@router.delete(
    "/plugins/{plugin_name}",
    operation_id="delete_plugin",
    response_model=DeletePluginResponse,
)
@describe_access(
    "permission",
    additional_checks=["purge-credentials-permission"],
)
async def delete_plugin(
    request: Request,
    plugin_name: str,
    purge_credentials: bool = Query(
        default=False,
        description="Also permanently delete stored credentials for this plugin.",
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_DELETE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> DeletePluginResponse:
    """Delete a user-installed plugin or revert a built-in plugin override."""
    if purge_credentials:
        await require_context_permission(
            request, current_user, Permission.CREDENTIALS_DELETE
        )
    async with app_context.marketplace.plugin_lock:
        try:
            result = await delete_user_plugin(
                app_context.plugin_manager,
                plugin_name,
                purge_credentials=purge_credentials,
            )
        except FileNotFoundError as error:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(error),
            ) from error
    logger.info(
        "User '%s' deleted user plugin '%s' (reverted_to_builtin=%s, credentials_purged=%s).",
        current_user.username,
        result.plugin_name,
        result.reverted_to_builtin,
        result.credentials_purged,
    )
    return result


@router.post(
    "/plugins/{plugin_name}",
    operation_id="set_plugin_status",
    response_model=SetPluginStatusResponse,
)
async def post_set_plugin_status(
    plugin_name: str,
    payload: PluginStatusSetPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> SetPluginStatusResponse:
    """Set the enabled or disabled status for a specific plugin."""
    identity = current_user.username
    action = "enable" if payload.enabled else "disable"
    logger.info(
        "Request to %s plugin '%s' by user '%s'.", action, plugin_name, identity
    )

    return await plugins_api.set_plugin_status(
        request=SetPluginStatusRequest(
            target_plugin_name=plugin_name, enabled=payload.enabled
        ),
        app_context=app_context,
    )


@router.post(
    "/plugins/{plugin_name}/reload",
    operation_id="reload_plugin",
    response_model=ReloadSinglePluginResponse,
)
async def post_reload_single_plugin(
    plugin_name: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ReloadSinglePluginResponse:
    """
    Reloads a single plugin by name.
    """
    identity = current_user.username
    logger.info("Request to reload plugin '%s' by user '%s'.", plugin_name, identity)

    return await plugins_api.reload_single_plugin(
        request=ReloadSinglePluginRequest(target_plugin_name=plugin_name),
        app_context=app_context,
    )


@router.put(
    "/plugins/reload",
    operation_id="reload_plugins",
    response_model=ReloadPluginsResponse,
)
async def put_reload_plugins(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ReloadPluginsResponse:
    """
    Triggers a full reload of the plugin system.
    """
    identity = current_user.username
    logger.info("Reload plugins request by '%s'.", identity)

    return await plugins_api.reload_plugins(
        request=ReloadPluginsRequest(), app_context=app_context
    )


@router.get(
    "/plugins/{plugin_name}/settings",
    operation_id="get_plugin_settings",
    response_model=GetPluginSettingsResponse,
)
@describe_access(
    "custom",
    additional_checks=["settings-scope", "query-server-access"],
    allowed_roles=["user", "moderator", "admin"],
    credential_alternatives=settings_alternatives(0),
)
@server_collection
async def get_plugin_settings(
    request: Request,
    plugin_name: str,
    scope: Literal["plugin", "global", "server"] = "plugin",
    server_name: str | None = None,
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
):
    await require_context_permission(
        request, current_user, SETTINGS_PERMISSIONS[scope][0], server_name
    )
    return await plugins_api.get_plugin_settings(
        GetPluginSettingsRequest(
            target_plugin_name=plugin_name, scope=scope, server_name=server_name
        ),
        app_context=app_context,
    )


@router.put(
    "/plugins/{plugin_name}/settings",
    operation_id="update_plugin_settings",
    response_model=SetPluginSettingResponse,
)
@describe_access(
    "custom",
    additional_checks=["settings-scope", "body-server-access"],
    allowed_roles=["admin"],
    credential_alternatives=settings_alternatives(1),
)
@server_collection
async def update_plugin_settings(
    request: Request,
    plugin_name: str,
    payload: PluginSettingsPayload,
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
):
    await require_context_permission(
        request,
        current_user,
        SETTINGS_PERMISSIONS[payload.scope][1],
        payload.server_name,
    )
    result = await plugins_api.update_plugin_settings(
        UpdatePluginSettingsRequest(
            target_plugin_name=plugin_name,
            settings=payload.settings,
            scope=payload.scope,
            server_name=payload.server_name,
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' updated settings for plugin '%s' (scope=%s, server=%s).",
        current_user.username,
        plugin_name,
        payload.scope,
        payload.server_name or "global",
    )
    return result
