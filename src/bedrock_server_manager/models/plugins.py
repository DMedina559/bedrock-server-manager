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


class PluginSourceInfo(APIResponse):
    """Non-secret metadata and sync status for a configured plugin source."""

    id: str
    name: str
    source_type: Literal["local", "github", "http_catalog"]
    mode: Literal["catalog", "repo"]
    location: str
    ref: str | None = None
    enabled: bool = True
    allow_insecure: bool = False
    has_credentials: bool = False
    plugin_count: int = 0
    last_synced_at: str | None = None
    last_error: str | None = None


class PluginSourceCreatePayload(APIRequest):
    """Request payload for creating a new plugin marketplace source."""

    name: NonEmptyStr = Field(..., description="Unique display name for the source.")
    source_type: Literal["local", "github", "http_catalog"] = Field(
        ...,
        description="Provider type ('local' directory, 'github' repository, or 'http_catalog' HTTPS URL).",
    )
    mode: Literal["catalog", "repo"] = Field(
        default="catalog",
        description="'catalog' for multi-plugin indexes/directories or 'repo' for single-plugin repos.",
    )
    location: NonEmptyStr = Field(
        ...,
        description="Local directory path or GitHub repository ('owner/repo' or HTTPS URL).",
    )
    ref: str | None = Field(
        default=None,
        description="Optional GitHub branch or tag pin (omit to prefer GitHub Releases).",
    )
    enabled: bool = Field(default=True, description="Whether this source is active.")
    allow_insecure: bool = Field(
        default=False,
        description="Allow HTTP and private/LAN network URLs for self-hosted http_catalog sources.",
    )
    token: str | None = Field(
        default=None,
        description="Optional authentication token (e.g. GitHub PAT for private repositories).",
    )
    sync_immediately: bool = Field(
        default=True,
        description="Whether to immediately fetch the source catalog after creation.",
    )


class PluginSourceUpdatePayload(APIRequest):
    """Request payload for updating an existing plugin marketplace source."""

    name: NonEmptyStr | None = None
    mode: Literal["catalog", "repo"] | None = None
    location: NonEmptyStr | None = None
    ref: str | None = None
    clear_ref: bool = False
    enabled: bool | None = None
    allow_insecure: bool | None = None
    token: str | None = None
    clear_token: bool = False


class PluginSourcesListResponse(SuccessResponse):
    """Response model listing all configured plugin sources."""

    sources: list[PluginSourceInfo] = Field(default_factory=list)


class PluginSourceResponse(SuccessResponse):
    """Response model returning a single plugin source."""

    source: PluginSourceInfo


class MarketplacePluginInfo(APIResponse):
    """Marketplace item from a configured source enriched with local install state."""

    kind: Literal["plugin", "theme"] = "plugin"
    source_id: str
    source_name: str
    source_type: Literal["local", "github", "http_catalog"]
    plugin_id: str
    name: str
    version: str
    description: str = ""
    author: str = ""
    artifact_type: Literal["py", "zip", "directory", "css"] = "py"
    ref: str | None = None
    sha256: str | None = None
    min_bsm_version: str | None = None
    compatible: bool = True
    permissions: list[str] = Field(default_factory=list)
    homepage: str | None = None
    repository: str | None = None
    license: str | None = None
    license_url: str | None = None
    categories: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    release_notes: str | None = None
    installed: bool = False
    installed_version: str | None = None
    installed_enabled: bool = False
    installed_from_this_source: bool = False
    update_available: bool = False
    has_settings: bool = False
    has_credentials: bool = False


class PluginMarketplaceResponse(SuccessResponse):
    """Aggregated marketplace catalog across enabled plugin sources."""

    bsm_version: str
    sources: list[PluginSourceInfo] = Field(default_factory=list)
    plugins: list[MarketplacePluginInfo] = Field(default_factory=list)


class PluginSourceInstallPayload(APIRequest):
    """Request payload for installing a plugin or theme from a configured source."""

    source_id: NonEmptyStr
    plugin_id: NonEmptyStr
    kind: Literal["plugin", "theme"] | None = Field(
        default=None,
        description="Optional item kind ('plugin' or 'theme') to disambiguate matching IDs.",
    )
    overwrite: bool = Field(
        default=False,
        description="Overwrite an existing user plugin with the same name.",
    )
    force: bool = Field(
        default=False,
        description="Bypass min_bsm_version compatibility warning.",
    )
    enable: bool = Field(
        default=False,
        description="Immediately enable and load the plugin after installation.",
    )


class PluginUpgradePayload(APIRequest):
    """Request payload for upgrading a tracked plugin or theme from its source."""

    kind: Literal["plugin", "theme"] | None = Field(
        default=None,
        description="Optional item kind ('plugin' or 'theme') to upgrade.",
    )
    force: bool = Field(
        default=False,
        description="Bypass min_bsm_version compatibility warning.",
    )


class PluginSourceInstallResponse(SuccessResponse):
    """Response model for installing or upgrading a plugin or theme from a source."""

    kind: Literal["plugin", "theme"] = "plugin"
    plugin_name: str
    plugin_type: Literal["standalone", "package", "theme"]
    source: Literal["user", "override"]
    overrides_builtin: bool = False
    version: str
    author: str = ""
    description: str = ""
    permissions: list[str] = Field(default_factory=list)
    enabled: bool = False
    source_id: str
    source_name: str
    source_plugin_id: str
    sha256: str
