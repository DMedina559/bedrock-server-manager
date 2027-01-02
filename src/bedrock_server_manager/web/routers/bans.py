"""FastAPI router for per-server and global player bans."""

import logging

from fastapi import APIRouter, Depends, Query, Security

from ...api.ban import add_global_ban as add_global_ban_api
from ...api.ban import add_server_ban, remove_server_ban
from ...api.ban import get_global_bans as get_global_bans_api
from ...api.ban import get_server_bans as get_server_bans_api
from ...api.ban import remove_global_ban as remove_global_ban_api
from ...context import AppContext
from ...models import (
    AddGlobalBanRequest,
    AddGlobalBanResponse,
    AddServerBanRequest,
    AddServerBanResponse,
    BanAddRequest,
    BanRemoveRequest,
    GetGlobalBansRequest,
    GetGlobalBansResponse,
    GetServerBansRequest,
    GetServerBansResponse,
    RemoveGlobalBanRequest,
    RemoveGlobalBanResponse,
    RemoveServerBanRequest,
    RemoveServerBanResponse,
)
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions
from ..schemas import UserResponse
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get(
    "/server/{server_name}/bans/get",
    operation_id="get_server_bans",
    tags=["Server Access"],
    response_model=GetServerBansResponse,
)
async def get_server_bans(
    include_global: bool = Query(default=False),
    include_expired: bool = Query(default=True),
    user: UserResponse = Security(require_permissions, scopes=[Permission.BANS_READ]),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> GetServerBansResponse:
    """Get all bans for a specific server."""
    return await get_server_bans_api(
        request=GetServerBansRequest(
            server_name=server_name,
            include_global=include_global,
            include_expired=include_expired,
        ),
        app_context=app_context,
    )


@router.post(
    "/server/{server_name}/bans/add",
    operation_id="add_server_ban",
    tags=["Server Access"],
    response_model=AddServerBanResponse,
)
async def post_add_server_ban(
    payload: BanAddRequest,
    user: UserResponse = Security(require_permissions, scopes=[Permission.BANS_MANAGE]),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> AddServerBanResponse:
    """Add or update players on the server ban list."""
    result = await add_server_ban(
        request=AddServerBanRequest(
            server_name=server_name,
            players=payload.players,
            actor_user_id=user.id,
            actor_username=user.username,
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' added/updated %d ban(s) on server '%s'.",
        user.username,
        len(payload.players),
        server_name,
    )
    return result


@router.delete(
    "/server/{server_name}/bans/remove",
    operation_id="remove_server_ban",
    tags=["Server Access"],
    response_model=RemoveServerBanResponse,
)
async def delete_remove_server_ban(
    payload: BanRemoveRequest,
    user: UserResponse = Security(require_permissions, scopes=[Permission.BANS_MANAGE]),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> RemoveServerBanResponse:
    """Remove players from the server ban list."""
    result = await remove_server_ban(
        request=RemoveServerBanRequest(
            server_name=server_name,
            players=payload.players,
            reason=payload.reason,
            actor_user_id=user.id,
            actor_username=user.username,
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' removed %d ban(s) on server '%s'.",
        user.username,
        len(payload.players),
        server_name,
    )
    return result


@router.get(
    "/bans/global/get",
    operation_id="get_global_bans",
    tags=["Player Management"],
    response_model=GetGlobalBansResponse,
)
async def get_global_bans(
    include_expired: bool = Query(default=True),
    user: UserResponse = Security(require_permissions, scopes=[Permission.BANS_READ]),
    app_context: AppContext = Depends(get_app_context),
) -> GetGlobalBansResponse:
    """Get all global (all-server) bans."""
    return await get_global_bans_api(
        request=GetGlobalBansRequest(include_expired=include_expired),
        app_context=app_context,
    )


@router.post(
    "/bans/global/add",
    operation_id="add_global_ban",
    tags=["Player Management"],
    response_model=AddGlobalBanResponse,
)
async def post_add_global_ban(
    payload: BanAddRequest,
    user: UserResponse = Security(require_permissions, scopes=[Permission.BANS_MANAGE]),
    app_context: AppContext = Depends(get_app_context),
) -> AddGlobalBanResponse:
    """Add or update players on the global (all-server) ban list."""
    result = await add_global_ban_api(
        request=AddGlobalBanRequest(
            players=payload.players,
            actor_user_id=user.id,
            actor_username=user.username,
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' added/updated %d global ban(s).",
        user.username,
        len(payload.players),
    )
    return result


@router.delete(
    "/bans/global/remove",
    operation_id="remove_global_ban",
    tags=["Player Management"],
    response_model=RemoveGlobalBanResponse,
)
async def delete_remove_global_ban(
    payload: BanRemoveRequest,
    user: UserResponse = Security(require_permissions, scopes=[Permission.BANS_MANAGE]),
    app_context: AppContext = Depends(get_app_context),
) -> RemoveGlobalBanResponse:
    """Remove players from the global ban list by XUID."""
    result = await remove_global_ban_api(
        request=RemoveGlobalBanRequest(
            players=payload.players,
            reason=payload.reason,
            actor_user_id=user.id,
            actor_username=user.username,
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' removed %d global ban(s).",
        user.username,
        len(payload.players),
    )
    return result
