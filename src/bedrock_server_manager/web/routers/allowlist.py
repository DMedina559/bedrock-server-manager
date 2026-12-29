import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Security, status

from ...api import allowlist as allowlist_api
from ...context import AppContext
from ...models import (
    AddToAllowlistRequest,
    AddToAllowlistResponse,
    AllowlistAddPayload,
    AllowlistRemovePayload,
    GetAllowlistRequest,
    GetAllowlistResponse,
    RemoveFromAllowlistRequest,
    RemoveFromAllowlistResponse,
)
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions
from ..schemas import UserResponse
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Server Access"])


@router.post(
    "/server/{server_name}/allowlist/add",
    operation_id="add_allowlist_players",
    response_model=AddToAllowlistResponse,
    status_code=status.HTTP_200_OK,
)
async def post_allowlist(
    payload: AllowlistAddPayload,
    request: Request,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ALLOWLIST_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> AddToAllowlistResponse:
    identity = current_user.username
    has_alias_input = any(
        player.alias is not None and player.alias.strip() for player in payload.players
    )
    if has_alias_input:
        authorization = getattr(request.state, "authorization", None)
        if authorization is not None and not authorization.allows(
            Permission.PLAYERS_MANAGE
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Saving player aliases requires players:manage permission.",
            )
    logger.info(
        "Allowlist update requested for server '%s' by user '%s' (%s entries).",
        server_name,
        identity,
        len(payload.players),
    )
    return await allowlist_api.add_to_allowlist(
        request=AddToAllowlistRequest(
            server_name=server_name,
            players=payload.players,
        ),
        app_context=app_context,
    )


@router.get(
    "/server/{server_name}/allowlist/get",
    operation_id="get_allowlist",
    response_model=GetAllowlistResponse,
)
async def get_allowlist(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ALLOWLIST_READ]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> GetAllowlistResponse:
    return await allowlist_api.get_allowlist(
        request=GetAllowlistRequest.model_validate({"server_name": server_name}),
        app_context=app_context,
    )


@router.delete(
    "/server/{server_name}/allowlist/remove",
    operation_id="remove_allowlist_players",
    response_model=RemoveFromAllowlistResponse,
    status_code=status.HTTP_200_OK,
)
async def delete_allowlist(
    payload: AllowlistRemovePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ALLOWLIST_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> RemoveFromAllowlistResponse:
    result = await allowlist_api.remove_from_allowlist(
        request=RemoveFromAllowlistRequest(
            server_name=server_name,
            players=payload.players,
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' removed %d player(s) from allowlist for server '%s'.",
        current_user.username,
        len(payload.players),
        server_name,
    )
    return result
