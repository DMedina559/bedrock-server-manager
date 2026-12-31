"""Serializable plugins API and HTTP contracts."""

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
    installed_source_id: str | None = None
    installed_source_name: str | None = None
    installed_ref: str | None = None
    installed_sha256: str | None = None
    plugin_api_version: str | None = None
    api_compatibility: Literal[
        "compatible", "legacy_deprecated", "incompatible", "unknown"
    ] = "unknown"
    api_compatibility_message: str | None = None
    error_message: str | None = None
    code_size_bytes: int | None = Field(default=None, ge=0)
    data_size_bytes: int | None = Field(default=None, ge=0)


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
    plugin_api_version: str | None = None
    api_compatibility: Literal["compatible", "legacy_deprecated"] = "compatible"
    api_compatibility_message: str | None = None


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
