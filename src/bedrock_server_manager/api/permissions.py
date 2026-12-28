from typing import Any, Dict, List

from ..context import AppContext
from ..error import AppFileNotFoundError
from ..events import trigger_event
from ..models.permissions import (
    GetPermissionsRequest,
    GetPermissionsResponse,
    RemovePermissionsRequest,
    RemovePermissionsResponse,
    SetPermissionsRequest,
    SetPermissionsResponse,
)
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope


@api_method("set_permissions", required_scope=PluginScope.PERMISSIONS_MANAGE)
@trigger_event(
    before="before_permission_change",
    after="after_permission_change",
    identity_keys=("server_name",),
)
async def set_permissions(
    request: SetPermissionsRequest, *, app_context: AppContext
) -> SetPermissionsResponse:
    """Set permission levels for a batch of players on a given server."""
    server_name = request.server_name
    players_data = [player.model_dump(mode="python") for player in request.players]
    server = app_context.get_server(server_name)
    async with server.operation_lock:
        applied, skipped = await server.permissions.set_player_permissions_batch(
            players_data
        )
    return SetPermissionsResponse(
        server_name=server_name,
        message=f"Updated permissions for {len(applied)} player(s) ({len(skipped)} skipped).",
        applied=applied,
        skipped=skipped,
    )


@api_method("remove_permissions", required_scope=PluginScope.PERMISSIONS_MANAGE)
@trigger_event(
    before="before_permission_remove",
    after="after_permission_remove",
    identity_keys=("server_name",),
)
async def remove_permissions(
    request: RemovePermissionsRequest, *, app_context: AppContext
) -> RemovePermissionsResponse:
    """Remove permission entries for a batch of players on a given server."""
    server_name = request.server_name
    xuids = [xuid.strip() for xuid in request.players]
    server = app_context.get_server(server_name)
    async with server.operation_lock:
        applied, skipped = await server.permissions.remove_player_permissions_batch(
            xuids
        )
    return RemovePermissionsResponse(
        server_name=server_name,
        message=f"Removed permissions for {len(applied)} player(s) ({len(skipped)} skipped).",
        applied=applied,
        skipped=skipped,
    )


@api_method("get_permissions", required_scope=PluginScope.PERMISSIONS_READ)
async def get_permissions(
    request: GetPermissionsRequest, *, app_context: AppContext
) -> GetPermissionsResponse:
    """Return the server's permissions configuration, formatted with player names."""
    server = app_context.get_server(request.server_name)
    permissions: List[Dict[str, Any]] = []
    storage = getattr(app_context, "_storage", None)
    try:
        permissions = await server.permissions.get_formatted_permissions(
            app_context.storage
        )
    except AppFileNotFoundError:
        permissions = []
    if storage is not None and permissions:
        alias_by_xuid, alias_by_name = await storage.get_aliases_for_players(
            xuids=[str(p["xuid"]) for p in permissions if p.get("xuid")],
            names=[str(p["name"]) for p in permissions if p.get("name")],
        )
        permissions = [
            {
                **entry,
                "alias": alias_by_xuid.get(str(entry.get("xuid") or ""))
                or alias_by_name.get(str(entry.get("name") or "").lower()),
            }
            for entry in permissions
        ]
    permissions.sort(key=lambda x: str(x.get("name", "")).lower())
    return GetPermissionsResponse.model_validate(
        {"status": "success", "permissions": permissions}
    )
