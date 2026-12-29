"""Bounded log history, file browsing, structured filtering, downloads, and DB-free logging config."""

import asyncio
import logging
from pathlib import Path
from typing import AsyncIterator, Literal

import aiofiles
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security
from fastapi.responses import StreamingResponse

from ...config import bcm_config
from ...context import AppContext
from ...error import ConfigurationError, InvalidServerNameError
from ...logging import apply_logging_config
from ...logs.inventory import (
    list_app_log_files,
    list_server_log_files,
    resolve_log_file,
)
from ...logs.parser import query_application_log, query_server_log
from ...logs.reader import read_byte_page, search_raw_log_lines
from ...models.logs import (
    ListLogFilesResponse,
    LogEntriesPageResponse,
    LogEntry,
    LogFileInfo,
    LoggingConfigResponse,
    LogRawSearchMatch,
    LogRawSearchResponse,
    UpdateLoggingConfigRequest,
)
from ...utils.server import core_validate_server_name_format
from ..deps import get_app_context
from ..deps.auth import (
    no_store,
    require_context_permission,
    require_permissions,
    require_recent_interactive,
)
from ..realtime.log_streamer import LogHistoryPage
from ..schemas import UserResponse
from ..security.access_metadata import describe_access
from ..security.access_policy import Permission
from ..security.authorization import server_collection

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/logs",
    tags=["Logs"],
    dependencies=[Depends(no_store)],
)
LOG_ACCESS = [
    {
        "condition": "topic=server_log:<server>",
        "schemes": ["OAuth2PasswordBearer", "APIKeyCookie", "IntegrationToken"],
        "permissions": [Permission.SERVERS_LOGS],
    },
    {
        "condition": "topic=app_log or app_logs",
        "schemes": ["OAuth2PasswordBearer", "APIKeyCookie", "IntegrationToken"],
        "permissions": [Permission.APPLICATION_LOGS],
    },
]
LOG_SCOPE_ACCESS = [
    {
        "condition": "scope=server",
        "schemes": ["OAuth2PasswordBearer", "APIKeyCookie", "IntegrationToken"],
        "permissions": [Permission.SERVERS_LOGS],
    },
    {
        "condition": "scope=app",
        "schemes": ["OAuth2PasswordBearer", "APIKeyCookie", "IntegrationToken"],
        "permissions": [Permission.APPLICATION_LOGS],
    },
]


async def _authorize_scope(
    request: Request,
    current_user: UserResponse,
    app_context: AppContext,
    scope: Literal["app", "server"],
    server_name: str | None,
) -> None:
    if scope == "app":
        await require_context_permission(
            request, current_user, Permission.APPLICATION_LOGS
        )
        return
    if not server_name:
        raise HTTPException(
            status_code=400, detail="server_name is required when scope is 'server'."
        )
    try:
        core_validate_server_name_format(server_name)
    except InvalidServerNameError:
        raise HTTPException(status_code=400, detail="Invalid server name.") from None
    await require_context_permission(
        request, current_user, Permission.SERVERS_LOGS, server_name
    )
    if app_context.state.servers.get(server_name) is None:
        raise HTTPException(status_code=404, detail="Server is unavailable.")


def _resolve_authorized_file(
    app_context: AppContext,
    scope: Literal["app", "server"],
    filename: str,
    server_name: str | None,
) -> Path:
    try:
        return resolve_log_file(
            app_context.log_dir, scope, filename, server_name=server_name
        )
    except InvalidServerNameError:
        raise HTTPException(status_code=400, detail="Invalid server name.") from None
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Log file not found.") from None


async def _stream_file_chunks(
    path: Path, chunk_size: int = 64 * 1024
) -> AsyncIterator[bytes]:
    async with aiofiles.open(path, "rb") as handle:
        while True:
            chunk = await handle.read(chunk_size)
            if not chunk:
                break
            yield chunk


@router.get("/history", response_model=LogHistoryPage, operation_id="get_log_history")
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["application-log-admin", "topic-server-access"],
    allowed_roles=["moderator", "admin"],
    credential_alternatives=LOG_ACCESS,
)
@server_collection
async def get_log_history(
    request: Request,
    topic: str = Query(min_length=1, max_length=256),
    before: int | None = Query(default=None, ge=0),
    file_id: str | None = Query(default=None, max_length=64),
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
) -> LogHistoryPage:
    """Return a bounded trailing page for an active live log topic."""
    if topic in ("app_log", "app_logs"):
        await require_context_permission(
            request, current_user, Permission.APPLICATION_LOGS
        )
    elif topic.startswith("server_log:"):
        server_name = topic.split(":", 1)[1]
        await require_context_permission(
            request, current_user, Permission.SERVERS_LOGS, server_name
        )
        try:
            core_validate_server_name_format(server_name)
        except InvalidServerNameError:
            raise HTTPException(
                status_code=400, detail="Invalid server name."
            ) from None
        if app_context.state.servers.get(server_name) is None:
            raise HTTPException(status_code=404, detail="Server is unavailable.")
    else:
        raise HTTPException(status_code=400, detail="Invalid log topic.")
    try:
        return await app_context.log_streamer.read_history(topic, before, file_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Log is unavailable.") from None
    except ValueError:
        raise HTTPException(
            status_code=409, detail="Log file changed; reload the viewer."
        ) from None


@router.get(
    "/files",
    response_model=ListLogFilesResponse,
    operation_id="list_log_files",
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["application-log-admin", "topic-server-access"],
    allowed_roles=["moderator", "admin"],
    credential_alternatives=LOG_SCOPE_ACCESS,
)
@server_collection
async def list_log_files(
    request: Request,
    scope: Literal["app", "server"] = Query(default="app"),
    server_name: str | None = Query(default=None, max_length=128),
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
) -> ListLogFilesResponse:
    """List available application or server log files (active, historical, and rotated)."""
    await _authorize_scope(request, current_user, app_context, scope, server_name)
    if scope == "app":
        active_path = await app_context.log_streamer._get_app_log_path()
        items = await asyncio.to_thread(
            list_app_log_files, app_context.log_dir, active_path=active_path or ""
        )
    else:
        assert server_name is not None
        active_path = None
        try:
            server = app_context.get_server(server_name, require_installation=False)
            runs = server.process.console_runs
            open_runs = [run for run in runs if not run.closed.is_set()]
            if open_runs:
                active_path = open_runs[-1].log_path
        except Exception:
            active_path = None
        items = await asyncio.to_thread(
            list_server_log_files,
            app_context.log_dir,
            server_name,
            active_path=active_path,
        )

    files = [
        LogFileInfo(
            filename=item.filename,
            scope=item.scope,
            server_name=item.server_name,
            size_bytes=item.size_bytes,
            modified_at=item.modified_at,
            is_active=item.is_active,
            is_rotated=item.is_rotated,
        )
        for item in items
    ]
    active_filename = next((item.filename for item in files if item.is_active), None)
    return ListLogFilesResponse(files=files, active_filename=active_filename)


@router.get(
    "/files/{filename}/entries",
    response_model=LogEntriesPageResponse,
    operation_id="get_log_file_entries",
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["application-log-admin", "topic-server-access"],
    allowed_roles=["moderator", "admin"],
    credential_alternatives=LOG_SCOPE_ACCESS,
)
@server_collection
async def get_log_file_entries(
    filename: str,
    request: Request,
    scope: Literal["app", "server"] = Query(default="app"),
    server_name: str | None = Query(default=None, max_length=128),
    levels: list[str] | None = Query(default=None),
    logger: str | None = Query(default=None, max_length=256),
    entry_server: str | None = Query(default=None, max_length=128),
    search: str | None = Query(default=None, max_length=512),
    since: str | None = Query(default=None, max_length=64),
    until: str | None = Query(default=None, max_length=64),
    order: Literal["desc", "asc"] = Query(default="desc"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
) -> LogEntriesPageResponse:
    """Parse and filter structured entries from a specific log file."""
    await _authorize_scope(request, current_user, app_context, scope, server_name)
    path = await asyncio.to_thread(
        _resolve_authorized_file, app_context, scope, filename, server_name
    )

    # Support both repeated ?levels=ERROR&levels=WARNING and comma-separated ?levels=ERROR,WARNING.
    expanded_levels: list[str] | None = None
    if levels is not None:
        expanded_levels = []
        for raw in levels:
            expanded_levels.extend(
                part.strip() for part in raw.split(",") if part.strip()
            )

    try:
        if scope == "server":
            result = await asyncio.to_thread(
                query_server_log,
                path,
                server_name=server_name,
                levels=expanded_levels,
                logger_filter=logger,
                search=search,
                since=since,
                until=until,
                order=order,
                offset=offset,
                limit=limit,
            )
        else:
            result = await asyncio.to_thread(
                query_application_log,
                path,
                levels=expanded_levels,
                logger_filter=logger,
                entry_server=entry_server,
                search=search,
                since=since,
                until=until,
                order=order,
                offset=offset,
                limit=limit,
            )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Log file not found.") from None

    return LogEntriesPageResponse(
        filename=path.name,
        file_id=result.file_id,
        entries=[
            LogEntry(
                line_number=entry.line_number,
                timestamp=entry.timestamp,
                level=entry.level,
                logger=entry.logger,
                server_name=entry.server_name,
                message=entry.message,
                traceback=entry.traceback,
            )
            for entry in result.entries
        ],
        total_entries=result.total_entries,
        total_matched=result.total_matched,
        offset=result.offset,
        limit=result.limit,
        has_more=result.has_more,
        truncated=result.truncated,
        level_counts=result.level_counts,
        loggers=result.loggers,
        servers=result.servers,
    )


@router.get(
    "/files/{filename}/content",
    response_model=LogHistoryPage,
    operation_id="get_log_file_content",
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["application-log-admin", "topic-server-access"],
    allowed_roles=["moderator", "admin"],
    credential_alternatives=LOG_SCOPE_ACCESS,
)
@server_collection
async def get_log_file_content(
    filename: str,
    request: Request,
    scope: Literal["app", "server"] = Query(default="app"),
    server_name: str | None = Query(default=None, max_length=128),
    before: int | None = Query(default=None, ge=0),
    file_id: str | None = Query(default=None, max_length=64),
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
) -> LogHistoryPage:
    """Read a bounded raw UTF-8 byte page from a specific log file."""
    await _authorize_scope(request, current_user, app_context, scope, server_name)
    path = await asyncio.to_thread(
        _resolve_authorized_file, app_context, scope, filename, server_name
    )
    try:
        page = await read_byte_page(path, before=before, file_id=file_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Log file not found.") from None
    except ValueError:
        raise HTTPException(
            status_code=409, detail="Log file changed; reload the viewer."
        ) from None
    return LogHistoryPage(
        data=page.data,
        start=page.start,
        end=page.end,
        file_id=page.file_id,
        has_more=page.has_more,
    )


@router.get(
    "/files/{filename}/search",
    response_model=LogRawSearchResponse,
    operation_id="search_log_file",
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["application-log-admin", "topic-server-access"],
    allowed_roles=["moderator", "admin"],
    credential_alternatives=LOG_SCOPE_ACCESS,
)
@server_collection
async def search_log_file(
    filename: str,
    request: Request,
    search: str = Query(min_length=1, max_length=512),
    scope: Literal["app", "server"] = Query(default="server"),
    server_name: str | None = Query(default=None, max_length=128),
    max_matches: int = Query(default=500, ge=1, le=2000),
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
) -> LogRawSearchResponse:
    """Search a raw application or server log file case-insensitively."""
    await _authorize_scope(request, current_user, app_context, scope, server_name)
    path = await asyncio.to_thread(
        _resolve_authorized_file, app_context, scope, filename, server_name
    )
    try:
        result = await asyncio.to_thread(
            search_raw_log_lines, path, search=search, max_matches=max_matches
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Log file not found.") from None
    return LogRawSearchResponse(
        filename=path.name,
        file_id=result.file_id,
        matches=[
            LogRawSearchMatch(line_number=m.line_number, line=m.line)
            for m in result.matches
        ],
        total_matched=result.total_matched,
        truncated=result.truncated,
    )


@router.get(
    "/files/{filename}/download",
    response_class=StreamingResponse,
    operation_id="download_log_file",
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["application-log-admin", "topic-server-access"],
    allowed_roles=["moderator", "admin"],
    credential_alternatives=LOG_SCOPE_ACCESS,
)
@server_collection
async def download_log_file(
    filename: str,
    request: Request,
    scope: Literal["app", "server"] = Query(default="app"),
    server_name: str | None = Query(default=None, max_length=128),
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
) -> StreamingResponse:
    """Download an entire application or server log file as UTF-8 plain text."""
    await _authorize_scope(request, current_user, app_context, scope, server_name)
    path = await asyncio.to_thread(
        _resolve_authorized_file, app_context, scope, filename, server_name
    )
    safe_name = path.name.replace('"', "")
    return StreamingResponse(
        _stream_file_chunks(path),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/config",
    response_model=LoggingConfigResponse,
    operation_id="get_logging_config",
)
async def get_logging_config(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SETTINGS_READ]
    ),
) -> LoggingConfigResponse:
    """Return effective DB-free bootstrap logging configuration."""
    cfg = await asyncio.to_thread(bcm_config.get_logging_config)
    return LoggingConfigResponse.model_validate(cfg)


@router.put(
    "/config",
    response_model=LoggingConfigResponse,
    operation_id="update_logging_config",
)
@describe_access(
    "permission",
    additional_checks=["recent-interactive-verification"],
)
async def update_logging_config(
    payload: UpdateLoggingConfigRequest,
    request: Request,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SETTINGS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> LoggingConfigResponse:
    """Persist DB-free bootstrap logging settings and apply active handler levels live."""
    await require_recent_interactive(request, current_user, app_context)
    updates = payload.model_dump(exclude_none=True)
    try:
        updated = await asyncio.to_thread(bcm_config.update_logging_config, updates)
    except ConfigurationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None

    app_context._pre_app_config_cache = None
    app_context._log_level = str(updated["logging_level"])
    apply_logging_config(
        logging_level=updated["logging_level"],
        console_logging_level=updated["console_logging_level"],
        log_max_bytes=updated["log_max_bytes"],
        log_backup_count=updated["log_backup_count"],
    )
    logger.info(
        "User '%s' updated logging configuration (file=%s, console=%s).",
        current_user.username,
        updated["logging_level"],
        updated["console_logging_level"],
    )
    return LoggingConfigResponse.model_validate(updated)
