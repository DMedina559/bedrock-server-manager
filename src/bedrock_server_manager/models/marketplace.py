"""BSM Marketplace request and response models."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .common import APIRequest, APIResponse, NonEmptyStr, SuccessResponse


class MarketplaceSourceInfo(APIResponse):
    """Non-secret metadata and sync status for a configured BSM Marketplace source."""

    id: str
    name: str
    source_type: Literal["local", "github", "http_catalog"]
    mode: Literal["catalog", "repo"]
    location: str
    ref: str | None = None
    enabled: bool = True
    is_default: bool = False
    allow_insecure: bool = False
    has_credentials: bool = False
    plugin_count: int = 0
    last_synced_at: str | None = None
    last_error: str | None = None


class MarketplaceSourceCreatePayload(APIRequest):
    """Request payload for creating a new BSM Marketplace source."""

    name: NonEmptyStr = Field(
        ...,
        max_length=120,
        description="Unique display name for the source.",
    )
    source_type: Literal["local", "github", "http_catalog"] = Field(
        ...,
        description="Provider type ('local' directory, 'github' repository, or 'http_catalog' URL).",
    )
    mode: Literal["catalog", "repo"] = Field(
        default="catalog",
        description="'catalog' for multi-item indexes/directories or 'repo' for single-item repos.",
    )
    location: NonEmptyStr = Field(
        ...,
        max_length=1024,
        description="Local directory path, GitHub repository ('owner/repo' or URL), or catalog URL.",
    )
    ref: str | None = Field(
        default=None,
        max_length=255,
        description="Optional GitHub branch or tag pin (omit to prefer GitHub Releases).",
    )
    enabled: bool = Field(default=True, description="Whether this source is active.")
    allow_insecure: bool = Field(
        default=False,
        description="Allow HTTP and private/LAN network URLs for self-hosted http_catalog sources.",
    )
    token: str | None = Field(
        default=None,
        max_length=4096,
        description="Optional authentication token (e.g. GitHub PAT or Bearer token).",
    )
    sync_immediately: bool = Field(
        default=True,
        description="Whether to immediately fetch the source catalog after creation.",
    )


class MarketplaceSourceUpdatePayload(APIRequest):
    """Request payload for updating an existing BSM Marketplace source."""

    name: NonEmptyStr | None = Field(default=None, max_length=120)
    mode: Literal["catalog", "repo"] | None = None
    location: NonEmptyStr | None = Field(default=None, max_length=1024)
    ref: str | None = Field(default=None, max_length=255)
    clear_ref: bool = False
    enabled: bool | None = None
    allow_insecure: bool | None = None
    token: str | None = Field(default=None, max_length=4096)
    clear_token: bool = False

    @model_validator(mode="after")
    def _check_exclusive_clear_flags(self) -> "MarketplaceSourceUpdatePayload":
        if self.clear_token and self.token is not None and self.token.strip():
            raise ValueError("Cannot provide both 'token' and 'clear_token=true'.")
        if self.clear_ref and self.ref is not None and self.ref.strip():
            raise ValueError("Cannot provide both 'ref' and 'clear_ref=true'.")
        return self


class MarketplaceSourcesListResponse(SuccessResponse):
    """Response model listing all configured BSM Marketplace sources."""

    sources: list[MarketplaceSourceInfo] = Field(default_factory=list)


class MarketplaceSourceResponse(SuccessResponse):
    """Response model returning a single BSM Marketplace source."""

    source: MarketplaceSourceInfo


class MarketplaceItemInfo(APIResponse):
    """BSM Marketplace item from a configured source enriched with local install state."""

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
    plugin_api_version: str | None = None
    api_compatibility: Literal[
        "compatible", "legacy_deprecated", "incompatible", "unknown"
    ] = "unknown"
    api_compatibility_message: str | None = None
    compatible: bool = True
    permissions: list[str] = Field(default_factory=list)
    homepage: str | None = None
    repository: str | None = None
    license: str | None = None
    license_url: str | None = None
    categories: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    release_notes: str | None = None
    preview_colors: dict[str, list[str]] = Field(default_factory=dict)
    installed: bool = False
    installed_version: str | None = None
    installed_enabled: bool = False
    installed_from_this_source: bool = False
    update_available: bool = False
    has_settings: bool = False
    has_credentials: bool = False


class MarketplaceCatalogResponse(SuccessResponse):
    """Aggregated BSM Marketplace catalog across enabled sources."""

    bsm_version: str
    sources: list[MarketplaceSourceInfo] = Field(default_factory=list)
    plugins: list[MarketplaceItemInfo] = Field(default_factory=list)


class MarketplaceInstallPayload(APIRequest):
    """Request payload for installing an item from a BSM Marketplace source."""

    source_id: NonEmptyStr
    plugin_id: NonEmptyStr
    kind: Literal["plugin", "theme"] | None = Field(
        default=None,
        description="Optional item kind ('plugin' or 'theme') to disambiguate matching IDs.",
    )
    overwrite: bool = Field(
        default=False,
        description="Overwrite an existing user item with the same name.",
    )
    force: bool = Field(
        default=False,
        description="Bypass min_bsm_version compatibility warning.",
    )
    enable: bool = Field(
        default=False,
        description="Immediately enable and load the plugin after installation.",
    )


class MarketplaceUpgradePayload(APIRequest):
    """Request payload for upgrading a tracked BSM Marketplace item from its source."""

    kind: Literal["plugin", "theme"] | None = Field(
        default=None,
        description="Optional item kind ('plugin' or 'theme') to upgrade.",
    )
    force: bool = Field(
        default=False,
        description="Bypass min_bsm_version compatibility warning.",
    )


class MarketplaceInstallResponse(SuccessResponse):
    """Response model for installing or upgrading a BSM Marketplace item."""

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
    plugin_api_version: str | None = None
    api_compatibility: Literal["compatible", "legacy_deprecated"] = "compatible"
    api_compatibility_message: str | None = None
    source_id: str
    source_name: str
    source_plugin_id: str
    sha256: str
