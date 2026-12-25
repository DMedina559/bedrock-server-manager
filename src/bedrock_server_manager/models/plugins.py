"""Serializable plugins API and HTTP contracts."""

from datetime import datetime
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from ..events.models import ListenerFailure
from .common import (
    ActionResponse,
    APIRequest,
    APIResponse,
    NonEmptyStr,
    ServerName,
    SuccessResponse,
)


class PluginInfo(APIResponse):
    has_settings: bool = False
    has_global_settings: bool = False
    has_server_settings: bool = False
    has_credentials: bool = False
    enabled: bool
    description: str = ""
    version: str = "N/A"
    author: str = ""
    status: str = "UNKNOWN"
    permissions: list[str] = Field(default_factory=list)
    source: Literal["builtin", "user"] = "user"
    overrides_builtin: bool = False
    plugin_type: Literal["standalone", "package"] = "standalone"


class PluginUploadResponse(SuccessResponse):
    """Response model for uploading a standalone or package plugin."""

    plugin_name: str
    plugin_type: Literal["standalone", "package"]
    source: Literal["user", "override"]
    overrides_builtin: bool = False
    version: str
    author: str = ""
    description: str = ""
    permissions: list[str] = Field(default_factory=list)
    enabled: bool = False


class DeletePluginResponse(ActionResponse):
    """Response model for deleting a user-installed plugin or override."""

    plugin_name: str
    reverted_to_builtin: bool = False
    credentials_purged: bool = False


class PluginStatusSetPayload(APIRequest):
    """Request model for setting a plugin's enabled status."""

    enabled: bool = Field(
        ..., description="Set to true to enable the plugin, false to disable."
    )


class TriggerEventPayload(APIRequest):
    """Request model for triggering a custom plugin event."""

    event_name: NonEmptyStr = Field(
        ...,
        description="The namespaced name of the event to trigger (e.g., 'myplugin:myevent').",
    )
    payload: dict[str, JsonValue] | None = Field(
        default=None, description="Optional dictionary payload for the event."
    )


class GetPluginStatusesRequest(APIRequest):
    pass


class GetPluginStatusesResponse(SuccessResponse):
    plugins: dict[str, PluginInfo]


class SetPluginStatusRequest(PluginStatusSetPayload):
    target_plugin_name: NonEmptyStr


class SetPluginStatusResponse(ActionResponse):
    pass


class ReloadSinglePluginRequest(APIRequest):
    target_plugin_name: NonEmptyStr


class ReloadSinglePluginResponse(ActionResponse):
    pass


class ReloadPluginsRequest(APIRequest):
    pass


class ReloadPluginsResponse(ActionResponse):
    pass


class TriggerExternalAppEventRequest(TriggerEventPayload):
    pass


class EventDispatchSummary(APIResponse):
    event_id: str
    listeners_called: int
    failures: list[ListenerFailure]


class TriggerExternalAppEventResponse(ActionResponse):
    details: EventDispatchSummary


class PluginSettingsScope(APIRequest):
    scope: Literal["plugin", "global", "server"] = Field(default="plugin", exclude=True)
    server_name: ServerName | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        if (self.scope == "server") != (self.server_name is not None):
            raise ValueError(
                "Server scope requires server_name; other scopes must omit it"
            )
        return self


class GetPluginSettingRequest(PluginSettingsScope):
    key: NonEmptyStr | None = None


class GetPluginSettingResponse(SuccessResponse):
    value: JsonValue


class SetPluginSettingRequest(PluginSettingsScope):
    key: NonEmptyStr | None = None
    value: JsonValue


class SetPluginSettingResponse(ActionResponse):
    pass


class GetPluginSettingsRequest(PluginSettingsScope):
    target_plugin_name: NonEmptyStr


class GetPluginSettingsResponse(SuccessResponse):
    settings: dict[str, JsonValue]
    settings_schema: dict[str, JsonValue] | None = None


class UpdatePluginSettingsRequest(PluginSettingsScope):
    target_plugin_name: NonEmptyStr
    settings: dict[str, JsonValue]


class PluginSettingsPayload(PluginSettingsScope):
    settings: dict[str, JsonValue]


class PluginCredentialFieldStatus(APIResponse):
    """Configured-vs-unset status metadata for one declared plugin credential field."""

    configured: bool
    required: bool


class GetPluginCredentialsRequest(APIRequest):
    target_plugin_name: NonEmptyStr


class GetPluginCredentialsResponse(SuccessResponse):
    """Write-only metadata and sanitized schema for a plugin's managed credentials."""

    configured: bool
    fields: dict[str, PluginCredentialFieldStatus]
    credentials_schema: dict[str, JsonValue]
    updated_at: datetime | None = None


class PluginCredentialsUpdatePayload(APIRequest):
    """Write-only payload to set or replace a plugin's managed credentials."""

    credentials: dict[str, JsonValue] = Field(
        ...,
        description="Credential field values to write; secret values are never returned.",
    )
    replace: bool = Field(
        default=False,
        description="When true, replace all stored credentials instead of merging with existing fields.",
    )


class UpdatePluginCredentialsRequest(PluginCredentialsUpdatePayload):
    target_plugin_name: NonEmptyStr


class UpdatePluginCredentialsResponse(ActionResponse):
    """Status metadata returned after writing plugin credentials (never contains secrets)."""

    configured: bool
    fields: dict[str, PluginCredentialFieldStatus]
    updated_at: datetime | None = None


class DeletePluginCredentialsRequest(APIRequest):
    target_plugin_name: NonEmptyStr
    field: NonEmptyStr | None = None


class DeletePluginCredentialsResponse(ActionResponse):
    """Status metadata returned after deleting all or one plugin credential field."""

    configured: bool
    fields: dict[str, PluginCredentialFieldStatus]
    deleted: bool = False
    updated_at: datetime | None = None
