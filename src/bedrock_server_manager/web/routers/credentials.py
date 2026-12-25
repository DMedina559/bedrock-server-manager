"""FastAPI router for centralized host and plugin credential management."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query, Request, Response, Security

from ...api import credentials as credentials_api
from ...context import AppContext
from ...models.credentials import (
    DeletePluginCredentialsRequest,
    DeletePluginCredentialsResponse,
    GeneratePluginCredentialsRequest,
    GeneratePluginCredentialsResponse,
    GetPluginCredentialsRequest,
    GetPluginCredentialsResponse,
    HostCredentialKind,
    ListHostCredentialsRequest,
    ListHostCredentialsResponse,
    ListPluginCredentialsRequest,
    ListPluginCredentialsResponse,
    PluginCredentialsGeneratePayload,
    PluginCredentialsUpdatePayload,
    RotateHostCredentialRequest,
    RotateHostCredentialResponse,
    UpdatePluginCredentialsRequest,
    UpdatePluginCredentialsResponse,
)
from ..access_metadata import describe_access
from ..access_policy import Permission
from ..deps import get_app_context
from ..deps.auth import require_permissions, require_recent_interactive
from ..schemas import UserResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Credentials"])


@router.get(
    "/api/credentials/host",
    operation_id="list_host_credentials",
    response_model=ListHostCredentialsResponse,
)
async def get_host_credentials(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CREDENTIALS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ListHostCredentialsResponse:
    """Return non-secret health and status metadata for host credentials."""
    logger.debug("Host credentials overview requested by '%s'.", current_user.username)
    return await credentials_api.list_host_credentials(
        ListHostCredentialsRequest(), app_context=app_context
    )


@router.post(
    "/api/credentials/host/{credential_kind}/rotate",
    operation_id="rotate_host_credential",
    response_model=RotateHostCredentialResponse,
)
@describe_access(
    "permission",
    additional_checks=["recent-interactive-verification"],
)
async def post_rotate_host_credential(
    credential_kind: HostCredentialKind,
    request: Request,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CREDENTIALS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> RotateHostCredentialResponse:
    """Rotate a host credential (``jwt``, ``mfa``, or ``backup``) with step-up verification."""
    await require_recent_interactive(request, current_user, app_context)
    logger.info(
        "User '%s' rotated host credential '%s'.",
        current_user.username,
        credential_kind,
    )
    return await credentials_api.rotate_host_credential(
        RotateHostCredentialRequest(credential_kind=credential_kind),
        app_context=app_context,
    )


@router.get(
    "/api/credentials/host/backup/{key_id}/emergency-kit",
    operation_id="download_credential_backup_emergency_kit",
    response_class=Response,
    responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}},
)
@describe_access(
    "permission",
    additional_checks=["recent-interactive-verification"],
)
async def get_credential_backup_emergency_kit(
    key_id: str,
    request: Request,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CREDENTIALS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> Response:
    """Export one host backup recovery emergency kit with step-up verification."""
    await require_recent_interactive(request, current_user, app_context)
    logger.info(
        "User '%s' exported backup emergency kit for key '%s'.",
        current_user.username,
        key_id,
    )
    kit = await app_context.credentials.backup_emergency_kit(key_id)
    return Response(
        kit,
        media_type="text/plain",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'attachment; filename="bsm-backup-emergency-kit.txt"',
        },
    )


@router.get(
    "/api/credentials/plugins",
    operation_id="list_plugin_credentials",
    response_model=ListPluginCredentialsResponse,
)
async def get_all_plugin_credentials(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CREDENTIALS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ListPluginCredentialsResponse:
    """List all plugins declaring ``credentials_model`` with readiness summaries."""
    logger.debug("Plugin credentials list requested by '%s'.", current_user.username)
    return await credentials_api.list_plugin_credentials(
        ListPluginCredentialsRequest(), app_context=app_context
    )


@router.get(
    "/api/credentials/plugins/{plugin_name}",
    operation_id="get_plugin_credentials",
    response_model=GetPluginCredentialsResponse,
)
async def get_plugin_credentials(
    plugin_name: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CREDENTIALS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPluginCredentialsResponse:
    """Return readiness metadata and sanitized write-only schema for a plugin's credentials."""
    logger.debug(
        "Get plugin credentials status request for '%s' by '%s'.",
        plugin_name,
        current_user.username,
    )
    return await credentials_api.get_plugin_credentials(
        GetPluginCredentialsRequest(target_plugin_name=plugin_name),
        app_context=app_context,
    )


@router.put(
    "/api/credentials/plugins/{plugin_name}",
    operation_id="update_plugin_credentials",
    response_model=UpdatePluginCredentialsResponse,
)
async def update_plugin_credentials(
    plugin_name: str,
    payload: PluginCredentialsUpdatePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CREDENTIALS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> UpdatePluginCredentialsResponse:
    """Write or replace a plugin's managed credentials without returning stored secret values."""
    logger.info(
        "User '%s' updated credentials for plugin '%s' (replace=%s, fields=%d).",
        current_user.username,
        plugin_name,
        payload.replace,
        len(payload.credentials),
    )
    return await credentials_api.update_plugin_credentials(
        UpdatePluginCredentialsRequest(
            target_plugin_name=plugin_name,
            credentials=payload.credentials,
            replace=payload.replace,
        ),
        app_context=app_context,
    )


@router.delete(
    "/api/credentials/plugins/{plugin_name}",
    operation_id="delete_plugin_credentials",
    response_model=DeletePluginCredentialsResponse,
)
async def delete_plugin_credentials(
    plugin_name: str,
    field: str | None = Query(
        default=None,
        description="Optional single credential field to remove; omit to delete all managed credentials.",
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CREDENTIALS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> DeletePluginCredentialsResponse:
    """Delete all managed credentials or a single credential field for a plugin."""
    logger.info(
        "User '%s' deleted credentials for plugin '%s' (field=%s).",
        current_user.username,
        plugin_name,
        field or "*",
    )
    return await credentials_api.delete_plugin_credentials(
        DeletePluginCredentialsRequest(target_plugin_name=plugin_name, field=field),
        app_context=app_context,
    )


@router.post(
    "/api/credentials/plugins/{plugin_name}/generate",
    operation_id="generate_plugin_credentials",
    response_model=GeneratePluginCredentialsResponse,
)
async def post_generate_plugin_credentials(
    plugin_name: str,
    payload: PluginCredentialsGeneratePayload,
    response: Response,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CREDENTIALS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GeneratePluginCredentialsResponse:
    """Generate unset or regenerate declarative secret fields for a plugin."""
    response.headers["Cache-Control"] = "no-store"
    logger.info(
        "User '%s' generated credentials for plugin '%s' (force=%s, fields=%s).",
        current_user.username,
        plugin_name,
        payload.force,
        payload.fields if payload.fields is not None else "*",
    )
    return await credentials_api.generate_plugin_credentials(
        GeneratePluginCredentialsRequest(
            target_plugin_name=plugin_name,
            fields=payload.fields,
            force=payload.force,
        ),
        app_context=app_context,
    )
