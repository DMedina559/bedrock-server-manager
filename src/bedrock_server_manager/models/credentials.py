"""Pydantic request, response, and payload models for the centralized credentials API."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, JsonValue

from .common import ActionResponse, APIRequest, NonEmptyStr, SuccessResponse

HostCredentialKind = Literal["jwt", "mfa", "backup"]
CredentialReadiness = Literal[
    "unconfigured", "incomplete", "invalid", "configured", "corrupt"
]


class JwtCredentialStatus(BaseModel):
    """Non-secret status metadata for the host JWT signing key."""

    configured: bool
    updated_at: Optional[datetime] = None
    fingerprint: Optional[str] = None
    active_sessions_count: int = 0
    error: Optional[str] = None


class MfaCredentialStatus(BaseModel):
    """Non-secret status metadata for the host MFA encryption key."""

    configured: bool
    updated_at: Optional[datetime] = None
    fingerprint: Optional[str] = None
    enrolled_accounts_count: int = 0
    error: Optional[str] = None


class BackupCredentialKeyEntry(BaseModel):
    """Non-secret metadata for one backup key in the host keyring."""

    key_id: str
    created_at: str


class BackupCredentialStatus(BaseModel):
    """Non-secret status metadata for the host backup encryption keyring."""

    configured: bool
    active_key_id: Optional[str] = None
    key_count: int = 0
    keys: List[BackupCredentialKeyEntry] = Field(default_factory=list)
    updated_at: Optional[datetime] = None
    error: Optional[str] = None


class ListHostCredentialsRequest(APIRequest):
    """Request model for listing host credential metadata."""


class ListHostCredentialsResponse(SuccessResponse):
    """Response model containing non-secret host credential status metadata."""

    jwt: JwtCredentialStatus
    mfa: MfaCredentialStatus
    backup: BackupCredentialStatus


class RotateHostCredentialRequest(APIRequest):
    """Request model for rotating a host credential."""

    credential_kind: HostCredentialKind


class RotateHostCredentialResponse(ActionResponse):
    """Response model returned after safely rotating a host credential."""

    kind: HostCredentialKind
    configured: bool
    updated_at: Optional[datetime] = None
    fingerprint: Optional[str] = None
    sessions_revoked: Optional[int] = None
    reencrypted_accounts: Optional[int] = None
    active_key_id: Optional[str] = None
    key_count: Optional[int] = None


class PluginCredentialFieldStatus(BaseModel):
    """Per-field metadata for one declared plugin credential field."""

    configured: bool
    required: bool
    generatable: bool = False
    generator_kind: Optional[str] = None
    auto_init: bool = False
    reveal_once: bool = False


class PluginCredentialsSummaryItem(BaseModel):
    """Summary metadata for one plugin declaring ``credentials_model``."""

    plugin_id: str
    readiness: CredentialReadiness
    configured: bool
    fields: Dict[str, PluginCredentialFieldStatus] = Field(default_factory=dict)
    updated_at: Optional[datetime] = None
    error: Optional[str] = None


class ListPluginCredentialsRequest(APIRequest):
    """Request model for listing plugins with declared credential schemas."""


class ListPluginCredentialsResponse(SuccessResponse):
    """Response model listing all plugins declaring ``credentials_model``."""

    plugins: List[PluginCredentialsSummaryItem] = Field(default_factory=list)


class GetPluginCredentialsRequest(APIRequest):
    """Request model for reading a plugin's credential status and write-only schema."""

    target_plugin_name: NonEmptyStr


class GetPluginCredentialsResponse(SuccessResponse):
    """Response model containing a plugin's readiness status and sanitized schema."""

    readiness: CredentialReadiness
    configured: bool
    fields: Dict[str, PluginCredentialFieldStatus] = Field(default_factory=dict)
    updated_at: Optional[datetime] = None
    credentials_schema: Dict[str, JsonValue] = Field(default_factory=dict)


class PluginCredentialsUpdatePayload(APIRequest):
    """HTTP payload for writing or replacing a plugin's managed credentials."""

    credentials: Dict[str, JsonValue] = Field(
        ...,
        description="Credential field values to write; secret values are never returned.",
    )
    replace: bool = Field(
        default=False,
        description="When true, replace all stored credentials instead of merging with existing fields.",
    )


class UpdatePluginCredentialsRequest(PluginCredentialsUpdatePayload):
    """API request model for writing or replacing a plugin's managed credentials."""

    target_plugin_name: NonEmptyStr


class UpdatePluginCredentialsResponse(ActionResponse):
    """Write-only response model returned after updating plugin credentials."""

    readiness: CredentialReadiness
    configured: bool
    fields: Dict[str, PluginCredentialFieldStatus] = Field(default_factory=dict)
    updated_at: Optional[datetime] = None


class DeletePluginCredentialsRequest(APIRequest):
    """API request model for deleting all or one managed credential field."""

    target_plugin_name: NonEmptyStr
    field: Optional[NonEmptyStr] = None


class DeletePluginCredentialsResponse(ActionResponse):
    """Response model returned after deleting plugin credentials."""

    deleted: bool = False
    readiness: CredentialReadiness
    configured: bool
    fields: Dict[str, PluginCredentialFieldStatus] = Field(default_factory=dict)
    updated_at: Optional[datetime] = None


class PluginCredentialsGeneratePayload(APIRequest):
    """HTTP payload for generating or regenerating declarative plugin credentials."""

    fields: Optional[List[NonEmptyStr]] = None
    force: bool = False


class GeneratePluginCredentialsRequest(PluginCredentialsGeneratePayload):
    """API request model for generating or regenerating declarative plugin credentials."""

    target_plugin_name: NonEmptyStr


class GeneratePluginCredentialsResponse(ActionResponse):
    """Response model returned after generating declarative plugin credentials.

    ``revealed`` only contains plaintext values for fields explicitly marked
    ``reveal_once=True`` and is returned once at generation time.
    """

    generated_fields: List[str] = Field(default_factory=list)
    revealed: Dict[str, str] = Field(default_factory=dict)
    readiness: CredentialReadiness
    configured: bool
    fields: Dict[str, PluginCredentialFieldStatus] = Field(default_factory=dict)
    updated_at: Optional[datetime] = None


class ServerIdentityCredentialStatus(BaseModel):
    """Non-secret status metadata for one Bedrock server's ``server_identity_key.pem``."""

    server_name: str
    readiness: CredentialReadiness
    configured: bool
    server_running: bool
    fingerprint: Optional[str] = None
    curve: Optional[str] = None
    updated_at: Optional[datetime] = None
    error: Optional[str] = None


class ListServerIdentityCredentialsRequest(APIRequest):
    """Request model for listing identity key status across all Bedrock servers."""


class ListServerIdentityCredentialsResponse(SuccessResponse):
    """Response model listing non-secret server identity key metadata."""

    servers: List[ServerIdentityCredentialStatus] = Field(default_factory=list)


class GetServerIdentityCredentialRequest(APIRequest):
    """Request model for reading one server's identity key status."""

    server_name: NonEmptyStr


class GetServerIdentityCredentialResponse(SuccessResponse):
    """Response model containing one server's identity key status."""

    identity: ServerIdentityCredentialStatus


class SaveServerIdentityCredentialRequest(APIRequest):
    """Request model for saving a running server's generated identity via BDS."""

    server_name: NonEmptyStr


class SaveServerIdentityCredentialResponse(ActionResponse):
    """Response model returned after saving a running server's identity key."""

    identity: ServerIdentityCredentialStatus


class ServerIdentityGeneratePayload(APIRequest):
    """HTTP payload for generating or rotating a server's P-384 identity PEM key."""

    overwrite: bool = Field(
        default=False,
        description="When true, replace an existing saved identity key.",
    )


class GenerateServerIdentityCredentialRequest(ServerIdentityGeneratePayload):
    """API request model for generating or rotating a server identity PEM key."""

    server_name: NonEmptyStr


class GenerateServerIdentityCredentialResponse(ActionResponse):
    """Response model returned after generating or rotating a server identity key."""

    identity: ServerIdentityCredentialStatus
    restart_required: bool = False


class ServerIdentityImportPayload(APIRequest):
    """HTTP payload for importing an unencrypted P-384 PEM identity key."""

    pem: NonEmptyStr = Field(
        ...,
        description="Unencrypted P-384 (secp384r1) private-key PEM content.",
    )


class ImportServerIdentityCredentialRequest(ServerIdentityImportPayload):
    """API request model for importing a server identity PEM key."""

    server_name: NonEmptyStr


class ImportServerIdentityCredentialResponse(ActionResponse):
    """Response model returned after importing a server identity PEM key."""

    identity: ServerIdentityCredentialStatus
    restart_required: bool = False


class DeleteServerIdentityCredentialRequest(APIRequest):
    """API request model for deleting a server's saved identity key."""

    server_name: NonEmptyStr


class DeleteServerIdentityCredentialResponse(ActionResponse):
    """Response model returned after deleting a server's saved identity key."""

    deleted: bool = False
    restart_required: bool = False
    identity: ServerIdentityCredentialStatus


class ExportServerIdentityCredentialRequest(APIRequest):
    """API request model for exporting a server's saved identity PEM key."""

    server_name: NonEmptyStr


class ExportServerIdentityCredentialResponse(SuccessResponse):
    """API response model containing a server's validated identity PEM text."""

    pem: str
