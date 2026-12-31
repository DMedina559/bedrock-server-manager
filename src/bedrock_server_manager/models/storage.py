"""Serializable storage usage and file size API contracts."""

from datetime import datetime

from pydantic import Field

from .common import APIRequest, APIResponse, ServerName, SuccessResponse


class ContentFileInfo(APIResponse):
    """Metadata for a content library archive file."""

    filename: str
    size_bytes: int = Field(ge=0)
    modified_at: datetime | None = None


class WorldStorageInfo(APIResponse):
    """Disk usage breakdown for a single world folder inside a server."""

    name: str
    is_active: bool = False
    size_bytes: int = Field(ge=0)
    db_size_bytes: int = Field(ge=0)
    behavior_packs_bytes: int = Field(ge=0)
    resource_packs_bytes: int = Field(ge=0)


class ServerStorageSummary(APIResponse):
    """Summary of disk usage for one managed server."""

    server_name: str
    total_bytes: int = Field(ge=0)
    active_world_name: str | None = None
    active_world_bytes: int = Field(ge=0)
    worlds_total_bytes: int = Field(ge=0)
    addons_bytes: int = Field(ge=0)
    backups_bytes: int = Field(ge=0)
    backups_count: int = Field(default=0, ge=0)


class ServerStorageBreakdown(ServerStorageSummary):
    """Detailed disk usage breakdown for one managed server."""

    worlds: list[WorldStorageInfo] = Field(default_factory=list)
    logs_bytes: int = Field(default=0, ge=0)
    other_bytes: int = Field(default=0, ge=0)
    computed_at: datetime
    cached: bool = False


class DiskUsageInfo(APIResponse):
    """Host filesystem free and total capacity for a storage volume."""

    label: str
    total_bytes: int = Field(ge=0)
    used_bytes: int = Field(ge=0)
    free_bytes: int = Field(ge=0)
    used_percent: float = Field(ge=0, le=100)


class GetServerStorageRequest(APIRequest):
    """Request storage breakdown for a single server."""

    server_name: ServerName
    refresh: bool = False


class GetServerStorageResponse(SuccessResponse):
    """Response containing a server's detailed storage breakdown."""

    storage: ServerStorageBreakdown


class GetApplicationStorageRequest(APIRequest):
    """Request application-wide storage breakdown and host disk space."""

    refresh: bool = False


class GetApplicationStorageResponse(SuccessResponse):
    """Response containing BSM storage usage totals, per-server summaries, and host disk space."""

    servers_total_bytes: int = Field(ge=0)
    backups_total_bytes: int = Field(ge=0)
    content_worlds_bytes: int = Field(ge=0)
    content_addons_bytes: int = Field(ge=0)
    downloads_bytes: int = Field(ge=0)
    downloads_custom_bytes: int = Field(ge=0)
    downloads_files_count: int = Field(default=0, ge=0)
    plugins_bytes: int = Field(default=0, ge=0)
    plugin_data_bytes: int = Field(default=0, ge=0)
    bsm_total_bytes: int = Field(ge=0)
    disks: list[DiskUsageInfo] = Field(default_factory=list)
    servers: list[ServerStorageSummary] = Field(default_factory=list)
    computed_at: datetime
    cached: bool = False


__all__ = [
    "ContentFileInfo",
    "DiskUsageInfo",
    "GetApplicationStorageRequest",
    "GetApplicationStorageResponse",
    "GetServerStorageRequest",
    "GetServerStorageResponse",
    "ServerStorageBreakdown",
    "ServerStorageSummary",
    "WorldStorageInfo",
]
