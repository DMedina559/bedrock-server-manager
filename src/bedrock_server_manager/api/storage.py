"""API functions for cached async server and application storage breakdowns."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from ..context import AppContext
from ..filesystem.storage import StorageTTLCache, dir_size_bytes, disk_usage_for_paths
from ..foundation.concurrency import run_in_thread
from ..models.storage import (
    DiskUsageInfo,
    GetApplicationStorageRequest,
    GetApplicationStorageResponse,
    GetServerStorageRequest,
    GetServerStorageResponse,
    ServerStorageBreakdown,
    ServerStorageSummary,
    WorldStorageInfo,
)
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope

_STORAGE_CACHE = StorageTTLCache(ttl_seconds=60.0)


def invalidate_storage_cache(server_name: str | None = None) -> None:
    """Clear cached storage calculations globally or for a single server."""
    if server_name is None:
        _STORAGE_CACHE.invalidate(None)
        return
    _STORAGE_CACHE.invalidate(f"server:{server_name}")
    _STORAGE_CACHE.invalidate("app")


def _compute_server_storage(
    *,
    server_name: str,
    server_dir: Path,
    backup_dir: Path,
    active_world_name: str | None,
) -> ServerStorageBreakdown:
    total_bytes = dir_size_bytes(server_dir)
    worlds_dir = server_dir / "worlds"
    worlds: list[WorldStorageInfo] = []
    worlds_total_bytes = 0
    active_world_bytes = 0
    world_addons_bytes = 0

    if worlds_dir.is_dir() and not worlds_dir.is_symlink():
        try:
            with os.scandir(worlds_dir) as entries:
                world_entries = sorted(
                    (
                        entry
                        for entry in entries
                        if not entry.is_symlink()
                        and entry.is_dir(follow_symlinks=False)
                    ),
                    key=lambda item: item.name.lower(),
                )
        except OSError:
            world_entries = []

        for entry in world_entries:
            w_path = Path(entry.path)
            w_size = dir_size_bytes(w_path)
            db_size = dir_size_bytes(w_path / "db")
            bp_size = dir_size_bytes(w_path / "behavior_packs")
            rp_size = dir_size_bytes(w_path / "resource_packs")
            is_active = bool(active_world_name and entry.name == active_world_name)
            worlds.append(
                WorldStorageInfo(
                    name=entry.name,
                    is_active=is_active,
                    size_bytes=w_size,
                    db_size_bytes=db_size,
                    behavior_packs_bytes=bp_size,
                    resource_packs_bytes=rp_size,
                )
            )
            worlds_total_bytes += w_size
            world_addons_bytes += bp_size + rp_size
            if is_active:
                active_world_bytes = w_size

    system_addons_bytes = dir_size_bytes(
        server_dir / "system_behavior_packs"
    ) + dir_size_bytes(server_dir / "system_resource_packs")
    addons_bytes = world_addons_bytes + system_addons_bytes
    logs_bytes = dir_size_bytes(server_dir / "logs")
    backups_bytes = dir_size_bytes(backup_dir)
    backups_count = 0
    if backup_dir.is_dir() and not backup_dir.is_symlink():
        try:
            with os.scandir(backup_dir) as entries:
                backups_count = sum(
                    1
                    for entry in entries
                    if not entry.is_symlink()
                    and entry.is_file(follow_symlinks=False)
                    and entry.name.lower().endswith((".zip", ".tar.gz", ".bsmbackup"))
                )
        except OSError:
            backups_count = 0

    other_bytes = max(
        0, total_bytes - worlds_total_bytes - system_addons_bytes - logs_bytes
    )

    return ServerStorageBreakdown(
        server_name=server_name,
        total_bytes=total_bytes,
        active_world_name=active_world_name,
        active_world_bytes=active_world_bytes,
        worlds_total_bytes=worlds_total_bytes,
        addons_bytes=addons_bytes,
        backups_bytes=backups_bytes,
        backups_count=backups_count,
        worlds=worlds,
        logs_bytes=logs_bytes,
        other_bytes=other_bytes,
        computed_at=datetime.now(timezone.utc),
        cached=False,
    )


def _count_files(path: Path) -> int:
    if not path.is_dir() or path.is_symlink():
        return 0
    count = 0
    stack: list[str] = [str(path)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return count


@api_method("get_server_storage", required_scope=PluginScope.SERVERS_READ)
async def get_server_storage(
    request: GetServerStorageRequest, *, app_context: AppContext
) -> GetServerStorageResponse:
    """Return a cached async disk-usage breakdown for one managed server."""
    server = app_context.get_server(request.server_name)
    server_dir = Path(server.paths.server_dir)
    backups_root = Path(str(app_context.settings.get("paths.backups") or ""))
    backup_dir = backups_root / request.server_name
    try:
        active_world_name: str | None = await server.get_world_name()
    except Exception:
        active_world_name = None

    cache_key = f"server:{request.server_name}:{server_dir}"

    def _compute() -> ServerStorageBreakdown:
        return _compute_server_storage(
            server_name=request.server_name,
            server_dir=server_dir,
            backup_dir=backup_dir,
            active_world_name=active_world_name,
        )

    breakdown, was_cached = await run_in_thread(
        _STORAGE_CACHE.get_or_compute,
        cache_key,
        _compute,
        refresh=request.refresh,
    )
    if was_cached:
        breakdown = breakdown.model_copy(update={"cached": True})
    return GetServerStorageResponse(storage=breakdown)


@api_method("get_application_storage", required_scope=PluginScope.SERVERS_READ)
async def get_application_storage(
    request: GetApplicationStorageRequest, *, app_context: AppContext
) -> GetApplicationStorageResponse:
    """Return cached async storage totals across servers, backups, content, downloads, and host disks."""
    servers_dir = Path(str(app_context.settings.get("paths.servers") or ""))
    backups_dir = Path(str(app_context.settings.get("paths.backups") or ""))
    content_dir = Path(str(app_context.settings.get("paths.content") or ""))
    downloads_dir = Path(str(app_context.settings.get("paths.downloads") or ""))
    plugins_dir = Path(str(app_context.settings.get("paths.plugins") or ""))
    plugin_data_dir = (
        Path(str(app_context.config_dir)) / "plugins"
        if app_context.config_dir
        else Path("")
    )

    server_entries: list[tuple[str, Path, Path, str | None]] = []
    if servers_dir.is_dir():
        from ..utils.server import valid_server_names

        names = valid_server_names(app_context.state)
        if not names:
            try:
                names = sorted(
                    entry.name
                    for entry in os.scandir(servers_dir)
                    if entry.is_dir(follow_symlinks=False)
                )
            except OSError:
                names = []
        for name in names:
            try:
                srv = app_context.prepare_server(name)
                if not await srv.is_installed():
                    continue
                try:
                    world_name: str | None = await srv.get_world_name()
                except Exception:
                    world_name = None
                server_entries.append(
                    (
                        name,
                        Path(srv.paths.server_dir),
                        backups_dir / name,
                        world_name,
                    )
                )
            except Exception:
                continue

    cache_key = (
        f"app:{servers_dir}:{backups_dir}:{content_dir}:{downloads_dir}:"
        f"{plugins_dir}:{plugin_data_dir}"
    )

    def _compute() -> GetApplicationStorageResponse:
        server_summaries: list[ServerStorageSummary] = []
        servers_total = 0
        for name, s_dir, b_dir, w_name in server_entries:
            detail = _compute_server_storage(
                server_name=name,
                server_dir=s_dir,
                backup_dir=b_dir,
                active_world_name=w_name,
            )
            servers_total += detail.total_bytes
            server_summaries.append(
                ServerStorageSummary(
                    server_name=detail.server_name,
                    total_bytes=detail.total_bytes,
                    active_world_name=detail.active_world_name,
                    active_world_bytes=detail.active_world_bytes,
                    worlds_total_bytes=detail.worlds_total_bytes,
                    addons_bytes=detail.addons_bytes,
                    backups_bytes=detail.backups_bytes,
                    backups_count=detail.backups_count,
                )
            )

        backups_total = dir_size_bytes(backups_dir)
        content_worlds = dir_size_bytes(content_dir / "worlds")
        content_addons = dir_size_bytes(content_dir / "addons")
        downloads_total = dir_size_bytes(downloads_dir)
        downloads_custom = dir_size_bytes(downloads_dir / "custom")
        downloads_files_count = _count_files(downloads_dir)
        plugins_total = dir_size_bytes(plugins_dir) if str(plugins_dir) else 0
        plugin_data_total = (
            dir_size_bytes(plugin_data_dir) if str(plugin_data_dir) else 0
        )
        bsm_total = (
            servers_total
            + backups_total
            + content_worlds
            + content_addons
            + downloads_total
            + plugins_total
            + plugin_data_total
        )

        labeled: list[tuple[str, Path]] = []
        if str(servers_dir):
            labeled.append(("servers", servers_dir))
        if str(backups_dir):
            labeled.append(("backups", backups_dir))
        if str(content_dir):
            labeled.append(("content", content_dir))
        if str(downloads_dir):
            labeled.append(("downloads", downloads_dir))
        if str(plugins_dir):
            labeled.append(("plugins", plugins_dir))

        disks = [
            DiskUsageInfo.model_validate(item) for item in disk_usage_for_paths(labeled)
        ]

        return GetApplicationStorageResponse(
            servers_total_bytes=servers_total,
            backups_total_bytes=backups_total,
            content_worlds_bytes=content_worlds,
            content_addons_bytes=content_addons,
            downloads_bytes=downloads_total,
            downloads_custom_bytes=downloads_custom,
            downloads_files_count=downloads_files_count,
            plugins_bytes=plugins_total,
            plugin_data_bytes=plugin_data_total,
            bsm_total_bytes=bsm_total,
            disks=disks,
            servers=server_summaries,
            computed_at=datetime.now(timezone.utc),
            cached=False,
        )

    result: GetApplicationStorageResponse
    result, was_cached = await run_in_thread(
        _STORAGE_CACHE.get_or_compute,
        cache_key,
        _compute,
        refresh=request.refresh,
    )
    if was_cached:
        result = result.model_copy(update={"cached": True})
    return result


__all__ = [
    "get_application_storage",
    "get_server_storage",
    "invalidate_storage_cache",
]
