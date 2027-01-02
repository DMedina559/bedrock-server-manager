"""API functions for cached async storage breakdowns and maintenance operations."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import time
import weakref
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, TypeVar

from sqlalchemy import delete, func, or_, select, text

from ..context import AppContext
from ..db.models import (
    AuditLog,
    AuthSecurityEvent,
    DiagnosticHistoryRow,
    ExecutionGroup,
    LoginSession,
    Player,
    PlayerGroup,
    PlayerModerationEvent,
    PlayerNameHistory,
    PlayerServerStats,
    PlayerSession,
    Server,
    TargetExecution,
)
from ..db.repositories.moderation import ModerationRepository
from ..db.repositories.player import PlayerRepository
from ..db.repositories.scheduler import SchedulerRepository
from ..error import UserInputError
from ..filesystem.storage import StorageTTLCache, dir_size_bytes, disk_usage_for_paths
from ..foundation.concurrency import run_in_thread
from ..logging import get_active_application_log_paths
from ..logs.inventory import is_valid_log_filename
from ..models.storage import (
    DatabaseMaintenanceRequest,
    DatabaseMaintenanceResponse,
    DatabaseStorageInfo,
    DatabaseTableStats,
    DiskUsageInfo,
    GetApplicationStorageRequest,
    GetApplicationStorageResponse,
    GetServerStorageRequest,
    GetServerStorageResponse,
    PluginStorageInfo,
    PruneLogsRequest,
    PruneLogsResponse,
    PurgePluginDataRequest,
    PurgePluginDataResponse,
    ServerStorageBreakdown,
    ServerStorageSummary,
    WorldStorageInfo,
)
from ..plugins.bridge.api_bridge import api_method
from ..plugins.host.files import (
    RESERVED_PLUGIN_DIRS,
    reject_symlinks_along,
    validate_plugin_identifier,
)
from ..plugins.sdk.scopes import PluginScope

T = TypeVar("T")

_STORAGE_CACHE = StorageTTLCache(ttl_seconds=60.0, max_entries=128)
_INFLIGHT_COMPUTES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, tuple[int, int, asyncio.Future[Any]]]
] = weakref.WeakKeyDictionary()
_COMPRESSED_LOG_RE = re.compile(r"\.log(?:\.\d+)?\.gz$", re.IGNORECASE)


def _server_cache_key(
    server_name: str,
    server_dir: Path,
    backup_dir: Path,
    server_log_dir: Path,
) -> str:
    return f"server:{server_name}:{server_dir}:{backup_dir}:{server_log_dir}"


def _app_cache_key(
    *,
    servers_dir: Path,
    backups_dir: Path,
    content_dir: Path,
    downloads_dir: Path,
    plugins_dir: Path,
    plugin_data_dir: Path,
    app_logs_dir: Path,
    themes_dir: Path,
    db_path: Path | None,
) -> str:
    return (
        f"app:{servers_dir}:{backups_dir}:{content_dir}:{downloads_dir}:"
        f"{plugins_dir}:{plugin_data_dir}:{app_logs_dir}:{themes_dir}:{db_path or ''}"
    )


def _invalidate_storage_cache(server_name: str | None = None) -> None:
    """Clear cached storage calculations globally or for a single server."""
    if server_name is None:
        _STORAGE_CACHE.invalidate(None)
        return
    _STORAGE_CACHE.invalidate_prefix(f"server:{server_name}:")
    _STORAGE_CACHE.invalidate_prefix("app:")


def _resolve_app_logs_dir(app_context: AppContext) -> Path:
    configured = app_context.settings.get("paths.logs")
    if configured:
        return Path(str(configured))
    log_dir = getattr(app_context, "log_dir", None)
    if log_dir:
        return Path(str(log_dir))
    config_dir = str(app_context.config_dir or "")
    return Path(config_dir) / "logs" if config_dir else Path("")


def _norm_realpath(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def _is_subpath(child: Path, parent: Path) -> bool:
    if not str(child) or not str(parent):
        return False
    try:
        parent_real = _norm_realpath(parent)
        child_real = _norm_realpath(child)
        return os.path.commonpath([parent_real, child_real]) == parent_real
    except (OSError, ValueError):
        return False


def _is_prunable_log_filename(filename: str) -> bool:
    """Return ``True`` only for recognized BSM/Bedrock log and rotated archive names."""
    if not filename or len(filename) > 255:
        return False
    if "/" in filename or "\\" in filename or "\x00" in filename:
        return False
    if filename in {".", ".."} or filename.startswith("."):
        return False
    return is_valid_log_filename(filename) or bool(_COMPRESSED_LOG_RE.search(filename))


async def _coalesced_cached_compute(
    cache_key: str,
    *,
    refresh: bool,
    compute: Callable[[], Awaitable[T]],
) -> tuple[T, bool]:
    """Check cache before async I/O and coalesce concurrent misses for ``cache_key``.

    Associates each in-flight computation with its invalidation generation and
    monotonic per-key sequence number so requests arriving after invalidation
    never join a stale computation and older computations never overwrite newer
    explicit refreshes.
    """
    if not refresh:
        hit, cached_value = _STORAGE_CACHE.get(cache_key)
        if hit:
            return cached_value, True

    loop = asyncio.get_running_loop()
    inflight = _INFLIGHT_COMPUTES.setdefault(loop, {})
    if not refresh:
        existing = inflight.get(cache_key)
        if existing is not None:
            existing_gen, _, existing_future = existing
            if existing_gen == _STORAGE_CACHE.generation:
                return await asyncio.shield(existing_future), False

    future: asyncio.Future[Any] = loop.create_future()
    future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
    generation, compute_seq = _STORAGE_CACHE.begin_compute(cache_key)
    inflight[cache_key] = (generation, compute_seq, future)

    try:
        result = await compute()
    except BaseException as exc:
        if not future.done():
            future.set_exception(exc)
        raise
    else:
        _STORAGE_CACHE.set(
            cache_key,
            result,
            expected_generation=generation,
            compute_seq=compute_seq,
        )
        if not future.done():
            future.set_result(result)
        return result, False
    finally:
        current = inflight.get(cache_key)
        if current is not None and current[2] is future:
            inflight.pop(cache_key, None)


def _file_size_or_zero(path: Path) -> int:
    try:
        if path.is_file() and not path.is_symlink():
            return max(0, int(path.stat(follow_symlinks=False).st_size))
    except OSError:
        pass
    return 0


def _sqlite_db_path(app_context: AppContext) -> Path | None:
    db = getattr(app_context, "db", None)
    engine = getattr(db, "engine", None)
    if engine is None or engine.dialect.name != "sqlite":
        return None
    db_file = getattr(engine.url, "database", None)
    if not db_file or db_file == ":memory:":
        return None
    return Path(db_file)


def _sqlite_file_sizes(db_path: Path | None) -> tuple[int, int, int]:
    if db_path is None:
        return (0, 0, 0)
    db_bytes = _file_size_or_zero(db_path)
    wal_bytes = _file_size_or_zero(Path(f"{db_path}-wal"))
    shm_bytes = _file_size_or_zero(Path(f"{db_path}-shm"))
    return (db_bytes, wal_bytes, shm_bytes)


async def _detect_dialect(app_context: AppContext) -> str:
    db = getattr(app_context, "db", None)
    engine = getattr(db, "engine", None)
    if engine is None:
        return "unknown"
    name = str(engine.dialect.name).lower()
    if name == "mysql":
        try:
            async with engine.connect() as conn:
                version = await conn.scalar(text("SELECT VERSION()"))
                if isinstance(version, str) and "mariadb" in version.lower():
                    return "mariadb"
        except Exception:
            pass
    return name


async def _query_external_db_size(app_context: AppContext, dialect: str) -> int:
    db = getattr(app_context, "db", None)
    engine = getattr(db, "engine", None)
    if engine is None:
        return 0
    try:
        async with engine.connect() as conn:
            if dialect in ("mysql", "mariadb"):
                val = await conn.scalar(
                    text(
                        "SELECT COALESCE(SUM(data_length + index_length), 0) "
                        "FROM information_schema.tables "
                        "WHERE table_schema = DATABASE()"
                    )
                )
                return max(0, int(val or 0))
            if dialect == "postgresql":
                val = await conn.scalar(
                    text("SELECT pg_database_size(current_database())")
                )
                return max(0, int(val or 0))
    except Exception:
        return 0
    return 0


async def _collect_database_storage(app_context: AppContext) -> DatabaseStorageInfo:
    db = getattr(app_context, "db", None)
    dialect = await _detect_dialect(app_context)
    is_sqlite = dialect == "sqlite"
    if is_sqlite:
        db_path = _sqlite_db_path(app_context)
        db_bytes, wal_bytes, shm_bytes = await run_in_thread(
            _sqlite_file_sizes, db_path
        )
    else:
        db_bytes = await _query_external_db_size(app_context, dialect)
        wal_bytes = 0
        shm_bytes = 0

    tables: list[DatabaseTableStats] = []
    if db is not None:
        try:
            async with db.session_manager() as session:
                for label, model in (
                    ("audit_logs", AuditLog),
                    ("diagnostic_history", DiagnosticHistoryRow),
                    ("execution_groups", ExecutionGroup),
                    ("target_executions", TargetExecution),
                    ("login_sessions", LoginSession),
                    ("auth_security_events", AuthSecurityEvent),
                    ("player_sessions", PlayerSession),
                    ("player_server_stats", PlayerServerStats),
                    ("player_name_history", PlayerNameHistory),
                    ("player_moderation_events", PlayerModerationEvent),
                    ("player_groups", PlayerGroup),
                    ("players", Player),
                    ("servers", Server),
                ):
                    count = (
                        await session.scalar(select(func.count()).select_from(model))
                    ) or 0
                    tables.append(
                        DatabaseTableStats(table_name=label, row_count=int(count))
                    )
        except Exception:
            tables = []

    return DatabaseStorageInfo(
        dialect=dialect,
        is_sqlite=is_sqlite,
        db_bytes=db_bytes,
        wal_bytes=wal_bytes,
        shm_bytes=shm_bytes,
        total_bytes=db_bytes + wal_bytes + shm_bytes,
        tables=tables,
    )


def _compute_server_storage(
    *,
    server_name: str,
    server_dir: Path,
    backup_dir: Path,
    active_world_name: str | None,
    server_log_dir: Path | None = None,
) -> ServerStorageBreakdown:
    install_bytes = dir_size_bytes(server_dir)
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
    logs_bytes = (
        dir_size_bytes(server_log_dir)
        if server_log_dir is not None and str(server_log_dir)
        else 0
    )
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

    logs_inside_server = bool(
        server_log_dir is not None
        and str(server_log_dir)
        and _is_subpath(server_log_dir, server_dir)
    )
    if logs_inside_server:
        total_bytes = install_bytes
        other_bytes = max(
            0, install_bytes - worlds_total_bytes - system_addons_bytes - logs_bytes
        )
    else:
        total_bytes = install_bytes + logs_bytes
        other_bytes = max(0, install_bytes - worlds_total_bytes - system_addons_bytes)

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


def _collect_plugin_storage(
    *,
    installed_origins: dict[str, str],
    plugins_dir: Path,
    plugin_data_dir: Path,
) -> list[PluginStorageInfo]:
    names: set[str] = set(installed_origins.keys())
    if plugin_data_dir.is_dir() and not plugin_data_dir.is_symlink():
        try:
            with os.scandir(plugin_data_dir) as entries:
                for entry in entries:
                    if (
                        not entry.is_symlink()
                        and entry.is_dir(follow_symlinks=False)
                        and entry.name.lower() not in RESERVED_PLUGIN_DIRS
                    ):
                        names.add(entry.name)
        except OSError:
            pass

    items: list[PluginStorageInfo] = []
    for name in names:
        installed = name in installed_origins
        raw_source = installed_origins.get(name, "orphaned")
        source: Literal["builtin", "user", "orphaned"] = (
            "builtin"
            if raw_source == "builtin"
            else "user" if raw_source == "user" else "orphaned"
        )
        code_bytes = 0
        if source == "user" and str(plugins_dir):
            pkg_dir = plugins_dir / name
            mod_file = plugins_dir / f"{name}.py"
            if pkg_dir.is_dir():
                code_bytes = dir_size_bytes(pkg_dir)
            elif mod_file.is_file():
                code_bytes = dir_size_bytes(mod_file)
        data_bytes = (
            dir_size_bytes(plugin_data_dir / name) if str(plugin_data_dir) else 0
        )
        total = code_bytes + data_bytes
        if not installed and data_bytes == 0:
            continue
        items.append(
            PluginStorageInfo(
                plugin_name=name,
                installed=installed,
                is_orphaned=not installed,
                source=source,
                code_bytes=code_bytes,
                data_bytes=data_bytes,
                total_bytes=total,
            )
        )

    items.sort(key=lambda item: (-item.total_bytes, item.plugin_name.lower()))
    return items


@api_method("get_server_storage", required_scope=PluginScope.SERVERS_READ)
async def get_server_storage(
    request: GetServerStorageRequest, *, app_context: AppContext
) -> GetServerStorageResponse:
    """Return a cached async disk-usage breakdown for one managed server."""
    server = app_context.get_server(request.server_name)
    server_dir = Path(server.paths.server_dir)
    server_log_dir = Path(server.paths.server_log_dir)
    backups_root = Path(str(app_context.settings.get("paths.backups") or ""))
    backup_dir = backups_root / request.server_name

    cache_key = _server_cache_key(
        request.server_name, server_dir, backup_dir, server_log_dir
    )

    async def _compute_async() -> ServerStorageBreakdown:
        try:
            active_world_name: str | None = await server.get_world_name()
        except Exception:
            active_world_name = None
        return await run_in_thread(
            _compute_server_storage,
            server_name=request.server_name,
            server_dir=server_dir,
            backup_dir=backup_dir,
            active_world_name=active_world_name,
            server_log_dir=server_log_dir,
        )

    breakdown, was_cached = await _coalesced_cached_compute(
        cache_key,
        refresh=request.refresh,
        compute=_compute_async,
    )
    if was_cached:
        breakdown = breakdown.model_copy(update={"cached": True})
    return GetServerStorageResponse(storage=breakdown)


@api_method("get_application_storage", required_scope=PluginScope.SERVERS_READ)
async def get_application_storage(
    request: GetApplicationStorageRequest, *, app_context: AppContext
) -> GetApplicationStorageResponse:
    """Return cached async storage totals across servers, backups, content, downloads, plugins, DB, logs, and host disks."""
    servers_dir = Path(str(app_context.settings.get("paths.servers") or ""))
    backups_dir = Path(str(app_context.settings.get("paths.backups") or ""))
    content_dir = Path(str(app_context.settings.get("paths.content") or ""))
    downloads_dir = Path(str(app_context.settings.get("paths.downloads") or ""))
    plugins_dir = Path(str(app_context.settings.get("paths.plugins") or ""))
    config_dir = Path(str(app_context.config_dir or ""))
    plugin_data_dir = config_dir / "plugins" if str(config_dir) else Path("")
    app_logs_dir = _resolve_app_logs_dir(app_context)
    themes_dir = (
        Path(str(app_context.settings.get("paths.themes") or ""))
        if app_context.settings.get("paths.themes")
        else (config_dir / "themes" if str(config_dir) else Path(""))
    )
    db_path = _sqlite_db_path(app_context)

    cache_key = _app_cache_key(
        servers_dir=servers_dir,
        backups_dir=backups_dir,
        content_dir=content_dir,
        downloads_dir=downloads_dir,
        plugins_dir=plugins_dir,
        plugin_data_dir=plugin_data_dir,
        app_logs_dir=app_logs_dir,
        themes_dir=themes_dir,
        db_path=db_path,
    )

    async def _compute_async() -> GetApplicationStorageResponse:
        server_entries: list[tuple[str, Path, Path, Path, str | None]] = []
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
                            Path(srv.paths.server_log_dir),
                            world_name,
                        )
                    )
                except Exception:
                    continue

        installed_origins: dict[str, str] = {}
        pm = getattr(app_context, "plugin_manager", None)
        if pm is not None:
            for p_name in getattr(pm, "plugin_config", {}).keys():
                origin = pm.get_plugin_origin(p_name)
                installed_origins[p_name] = str(origin.get("source", "user"))

        database_info = await _collect_database_storage(app_context)

        def _compute_sync() -> GetApplicationStorageResponse:
            server_summaries: list[ServerStorageSummary] = []
            servers_total = 0
            overlapping_server_logs = 0
            counted_log_roots: set[str] = set()
            for name, s_dir, b_dir, s_log_dir, w_name in server_entries:
                detail = _compute_server_storage(
                    server_name=name,
                    server_dir=s_dir,
                    backup_dir=b_dir,
                    active_world_name=w_name,
                    server_log_dir=s_log_dir,
                )
                servers_total += detail.total_bytes
                if (
                    str(app_logs_dir)
                    and str(s_log_dir)
                    and _is_subpath(s_log_dir, app_logs_dir)
                ):
                    norm_log_dir = _norm_realpath(s_log_dir)
                    if norm_log_dir not in counted_log_roots:
                        counted_log_roots.add(norm_log_dir)
                        overlapping_server_logs += detail.logs_bytes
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
            server_summaries.sort(
                key=lambda item: (-item.total_bytes, item.server_name.lower())
            )

            backups_total = dir_size_bytes(backups_dir)
            content_worlds = dir_size_bytes(content_dir / "worlds")
            content_addons = dir_size_bytes(content_dir / "addons")
            downloads_total = dir_size_bytes(downloads_dir)
            downloads_custom = dir_size_bytes(downloads_dir / "custom")
            downloads_cache = max(0, downloads_total - downloads_custom)
            downloads_files_count = _count_files(downloads_dir)
            plugins_total = dir_size_bytes(plugins_dir) if str(plugins_dir) else 0
            plugin_data_total = (
                dir_size_bytes(plugin_data_dir) if str(plugin_data_dir) else 0
            )
            raw_app_logs_total = (
                dir_size_bytes(app_logs_dir) if str(app_logs_dir) else 0
            )
            app_logs_total = max(0, raw_app_logs_total - overlapping_server_logs)
            themes_total = dir_size_bytes(themes_dir) if str(themes_dir) else 0
            plugin_items = _collect_plugin_storage(
                installed_origins=installed_origins,
                plugins_dir=plugins_dir,
                plugin_data_dir=plugin_data_dir,
            )

            bsm_total = (
                servers_total
                + backups_total
                + content_worlds
                + content_addons
                + downloads_total
                + plugins_total
                + plugin_data_total
                + app_logs_total
                + themes_total
                + database_info.total_bytes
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
                DiskUsageInfo.model_validate(item)
                for item in disk_usage_for_paths(labeled)
            ]

            return GetApplicationStorageResponse(
                servers_total_bytes=servers_total,
                backups_total_bytes=backups_total,
                content_worlds_bytes=content_worlds,
                content_addons_bytes=content_addons,
                downloads_bytes=downloads_total,
                downloads_cache_bytes=downloads_cache,
                downloads_custom_bytes=downloads_custom,
                downloads_files_count=downloads_files_count,
                plugins_bytes=plugins_total,
                plugin_data_bytes=plugin_data_total,
                app_logs_bytes=app_logs_total,
                themes_bytes=themes_total,
                database=database_info,
                bsm_total_bytes=bsm_total,
                disks=disks,
                servers=server_summaries,
                plugins=plugin_items,
                computed_at=datetime.now(timezone.utc),
                cached=False,
            )

        return await run_in_thread(_compute_sync)

    result: GetApplicationStorageResponse
    result, was_cached = await _coalesced_cached_compute(
        cache_key,
        refresh=request.refresh,
        compute=_compute_async,
    )
    if was_cached:
        result = result.model_copy(update={"cached": True})
    return result


@api_method("maintain_database_storage", expose_to_plugins=False)
async def maintain_database_storage(
    request: DatabaseMaintenanceRequest, *, app_context: AppContext
) -> DatabaseMaintenanceResponse:
    """Preview or purge old database history rows and compact SQLite storage."""
    if not (
        request.purge_audit_logs
        or request.purge_diagnostic_history
        or request.purge_scheduler_history
        or request.purge_expired_sessions
        or request.purge_auth_events
        or request.purge_player_sessions
        or request.purge_player_name_history
        or request.purge_player_moderation_events
        or request.vacuum
    ):
        raise UserInputError(
            "Select at least one database maintenance or purge operation."
        )

    db = app_context.db
    dialect = await _detect_dialect(app_context)
    is_sqlite = dialect == "sqlite"
    db_path = _sqlite_db_path(app_context) if is_sqlite else None
    before_total = (
        sum(await run_in_thread(_sqlite_file_sizes, db_path))
        if is_sqlite
        else await _query_external_db_size(app_context, dialect)
    )

    now_dt = datetime.now(timezone.utc)
    cutoff_dt = now_dt - timedelta(days=request.older_than_days)
    cutoff_ts = cutoff_dt.timestamp()
    cutoff_unix = int(cutoff_ts)
    now_unix = int(now_dt.timestamp())
    cutoff_iso = cutoff_dt.isoformat()

    rows_affected: dict[str, int] = {}

    async with db.session_manager() as session:
        if request.purge_audit_logs:
            cond = AuditLog.timestamp < cutoff_dt
            count = int(
                (
                    await session.scalar(
                        select(func.count()).select_from(AuditLog).where(cond)
                    )
                )
                or 0
            )
            rows_affected["audit_logs"] = count
            if not request.dry_run and count > 0:
                await session.execute(delete(AuditLog).where(cond))

        if request.purge_diagnostic_history:
            cond = DiagnosticHistoryRow.timestamp < cutoff_ts
            count = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(DiagnosticHistoryRow)
                        .where(cond)
                    )
                )
                or 0
            )
            rows_affected["diagnostic_history"] = count
            if not request.dry_run and count > 0:
                await session.execute(delete(DiagnosticHistoryRow).where(cond))

        if request.purge_expired_sessions:
            sess_cond = or_(
                LoginSession.expires_at < now_unix,
                LoginSession.revoked_at < cutoff_unix,
            )
            count = int(
                (
                    await session.scalar(
                        select(func.count()).select_from(LoginSession).where(sess_cond)
                    )
                )
                or 0
            )
            rows_affected["login_sessions"] = count
            if not request.dry_run and count > 0:
                await session.execute(delete(LoginSession).where(sess_cond))

        if request.purge_auth_events:
            auth_cond = AuthSecurityEvent.timestamp < cutoff_unix
            count = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(AuthSecurityEvent)
                        .where(auth_cond)
                    )
                )
                or 0
            )
            rows_affected["auth_security_events"] = count
            if not request.dry_run and count > 0:
                await session.execute(delete(AuthSecurityEvent).where(auth_cond))

        if request.purge_player_sessions:
            player_repo = PlayerRepository()
            rows_affected["player_sessions"] = (
                await player_repo.prune_completed_sessions(
                    session,
                    cutoff_dt=cutoff_dt,
                    dry_run=request.dry_run,
                )
            )

        if request.purge_player_moderation_events:
            mod_repo = ModerationRepository()
            rows_affected["player_moderation_events"] = await mod_repo.prune_events(
                session,
                older_than_days=request.older_than_days,
                voided_only=request.purge_player_moderation_voided_only,
                dry_run=request.dry_run,
            )

        if not request.dry_run:
            await session.commit()

    if request.purge_scheduler_history:
        scheduler_svc = getattr(app_context, "_scheduler", None)
        sched_repo = (
            getattr(scheduler_svc, "repository", None)
            if scheduler_svc is not None
            else None
        )
        if sched_repo is None or not hasattr(sched_repo, "prune_terminal_groups"):
            sched_repo = SchedulerRepository(db, storage=app_context.storage)
        groups_pruned, targets_pruned = await sched_repo.prune_terminal_groups(
            cutoff_iso=cutoff_iso,
            dry_run=request.dry_run,
        )
        rows_affected["execution_groups"] = groups_pruned
        rows_affected["target_executions"] = targets_pruned

    if request.purge_player_name_history:
        history_store = getattr(app_context.storage, "player_name_history", None)
        if history_store is not None and hasattr(history_store, "prune_history"):
            raw_max_entries = app_context.settings.get(
                "retention.player_name_history_max_entries", 50
            )
            max_entries = 50 if raw_max_entries is None else int(raw_max_entries)
            rows_affected["player_name_history"] = await history_store.prune_history(
                max_age_days=request.older_than_days,
                max_entries=max_entries,
                dry_run=request.dry_run,
            )
        else:
            rows_affected["player_name_history"] = 0

    vacuumed = False
    engine = db.engine
    if request.vacuum and not request.dry_run and engine is not None:
        if is_sqlite and db_path is not None:
            async with engine.connect() as conn:
                autocommit_conn = await conn.execution_options(
                    isolation_level="AUTOCOMMIT"
                )
                await autocommit_conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
                await autocommit_conn.execute(text("VACUUM"))
            vacuumed = True
        elif dialect == "postgresql":
            async with engine.connect() as conn:
                autocommit_conn = await conn.execution_options(
                    isolation_level="AUTOCOMMIT"
                )
                await autocommit_conn.execute(text("VACUUM ANALYZE"))
            vacuumed = True
        elif dialect in ("mysql", "mariadb"):
            allowed_tables = (
                "audit_logs",
                "diagnostic_history",
                "execution_groups",
                "target_executions",
                "login_sessions",
                "auth_security_events",
                "player_sessions",
            )
            targets = [tbl for tbl in allowed_tables if tbl in rows_affected] or list(
                allowed_tables
            )
            async with engine.connect() as conn:
                autocommit_conn = await conn.execution_options(
                    isolation_level="AUTOCOMMIT"
                )
                for tbl in targets:
                    await autocommit_conn.execute(text(f"OPTIMIZE TABLE `{tbl}`"))
            vacuumed = True

    after_total = (
        sum(await run_in_thread(_sqlite_file_sizes, db_path))
        if is_sqlite
        else await _query_external_db_size(app_context, dialect)
    )
    reclaimed = max(0, before_total - after_total) if not request.dry_run else 0
    total_rows = sum(rows_affected.values())

    if not request.dry_run:
        _invalidate_storage_cache()

    return DatabaseMaintenanceResponse(
        dry_run=request.dry_run,
        rows_affected=rows_affected,
        total_rows_affected=total_rows,
        size_before_bytes=before_total,
        size_after_bytes=after_total,
        reclaimed_bytes=reclaimed,
        vacuumed=vacuumed,
        message=(
            f"Dry-run: {total_rows} row(s) eligible for purge."
            if request.dry_run
            else f"Database maintenance complete: purged {total_rows} row(s)."
        ),
    )


def _collect_active_log_paths(
    app_context: AppContext,
    app_logs_dir: Path,
) -> tuple[set[str], set[str]]:
    """Collect normalized canonical paths of all live app and server log files.

    Returns ``(active_realpaths, failed_server_names)``. Servers whose active
    console state cannot be inspected safely are reported in
    ``failed_server_names`` so callers fail closed and skip pruning them.
    """
    active: set[str] = set()
    active.update(
        get_active_application_log_paths(
            str(app_logs_dir) if str(app_logs_dir) else None
        )
    )
    # Also protect any open root file handler regardless of configured directory.
    active.update(get_active_application_log_paths(None))

    failed_servers: set[str] = set()
    seen_servers: dict[str, Any] = {}

    cached_servers = getattr(app_context, "_servers", None)
    if isinstance(cached_servers, dict):
        for s_name, srv in list(cached_servers.items()):
            seen_servers[str(s_name)] = srv

    state = getattr(app_context, "state", None)
    state_servers = getattr(state, "servers", None)
    if isinstance(state_servers, dict):
        for s_name in list(state_servers.keys()):
            name_str = str(s_name)
            if name_str in seen_servers:
                continue
            try:
                seen_servers[name_str] = app_context.get_server(
                    name_str, require_installation=False
                )
            except Exception:
                failed_servers.add(name_str)

    for s_name, srv in seen_servers.items():
        try:
            process = getattr(srv, "process", None)
            if process is None:
                continue
            runs = getattr(process, "console_runs", ())
            for run in list(runs):
                closed = getattr(run, "closed", None)
                is_closed = closed.is_set() if closed is not None else False
                if not is_closed:
                    log_path = getattr(run, "log_path", None)
                    if log_path:
                        active.add(_norm_realpath(log_path))
        except Exception:
            failed_servers.add(s_name)

    return active, failed_servers


@api_method("prune_storage_logs", expose_to_plugins=False)
async def prune_storage_logs(
    request: PruneLogsRequest, *, app_context: AppContext
) -> PruneLogsResponse:
    """Preview or delete rotated application and server log files older than ``older_than_days``.

    Active application log handlers and open Bedrock server console runs are
    excluded from both preview and execution.
    """
    if not request.include_app_logs and not request.include_server_logs:
        raise UserInputError("Select application logs, server logs, or both.")

    app_logs_dir = _resolve_app_logs_dir(app_context)

    def _run() -> PruneLogsResponse:
        cutoff_epoch = time.time() - (request.older_than_days * 86400)
        active_paths, failed_servers = _collect_active_log_paths(
            app_context, app_logs_dir
        )
        candidates: list[tuple[Path, int, str | None]] = []
        seen_candidates: set[str] = set()

        def _scan_log_dir(directory: Path, owner_server: str | None) -> None:
            if not str(directory) or not directory.is_dir() or directory.is_symlink():
                return
            try:
                base_real = _norm_realpath(directory)
                with os.scandir(directory) as entries:
                    for entry in entries:
                        try:
                            if entry.is_symlink() or not entry.is_file(
                                follow_symlinks=False
                            ):
                                continue
                            if not _is_prunable_log_filename(entry.name):
                                continue
                            entry_path = Path(entry.path)
                            target_real = _norm_realpath(entry_path)
                            if (
                                os.path.commonpath([base_real, target_real])
                                != base_real
                                or target_real == base_real
                            ):
                                continue
                            if (
                                target_real in active_paths
                                or target_real in seen_candidates
                            ):
                                continue
                            st = entry.stat(follow_symlinks=False)
                            if st.st_mtime <= cutoff_epoch:
                                seen_candidates.add(target_real)
                                candidates.append(
                                    (entry_path, max(0, int(st.st_size)), owner_server)
                                )
                        except (OSError, ValueError):
                            continue
            except OSError:
                return

        if request.include_app_logs:
            _scan_log_dir(app_logs_dir, None)

        if request.include_server_logs:
            scanned_dirs: set[str] = set()
            canonical_servers_logs = (
                app_logs_dir / "servers" if str(app_logs_dir) else Path("")
            )
            if (
                str(canonical_servers_logs)
                and canonical_servers_logs.is_dir()
                and not canonical_servers_logs.is_symlink()
            ):
                try:
                    with os.scandir(canonical_servers_logs) as entries:
                        for entry in entries:
                            if entry.is_symlink() or not entry.is_dir(
                                follow_symlinks=False
                            ):
                                continue
                            if entry.name in failed_servers:
                                continue
                            sub_path = Path(entry.path)
                            norm_sub = _norm_realpath(sub_path)
                            if norm_sub in scanned_dirs:
                                continue
                            scanned_dirs.add(norm_sub)
                            _scan_log_dir(sub_path, entry.name)
                except OSError:
                    pass

            state = getattr(app_context, "state", None)
            state_servers = getattr(state, "servers", None)
            if isinstance(state_servers, dict):
                for s_name in list(state_servers.keys()):
                    name_str = str(s_name)
                    if name_str in failed_servers:
                        continue
                    try:
                        srv = app_context.get_server(
                            name_str, require_installation=False
                        )
                        s_log_dir = Path(srv.paths.server_log_dir)
                        if not s_log_dir.is_dir() or s_log_dir.is_symlink():
                            continue
                        norm_sub = _norm_realpath(s_log_dir)
                        if norm_sub in scanned_dirs:
                            continue
                        scanned_dirs.add(norm_sub)
                        _scan_log_dir(s_log_dir, name_str)
                    except Exception:
                        continue

        total_bytes = sum(size for _, size, _ in candidates)
        sample_files = [path.name for path, _, _ in candidates[:50]]
        deleted = 0
        reclaimed = 0

        if not request.dry_run:
            for path, size, owner_server in candidates:
                try:
                    fresh_active, fresh_failed = _collect_active_log_paths(
                        app_context, app_logs_dir
                    )
                    if owner_server and owner_server in fresh_failed:
                        continue
                    if path.is_symlink():
                        continue
                    if _norm_realpath(path) in fresh_active:
                        continue
                    path.unlink()
                    deleted += 1
                    reclaimed += size
                except OSError:
                    continue
            _invalidate_storage_cache()
        else:
            reclaimed = total_bytes

        return PruneLogsResponse(
            dry_run=request.dry_run,
            files_matched=len(candidates),
            files_deleted=deleted,
            reclaimed_bytes=reclaimed,
            sample_files=sample_files,
            message=(
                f"Dry-run: {len(candidates)} old log file(s) eligible."
                if request.dry_run
                else f"Deleted {deleted} old log file(s)."
            ),
        )

    return await run_in_thread(_run)


@api_method("purge_plugin_data", expose_to_plugins=False)
async def purge_plugin_data(
    request: PurgePluginDataRequest, *, app_context: AppContext
) -> PurgePluginDataResponse:
    """Preview or delete a plugin's data directory under ``<config_dir>/plugins/<name>``."""
    name = request.name.strip()
    validate_plugin_identifier(name)

    raw_config_dir = str(app_context.config_dir or "").strip()
    if not raw_config_dir:
        raise UserInputError("Plugin data root is not configured.")
    config_dir = Path(raw_config_dir)
    reject_symlinks_along(config_dir, ("plugins", name))

    raw_root = config_dir / "plugins"
    raw_target = raw_root / name
    plugin_data_root = raw_root.resolve()
    target_dir = raw_target.resolve()
    if (
        target_dir == plugin_data_root
        or target_dir.parent != plugin_data_root
        or target_dir.name.lower() in RESERVED_PLUGIN_DIRS
    ):
        raise UserInputError("Invalid plugin data path.")

    pm = getattr(app_context, "plugin_manager", None)
    installed_names = set(getattr(pm, "plugin_config", {}).keys()) if pm else set()
    is_orphaned = name not in installed_names

    def _run() -> PurgePluginDataResponse:
        reject_symlinks_along(config_dir, ("plugins", name))
        if not raw_target.exists() or not raw_target.is_dir():
            return PurgePluginDataResponse(
                dry_run=request.dry_run,
                name=name,
                is_orphaned=is_orphaned,
                files_count=0,
                reclaimed_bytes=0,
                message=f"No data directory found for plugin '{name}'.",
            )
        if raw_target.resolve() != target_dir or target_dir.parent != plugin_data_root:
            raise UserInputError("Invalid plugin data path.")

        files_count = _count_files(raw_target)
        size_bytes = dir_size_bytes(raw_target)
        if not request.dry_run:
            # Re-verify path safety right before destructive removal.
            reject_symlinks_along(config_dir, ("plugins", name))
            if (
                raw_target.is_symlink()
                or raw_target.resolve() != target_dir
                or target_dir.parent != plugin_data_root
            ):
                raise UserInputError("Plugin data path changed during purge.")
            shutil.rmtree(raw_target)
            _invalidate_storage_cache()
        return PurgePluginDataResponse(
            dry_run=request.dry_run,
            name=name,
            is_orphaned=is_orphaned,
            files_count=files_count,
            reclaimed_bytes=size_bytes,
            message=(
                f"Dry-run: plugin '{name}' data directory uses {size_bytes} bytes across {files_count} file(s)."
                if request.dry_run
                else f"Purged data directory for plugin '{name}'."
            ),
        )

    if not request.dry_run and pm is not None:
        async with pm.guard_plugin_data_purge(name):
            return await run_in_thread(_run)
    return await run_in_thread(_run)


__all__ = [
    "get_application_storage",
    "get_server_storage",
    "maintain_database_storage",
    "prune_storage_logs",
    "purge_plugin_data",
]
