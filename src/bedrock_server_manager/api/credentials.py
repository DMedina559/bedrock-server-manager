"""Centralized internal API functions for host and plugin credential management."""

import logging

from ..context import AppContext
from ..models.credentials import (
    BackupCredentialKeyEntry,
    BackupCredentialStatus,
    DeletePluginCredentialsRequest,
    DeletePluginCredentialsResponse,
    GeneratePluginCredentialsRequest,
    GeneratePluginCredentialsResponse,
    GetPluginCredentialsRequest,
    GetPluginCredentialsResponse,
    JwtCredentialStatus,
    ListHostCredentialsRequest,
    ListHostCredentialsResponse,
    ListPluginCredentialsRequest,
    ListPluginCredentialsResponse,
    MfaCredentialStatus,
    PluginCredentialFieldStatus,
    PluginCredentialsSummaryItem,
    RotateHostCredentialRequest,
    RotateHostCredentialResponse,
    UpdatePluginCredentialsRequest,
    UpdatePluginCredentialsResponse,
)
from ..plugins.bridge.api_bridge import api_method

logger = logging.getLogger(__name__)


def _field_status_map(raw: dict) -> dict[str, PluginCredentialFieldStatus]:
    return {key: PluginCredentialFieldStatus(**info) for key, info in raw.items()}


@api_method("list_host_credentials", expose_to_plugins=False)
async def list_host_credentials(
    request: ListHostCredentialsRequest,
    *,
    app_context: AppContext,
) -> ListHostCredentialsResponse:
    """Return non-secret status metadata for all host credentials."""
    overview = await app_context.credentials.host_overview()
    return ListHostCredentialsResponse(
        status="success",
        jwt=JwtCredentialStatus(**overview["jwt"]),
        mfa=MfaCredentialStatus(**overview["mfa"]),
        backup=BackupCredentialStatus(
            configured=overview["backup"]["configured"],
            active_key_id=overview["backup"]["active_key_id"],
            key_count=overview["backup"]["key_count"],
            keys=[
                BackupCredentialKeyEntry(**item) for item in overview["backup"]["keys"]
            ],
            updated_at=overview["backup"]["updated_at"],
            error=overview["backup"].get("error"),
        ),
    )


@api_method("rotate_host_credential", expose_to_plugins=False)
async def rotate_host_credential(
    request: RotateHostCredentialRequest,
    *,
    app_context: AppContext,
) -> RotateHostCredentialResponse:
    """Safely rotate one host credential (``jwt``, ``mfa``, or ``backup``)."""
    result = await app_context.credentials.rotate_host(request.credential_kind)
    return RotateHostCredentialResponse(
        status="success",
        message=f"Host '{request.credential_kind}' credential rotated successfully.",
        **result,
    )


@api_method("list_plugin_credentials", expose_to_plugins=False)
async def list_plugin_credentials(
    request: ListPluginCredentialsRequest,
    *,
    app_context: AppContext,
) -> ListPluginCredentialsResponse:
    """List all plugins declaring ``credentials_model`` with readiness summaries."""
    items = await app_context.credentials.plugins.list_plugins()
    return ListPluginCredentialsResponse(
        status="success",
        plugins=[
            PluginCredentialsSummaryItem(
                plugin_id=item["plugin_id"],
                readiness=item["status"],
                configured=item["configured"],
                fields=_field_status_map(item["fields"]),
                updated_at=item["updated_at"],
                error=item.get("error"),
            )
            for item in items
        ],
    )


@api_method("get_plugin_credentials", expose_to_plugins=False)
async def get_plugin_credentials(
    request: GetPluginCredentialsRequest,
    *,
    app_context: AppContext,
) -> GetPluginCredentialsResponse:
    """Return readiness metadata and sanitized write-only schema for a plugin."""
    info = await app_context.credentials.plugins.get_status(
        request.target_plugin_name, include_schema=True
    )
    return GetPluginCredentialsResponse(
        status="success",
        readiness=info["status"],
        configured=info["configured"],
        fields=_field_status_map(info["fields"]),
        updated_at=info["updated_at"],
        credentials_schema=info["credentials_schema"],
    )


@api_method("update_plugin_credentials", expose_to_plugins=False)
async def update_plugin_credentials(
    request: UpdatePluginCredentialsRequest,
    *,
    app_context: AppContext,
) -> UpdatePluginCredentialsResponse:
    """Validate and atomically update a plugin's managed credentials."""
    info = await app_context.credentials.plugins.update(
        request.target_plugin_name,
        request.credentials,
        replace=request.replace,
    )
    return UpdatePluginCredentialsResponse(
        status="success",
        message=f"Credentials updated for plugin '{request.target_plugin_name}'.",
        readiness=info["status"],
        configured=info["configured"],
        fields=_field_status_map(info["fields"]),
        updated_at=info["updated_at"],
    )


@api_method("delete_plugin_credentials", expose_to_plugins=False)
async def delete_plugin_credentials(
    request: DeletePluginCredentialsRequest,
    *,
    app_context: AppContext,
) -> DeletePluginCredentialsResponse:
    """Delete all managed credentials or a single field for a plugin."""
    deleted, info = await app_context.credentials.plugins.delete(
        request.target_plugin_name,
        field=request.field,
    )
    return DeletePluginCredentialsResponse(
        status="success",
        message=(
            f"Deleted credential field '{request.field}' for plugin '{request.target_plugin_name}'."
            if request.field
            else f"Deleted managed credentials for plugin '{request.target_plugin_name}'."
        ),
        deleted=deleted,
        readiness=info["status"],
        configured=info["configured"],
        fields=_field_status_map(info["fields"]),
        updated_at=info["updated_at"],
    )


@api_method("generate_plugin_credentials", expose_to_plugins=False)
async def generate_plugin_credentials(
    request: GeneratePluginCredentialsRequest,
    *,
    app_context: AppContext,
) -> GeneratePluginCredentialsResponse:
    """Generate unset or regenerate declarative secret fields for a plugin."""
    generated_fields, revealed, info = await app_context.credentials.plugins.generate(
        request.target_plugin_name,
        fields=request.fields,
        force=request.force,
    )
    return GeneratePluginCredentialsResponse(
        status="success",
        message=(
            f"Generated {len(generated_fields)} credential field(s) for plugin '{request.target_plugin_name}'."
            if generated_fields
            else f"No credential fields needed generation for plugin '{request.target_plugin_name}'."
        ),
        generated_fields=generated_fields,
        revealed=revealed,
        readiness=info["status"],
        configured=info["configured"],
        fields=_field_status_map(info["fields"]),
        updated_at=info["updated_at"],
    )
