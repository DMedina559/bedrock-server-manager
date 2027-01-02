"""Serializable storage usage, file size, and maintenance API contracts."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from .common import APIRequest, APIResponse, NonEmptyStr, ServerName, SuccessResponse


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


class PluginStorageInfo(APIResponse):
    """Per-plugin code and data storage breakdown (including orphaned data directories)."""

    plugin_name: str
    installed: bool = True
    is_orphaned: bool = False
    source: Literal["builtin", "user", "orphaned"] = "user"
    code_bytes: int = Field(default=0, ge=0)
    data_bytes: int = Field(default=0, ge=0)
    total_bytes: int = Field(default=0, ge=0)


class DatabaseTableStats(APIResponse):
    """Row count for a single database table."""

    table_name: str
    row_count: int = Field(ge=0)


class DatabaseStorageInfo(APIResponse):
    """Database storage footprint and table row counts."""

    dialect: str = "sqlite"
    is_sqlite: bool = True
    db_bytes: int = Field(default=0, ge=0)
    wal_bytes: int = Field(default=0, ge=0)
    shm_bytes: int = Field(default=0, ge=0)
    total_bytes: int = Field(default=0, ge=0)
    tables: list[DatabaseTableStats] = Field(default_factory=list)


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
    """Response containing BSM storage totals, per-server/plugin/DB breakdowns, and host disk space."""

    servers_total_bytes: int = Field(ge=0)
    backups_total_bytes: int = Field(ge=0)
    content_worlds_bytes: int = Field(ge=0)
    content_addons_bytes: int = Field(ge=0)
    downloads_bytes: int = Field(ge=0)
    downloads_cache_bytes: int = Field(default=0, ge=0)
    downloads_custom_bytes: int = Field(ge=0)
    downloads_files_count: int = Field(default=0, ge=0)
    plugins_bytes: int = Field(default=0, ge=0)
    plugin_data_bytes: int = Field(default=0, ge=0)
    app_logs_bytes: int = Field(default=0, ge=0)
    themes_bytes: int = Field(default=0, ge=0)
    database: DatabaseStorageInfo = Field(default_factory=DatabaseStorageInfo)
    bsm_total_bytes: int = Field(ge=0)
    disks: list[DiskUsageInfo] = Field(default_factory=list)
    servers: list[ServerStorageSummary] = Field(default_factory=list)
    plugins: list[PluginStorageInfo] = Field(default_factory=list)
    computed_at: datetime
    cached: bool = False


class DatabaseMaintenancePayload(APIRequest):
    """Options for previewing or executing database history purging and SQLite compaction."""

    dry_run: bool = True
    older_than_days: int = Field(default=30, ge=0, le=3650)
    purge_audit_logs: bool = False
    purge_diagnostic_history: bool = False
    purge_scheduler_history: bool = False
    purge_expired_sessions: bool = False
    purge_auth_events: bool = False
    purge_player_sessions: bool = False
    purge_player_name_history: bool = False
    purge_player_moderation_events: bool = False
    purge_player_moderation_voided_only: bool = False
    vacuum: bool = False


class DatabaseMaintenanceRequest(DatabaseMaintenancePayload):
    """Internal API request for database storage maintenance."""


class DatabaseMaintenanceResponse(SuccessResponse):
    """Result of a database maintenance dry-run preview or execution."""

    dry_run: bool
    rows_affected: dict[str, int] = Field(default_factory=dict)
    total_rows_affected: int = Field(default=0, ge=0)
    size_before_bytes: int = Field(default=0, ge=0)
    size_after_bytes: int = Field(default=0, ge=0)
    reclaimed_bytes: int = Field(default=0, ge=0)
    vacuumed: bool = False


class PruneLogsPayload(APIRequest):
    """Options for previewing or pruning old rotated application and server logs."""

    dry_run: bool = True
    older_than_days: int = Field(default=30, ge=0, le=3650)
    include_app_logs: bool = True
    include_server_logs: bool = True


class PruneLogsRequest(PruneLogsPayload):
    """Internal API request for log file pruning."""


class PruneLogsResponse(SuccessResponse):
    """Result of a log pruning dry-run preview or execution."""

    dry_run: bool
    files_matched: int = Field(default=0, ge=0)
    files_deleted: int = Field(default=0, ge=0)
    reclaimed_bytes: int = Field(default=0, ge=0)
    sample_files: list[str] = Field(default_factory=list)


class PurgePluginDataRequest(APIRequest):
    """Request to preview or purge a plugin's data directory."""

    name: NonEmptyStr
    dry_run: bool = True


class PurgePluginDataResponse(SuccessResponse):
    """Result of previewing or purging a plugin's data directory."""

    dry_run: bool
    name: str
    is_orphaned: bool
    files_count: int = Field(default=0, ge=0)
    reclaimed_bytes: int = Field(default=0, ge=0)


__all__ = [
    "ContentFileInfo",
    "DatabaseMaintenancePayload",
    "DatabaseMaintenanceRequest",
    "DatabaseMaintenanceResponse",
    "DatabaseStorageInfo",
    "DatabaseTableStats",
    "DiskUsageInfo",
    "GetApplicationStorageRequest",
    "GetApplicationStorageResponse",
    "GetServerStorageRequest",
    "GetServerStorageResponse",
    "PluginStorageInfo",
    "PruneLogsPayload",
    "PruneLogsRequest",
    "PruneLogsResponse",
    "PurgePluginDataRequest",
    "PurgePluginDataResponse",
    "ServerStorageBreakdown",
    "ServerStorageSummary",
    "WorldStorageInfo",
]
