import logging

from fastapi import APIRouter, Depends, Security, status

from ...api import permissions as permissions_api
from ...context import AppContext
from ...models import (
    GetPermissionsRequest,
    GetPermissionsResponse,
    PermissionsRemovePayload,
    PermissionsSetPayload,
    RemovePermissionsRequest,
    RemovePermissionsResponse,
    SetPermissionsRequest,
    SetPermissionsResponse,
)
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions
from ..schemas import UserResponse
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Server Access"])


@router.post(
    "/server/{server_name}/permissions/set",
    operation_id="set_permissions",
    response_model=SetPermissionsResponse,
    status_code=status.HTTP_200_OK,
)
async def post_permissions_set(
    payload: PermissionsSetPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PERMISSIONS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> SetPermissionsResponse:
    result = await permissions_api.set_permissions(
        request=SetPermissionsRequest(
            server_name=server_name,
            players=payload.players,
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' updated permissions for %d player(s) on server '%s'.",
        current_user.username,
        len(payload.players),
        server_name,
    )
    return result


@router.delete(
    "/server/{server_name}/permissions/remove",
    operation_id="remove_permissions",
    response_model=RemovePermissionsResponse,
    status_code=status.HTTP_200_OK,
)
async def delete_permissions_remove(
    payload: PermissionsRemovePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PERMISSIONS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> RemovePermissionsResponse:
    result = await permissions_api.remove_permissions(
        request=RemovePermissionsRequest(
            server_name=server_name,
            players=payload.players,
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' removed permissions for %d player(s) on server '%s'.",
        current_user.username,
        len(payload.players),
        server_name,
    )
    return result


@router.get(
    "/server/{server_name}/permissions/get",
    operation_id="get_permissions",
    response_model=GetPermissionsResponse,
)
async def get_permissions(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PERMISSIONS_READ]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> GetPermissionsResponse:
    return await permissions_api.get_permissions(
        request=GetPermissionsRequest.model_validate({"server_name": server_name}),
        app_context=app_context,
    )
