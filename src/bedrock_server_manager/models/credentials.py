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
