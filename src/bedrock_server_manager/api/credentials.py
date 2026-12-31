"""Centralized internal API functions for host and plugin credential management."""

import logging

from ..bedrock.server.identity import ServerIdentityStatus
from ..context import AppContext
from ..models.credentials import (
    BackupCredentialKeyEntry,
    BackupCredentialStatus,
    DeletePluginCredentialsRequest,
    DeletePluginCredentialsResponse,
    DeleteServerIdentityCredentialRequest,
    DeleteServerIdentityCredentialResponse,
    ExportServerIdentityCredentialRequest,
    ExportServerIdentityCredentialResponse,
    GeneratePluginCredentialsRequest,
    GeneratePluginCredentialsResponse,
    GenerateServerIdentityCredentialRequest,
    GenerateServerIdentityCredentialResponse,
    GetPluginCredentialsRequest,
    GetPluginCredentialsResponse,
    GetServerIdentityCredentialRequest,
    GetServerIdentityCredentialResponse,
    ImportServerIdentityCredentialRequest,
    ImportServerIdentityCredentialResponse,
    JwtCredentialStatus,
    ListHostCredentialsRequest,
    ListHostCredentialsResponse,
    ListPluginCredentialsRequest,
    ListPluginCredentialsResponse,
    ListServerIdentityCredentialsRequest,
    ListServerIdentityCredentialsResponse,
    MfaCredentialStatus,
    PluginCredentialFieldStatus,
    PluginCredentialsSummaryItem,
    RotateHostCredentialRequest,
    RotateHostCredentialResponse,
    SaveServerIdentityCredentialRequest,
    SaveServerIdentityCredentialResponse,
    ServerIdentityCredentialStatus,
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


def _server_identity_model(
    status: ServerIdentityStatus,
) -> ServerIdentityCredentialStatus:
    return ServerIdentityCredentialStatus(
        server_name=status.server_name,
        readiness=status.readiness,
        configured=status.configured,
        server_running=status.server_running,
        fingerprint=status.fingerprint,
        curve=status.curve,
        updated_at=status.updated_at,
        error=status.error,
    )


@api_method("list_server_identity_credentials", expose_to_plugins=False)
async def list_server_identity_credentials(
    request: ListServerIdentityCredentialsRequest,
    *,
    app_context: AppContext,
) -> ListServerIdentityCredentialsResponse:
    """List non-secret ``server_identity_key.pem`` status across all servers."""
    from ..utils import server as server_utils

    servers_data, _ = await server_utils.get_servers_data(app_context=app_context)
    items: list[ServerIdentityCredentialStatus] = []
    for entry in sorted(servers_data, key=lambda item: str(item.get("name", ""))):
        name = str(entry.get("name", ""))
        if not name:
            continue
        server = app_context.get_server(name)
        status = await server.identity.get_status()
        items.append(_server_identity_model(status))
    return ListServerIdentityCredentialsResponse(status="success", servers=items)


@api_method("get_server_identity_credential", expose_to_plugins=False)
async def get_server_identity_credential(
    request: GetServerIdentityCredentialRequest,
    *,
    app_context: AppContext,
) -> GetServerIdentityCredentialResponse:
    """Return non-secret ``server_identity_key.pem`` status for one server."""
    server = app_context.get_server(request.server_name)
    status = await server.identity.get_status()
    return GetServerIdentityCredentialResponse(
        status="success",
        identity=_server_identity_model(status),
    )


@api_method("generate_server_identity_credential", expose_to_plugins=False)
async def generate_server_identity_credential(
    request: GenerateServerIdentityCredentialRequest,
    *,
    app_context: AppContext,
) -> GenerateServerIdentityCredentialResponse:
    """Generate or rotate an unencrypted P-384 PEM identity key for a server."""
    server = app_context.get_server(request.server_name)
    status, restart_required = await server.identity.generate_identity(
        overwrite=request.overwrite
    )
    suffix = " Restart the server to activate the new key." if restart_required else ""
    verb = "Rotated" if request.overwrite else "Generated"
    return GenerateServerIdentityCredentialResponse(
        status="success",
        message=f"{verb} server identity key for '{request.server_name}'.{suffix}",
        identity=_server_identity_model(status),
        restart_required=restart_required,
    )


@api_method("save_server_identity_credential", expose_to_plugins=False)
async def save_server_identity_credential(
    request: SaveServerIdentityCredentialRequest,
    *,
    app_context: AppContext,
) -> SaveServerIdentityCredentialResponse:
    """Persist a running server's generated identity key via ``serveridentity save``."""
    server = app_context.get_server(request.server_name)
    status = await server.identity.save_running_identity()
    return SaveServerIdentityCredentialResponse(
        status="success",
        message=f"Saved server identity key for '{request.server_name}'.",
        identity=_server_identity_model(status),
    )


@api_method("import_server_identity_credential", expose_to_plugins=False)
async def import_server_identity_credential(
    request: ImportServerIdentityCredentialRequest,
    *,
    app_context: AppContext,
) -> ImportServerIdentityCredentialResponse:
    """Validate and install an unencrypted P-384 PEM identity key for a server."""
    server = app_context.get_server(request.server_name)
    status, restart_required = await server.identity.import_pem(request.pem)
    suffix = " Restart the server to activate the new key." if restart_required else ""
    return ImportServerIdentityCredentialResponse(
        status="success",
        message=f"Imported server identity key for '{request.server_name}'.{suffix}",
        identity=_server_identity_model(status),
        restart_required=restart_required,
    )


@api_method("delete_server_identity_credential", expose_to_plugins=False)
async def delete_server_identity_credential(
    request: DeleteServerIdentityCredentialRequest,
    *,
    app_context: AppContext,
) -> DeleteServerIdentityCredentialResponse:
    """Delete a server's saved ``keys/server_identity_key.pem`` file."""
    server = app_context.get_server(request.server_name)
    deleted, restart_required, status = await server.identity.delete_identity()
    if deleted:
        suffix = (
            " Restart the server to generate a new identity key."
            if restart_required
            else ""
        )
        msg = f"Deleted server identity key for '{request.server_name}'.{suffix}"
    else:
        msg = f"No saved server identity key found for '{request.server_name}'."
    return DeleteServerIdentityCredentialResponse(
        status="success",
        message=msg,
        deleted=deleted,
        restart_required=restart_required,
        identity=_server_identity_model(status),
    )


@api_method("export_server_identity_credential", expose_to_plugins=False)
async def export_server_identity_credential(
    request: ExportServerIdentityCredentialRequest,
    *,
    app_context: AppContext,
) -> ExportServerIdentityCredentialResponse:
    """Return the validated PEM contents of ``keys/server_identity_key.pem``."""
    server = app_context.get_server(request.server_name)
    pem_text = await server.identity.export_pem()
    return ExportServerIdentityCredentialResponse(status="success", pem=pem_text)
