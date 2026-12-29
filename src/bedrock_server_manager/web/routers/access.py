"""Manage named credentials and explicit account/server restrictions."""

import logging
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Security,
)

from ...context import AppContext
from ..deps import get_app_context
from ..deps.auth import no_store, require_permissions, require_recent_session
from ..schemas import BaseApiResponse, UserResponse
from ..schemas.access import (
    AccessPolicyInfo,
    AccessPreview,
    AccessServerInfo,
    AccountPermissionsInfo,
    AccountServerAccessInfo,
    CreatedIntegrationToken,
    CreateIntegrationToken,
    IntegrationTokenInfo,
    SetAccountPermissions,
    SetServerAccess,
)
from ..security.access_metadata import describe_access
from ..security.access_policy import ROLE_GRANTS, Permission, policy_for
from ..security.authorization import (
    NON_DELEGATABLE,
    current_authorization,
    read_only_preview,
    server_collection,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Access Management"], dependencies=[Depends(no_store)])


@router.get(
    "/access/policy",
    operation_id="get_access_policy",
    response_model=AccessPolicyInfo,
)
async def get_access_policy(
    request: Request,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCOUNT_READ]
    ),
):
    policy = policy_for(request)
    authorization = current_authorization.get()
    return AccessPolicyInfo(
        revision=authorization.revision if authorization else policy.revision,
        permissions=policy.descriptions,
        server_permissions=sorted(policy.server_permissions),
        token_permissions=sorted(
            (authorization.permissions if authorization else policy.resolve(user.role))
            - NON_DELEGATABLE
        ),
        role_permissions={role: sorted(policy.resolve(role)) for role in ROLE_GRANTS},
    )


@router.get(
    "/access/servers",
    operation_id="list_access_servers",
    response_model=list[AccessServerInfo],
)
@server_collection
async def list_access_servers(
    request: Request,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SERVERS_READ]
    ),
    context: AppContext = Depends(get_app_context),
):
    authorization = current_authorization.get()
    if authorization is None:
        raise HTTPException(401, "Not authenticated")
    server_permissions = policy_for(request).server_permissions
    servers = (
        authorization.servers
        if authorization.resource_restricted
        else await context.access_service.server_identities()
    )
    return [
        AccessServerInfo(
            id=identity,
            name=name,
            permissions=sorted(
                permission
                for permission in server_permissions
                if authorization.allows(permission, name)
            ),
        )
        for name, identity in sorted(servers.items())
        if authorization.allows(Permission.SERVERS_READ, name)
    ]


@router.get(
    "/account/tokens",
    operation_id="list_integration_tokens",
    response_model=list[IntegrationTokenInfo],
)
@describe_access("permission", additional_checks=["credential-owner"])
async def list_tokens(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    status: Literal["all", "active", "inactive"] = Query(default="all"),
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.TOKENS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    return await context.access_service.list_tokens(
        user.id, limit=limit, offset=offset, status=status
    )


@router.post(
    "/account/tokens",
    operation_id="create_integration_token",
    response_model=CreatedIntegrationToken,
    status_code=201,
)
@describe_access(
    "permission",
    additional_checks=["credential-owner", "recent-interactive-verification"],
)
async def create_token(
    request: Request,
    payload: CreateIntegrationToken,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.TOKENS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    await require_recent_session(request, user, context)
    created = await context.access_service.create_token(user, payload)
    logger.info(
        "User '%s' created integration token '%s' (id=%s).",
        user.username,
        created.credential.name,
        created.credential.id,
    )
    return created


@router.post(
    "/account/tokens/{token_id}/rotate",
    operation_id="rotate_integration_token",
    response_model=CreatedIntegrationToken,
)
@describe_access(
    "permission",
    additional_checks=["credential-owner", "recent-interactive-verification"],
)
async def rotate_token(
    token_id: str,
    request: Request,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.TOKENS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    await require_recent_session(request, user, context)
    rotated = await context.access_service.rotate_token(user, token_id)
    logger.info("User '%s' rotated integration token '%s'.", user.username, token_id)
    return rotated


@router.delete(
    "/account/tokens/{token_id}",
    operation_id="revoke_integration_token",
    response_model=BaseApiResponse,
)
@describe_access("permission", additional_checks=["credential-owner"])
async def revoke_token(
    token_id: str,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.TOKENS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    await context.access_service.revoke_token(user, user.id, token_id)
    logger.info("User '%s' revoked integration token '%s'.", user.username, token_id)
    return BaseApiResponse(status="success", message="Credential revoked")


@router.post(
    "/account/tokens/revoke-all",
    operation_id="revoke_all_integration_tokens",
    response_model=BaseApiResponse,
)
@describe_access(
    "permission",
    additional_checks=["credential-owner", "recent-interactive-verification"],
)
async def revoke_credentials(
    request: Request,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.TOKENS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    authorization = current_authorization.get()
    if authorization is None or authorization.user_id != user.id:
        raise HTTPException(401, "Account authorization unavailable")
    await require_recent_session(request, user, context)
    await context.session_service.revoke_credentials(authorization.owner_id)
    logger.info("User '%s' revoked all integration tokens.", user.username)
    return BaseApiResponse(status="success", message="Integration credentials revoked")


@router.get(
    "/access/users/{user_id}/servers",
    operation_id="get_account_server_access",
    response_model=AccountServerAccessInfo,
)
async def get_server_access(
    user_id: int,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCESS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    return await context.access_service.get_server_access(user_id)


@router.put(
    "/access/users/{user_id}/servers",
    operation_id="set_account_server_access",
    response_model=AccountServerAccessInfo,
)
async def set_server_access(
    user_id: int,
    payload: SetServerAccess,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCESS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    result = await context.access_service.set_server_access(user, user_id, payload)
    logger.info(
        "User '%s' updated server access scope for user ID %s.", user.username, user_id
    )
    return result


@router.get(
    "/access/users/{user_id}/tokens",
    operation_id="list_account_integration_tokens",
    response_model=list[IntegrationTokenInfo],
)
async def list_user_tokens(
    user_id: int,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    status: Literal["all", "active", "inactive"] = Query(default="all"),
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCESS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    return await context.access_service.list_tokens(
        user_id, limit=limit, offset=offset, status=status
    )


@router.delete(
    "/access/users/{user_id}/tokens/{token_id}",
    operation_id="revoke_account_integration_token",
    response_model=BaseApiResponse,
)
async def revoke_user_token(
    user_id: int,
    token_id: str,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCESS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    await context.access_service.revoke_token(user, user_id, token_id)
    logger.info(
        "User '%s' revoked integration token '%s' for user ID %s.",
        user.username,
        token_id,
        user_id,
    )
    return BaseApiResponse(status="success", message="Credential revoked")


@router.post(
    "/account/tokens/preview",
    operation_id="preview_integration_token",
    response_model=AccessPreview,
)
@describe_access(
    "permission", additional_checks=["credential-owner", "read-only-preview"]
)
@read_only_preview
async def preview_token(
    payload: CreateIntegrationToken,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.TOKENS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    """Inspect effective capabilities without minting or changing a credential."""
    return await context.access_service.preview_token(user, payload)


@router.post(
    "/access/users/{user_id}/servers/preview",
    operation_id="preview_account_server_access",
    response_model=AccessPreview,
)
@describe_access("permission", additional_checks=["read-only-preview"])
@read_only_preview
async def preview_server_access(
    user_id: int,
    payload: SetServerAccess,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCESS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    """Explain proposed grants against the target account's effective permissions."""
    return await context.access_service.preview_server_access(user_id, payload)


@router.get(
    "/access/users/{user_id}/permissions",
    operation_id="get_account_permissions",
    response_model=AccountPermissionsInfo,
)
async def get_account_permissions(
    user_id: int,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCESS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    """Return an account's permission mode and effective capabilities."""
    return await context.access_service.get_account_permissions(user_id)


@router.put(
    "/access/users/{user_id}/permissions",
    operation_id="set_account_permissions",
    response_model=AccountPermissionsInfo,
)
async def set_account_permissions(
    user_id: int,
    payload: SetAccountPermissions,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCESS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    """Set an account to inherit role grants or use explicit selectable permissions."""
    result = await context.access_service.set_account_permissions(
        user, user_id, payload
    )
    logger.info(
        "User '%s' updated account permissions for user ID %s (mode=%s).",
        user.username,
        user_id,
        result.mode,
    )
    return result


@router.post(
    "/access/users/{user_id}/permissions/preview",
    operation_id="preview_account_permissions",
    response_model=AccessPreview,
)
@describe_access("permission", additional_checks=["read-only-preview"])
@read_only_preview
async def preview_account_permissions(
    user_id: int,
    payload: SetAccountPermissions,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCESS_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
):
    """Preview effective account and server capabilities for a proposed permission policy."""
    return await context.access_service.preview_account_permissions(user_id, payload)
