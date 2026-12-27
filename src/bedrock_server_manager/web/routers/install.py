import logging
import os
from datetime import datetime, timezone
from pathlib import Path

import aiofiles.ospath
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Security,
    UploadFile,
    status,
)

from ...api import install as install_api
from ...api import misc as misc_api
from ...api import server as server_api
from ...bedrock.downloader import (
    normalize_custom_zip_filename,
    parse_custom_zip_version,
    validate_custom_server_zip,
)
from ...context import AppContext
from ...error import BSMError
from ...filesystem.operations import (
    FileSizeLimitError,
    atomic_stream_file,
    resolve_contained_path,
)
from ...foundation.concurrency import run_in_thread
from ...logging import log_operation_error
from ...models import (
    DeleteServerDataRequest,
    InstallNewServerRequest,
    InstallServerPayload,
    PruneDownloadCacheRequest,
    PruneDownloadCacheResponse,
    PruneDownloadsPayload,
)
from ..deps import get_app_context
from ..deps.auth import (
    require_context_permission,
    require_permissions,
    require_recent_interactive,
)
from ..middleware.upload_limit import DEFAULT_CONTENT_UPLOAD_BYTES
from ..schemas import (
    BaseApiResponse,
    CustomZipInfo,
    CustomZipsResponse,
    CustomZipUploadResponse,
    InstallationAcceptedResponse,
    InstallConfirmationResponse,
    InstallServerResponse,
    UserResponse,
)
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)

router = APIRouter()


def _get_custom_downloads_dir(app_context: AppContext) -> Path:
    download_dir = app_context.settings.get("paths.downloads")
    if not isinstance(download_dir, str) or not download_dir:
        raise BSMError("DOWNLOAD_DIR setting is missing or empty in configuration.")
    return Path(download_dir) / "custom"


def _list_custom_zip_items(custom_dir: Path) -> list[CustomZipInfo]:
    if not custom_dir.is_dir():
        return []
    items: list[CustomZipInfo] = []
    with os.scandir(custom_dir) as entries:
        for entry in entries:
            if (
                entry.name.startswith(".")
                or not entry.name.lower().endswith(".zip")
                or entry.is_symlink()
                or not entry.is_file(follow_symlinks=False)
            ):
                continue
            stat_result = entry.stat(follow_symlinks=False)
            items.append(
                CustomZipInfo(
                    filename=entry.name,
                    size_bytes=stat_result.st_size,
                    modified_at=datetime.fromtimestamp(
                        stat_result.st_mtime, tz=timezone.utc
                    ),
                    detected_version=parse_custom_zip_version(entry.name),
                )
            )
    items.sort(key=lambda item: item.filename)
    return items


async def _resolve_existing_custom_zip(
    app_context: AppContext, filename: str
) -> tuple[str, Path]:
    safe_filename = normalize_custom_zip_filename(filename)
    custom_dir = _get_custom_downloads_dir(app_context)

    def _check_path() -> Path:
        if not custom_dir.is_dir():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Custom ZIP file not found.",
            )
        base_path = custom_dir.resolve()
        candidate = base_path / safe_filename
        if candidate.is_symlink():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="File links are not supported.",
            )
        resolved = candidate.resolve()
        if resolved == base_path or not resolved.is_relative_to(base_path):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Path traversal detected.",
            )
        if not resolved.exists() or not resolved.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Custom ZIP file not found.",
            )
        return resolved

    resolved = await run_in_thread(_check_path)
    return safe_filename, resolved


@router.get(
    "/api/downloads/list",
    operation_id="list_downloads",
    tags=["Downloads"],
    response_model=CustomZipsResponse,
)
async def get_custom_zips(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.DOWNLOADS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> CustomZipsResponse:
    custom_dir = _get_custom_downloads_dir(app_context)
    items = await run_in_thread(_list_custom_zip_items, custom_dir)
    return CustomZipsResponse(
        status="success",
        custom_zips=[item.filename for item in items],
        items=items,
    )


@router.post(
    "/api/downloads/custom/upload",
    operation_id="upload_custom_zip",
    tags=["Downloads"],
    response_model=CustomZipUploadResponse,
)
async def post_upload_custom_zip(
    file: UploadFile = File(..., json_schema_extra={"format": "binary"}),
    overwrite: bool = Query(
        default=False,
        description="Overwrite an existing custom ZIP with the same filename.",
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.DOWNLOADS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> CustomZipUploadResponse:
    """Stream and validate a custom Bedrock server installer ZIP into ``paths.downloads/custom``."""
    primary: BaseException | None = None
    try:
        safe_filename = normalize_custom_zip_filename(file.filename)
        custom_dir = _get_custom_downloads_dir(app_context)

        def _prepare_destination() -> Path:
            custom_dir.mkdir(parents=True, exist_ok=True)
            candidate = custom_dir.resolve() / safe_filename
            if candidate.is_symlink():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="File links are not supported.",
                )
            resolved = resolve_contained_path(
                custom_dir,
                safe_filename,
                single_segment=True,
                reject_symlink=True,
            )
            if not overwrite and resolved.exists():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Custom install ZIP '{safe_filename}' already exists. "
                        "Pass overwrite=true to replace it."
                    ),
                )
            return resolved

        destination = await run_in_thread(_prepare_destination)
        max_upload_bytes = int(
            app_context.settings.get(
                "web.max_content_upload_bytes", DEFAULT_CONTENT_UPLOAD_BYTES
            )
        )
        try:
            size_bytes = await run_in_thread(
                atomic_stream_file,
                file.file,
                destination,
                validate=validate_custom_server_zip,
                max_bytes=max_upload_bytes,
                overwrite=overwrite,
            )
        except FileSizeLimitError as error:
            raise HTTPException(
                status_code=413,
                detail="Uploaded custom install ZIP exceeds the maximum allowed size.",
            ) from error
        except FileExistsError as error:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Custom install ZIP '{safe_filename}' already exists. "
                    "Pass overwrite=true to replace it."
                ),
            ) from error

        detected_version = parse_custom_zip_version(safe_filename)
        logger.info(
            "User '%s' uploaded custom install ZIP '%s' (%d bytes, version '%s').",
            current_user.username,
            safe_filename,
            size_bytes,
            detected_version,
        )
        return CustomZipUploadResponse(
            status="success",
            filename=safe_filename,
            size_bytes=size_bytes,
            detected_version=detected_version,
            message=f"Uploaded custom install ZIP '{safe_filename}'.",
        )
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            await file.close()
        except Exception as cleanup_error:
            if primary is None:
                raise
            primary.add_note(
                f"Upload close also failed: {type(cleanup_error).__name__}"
            )


@router.delete(
    "/api/downloads/custom/{filename}",
    operation_id="delete_custom_zip",
    tags=["Downloads"],
    response_model=BaseApiResponse,
)
async def delete_custom_zip(
    filename: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.DOWNLOADS_DELETE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> BaseApiResponse:
    """Delete a custom Bedrock server installer ZIP from ``paths.downloads/custom``."""
    safe_filename, file_path = await _resolve_existing_custom_zip(app_context, filename)
    try:
        await run_in_thread(file_path.unlink)
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Custom ZIP file not found.",
        ) from error
    except OSError as error:
        log_operation_error(logger, "Custom ZIP delete error: %s", error, error=error)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not delete custom ZIP file.",
        ) from error
    logger.info(
        "User '%s' deleted custom install ZIP '%s'.",
        current_user.username,
        safe_filename,
    )
    return BaseApiResponse(
        status="success",
        message=f"Deleted custom install ZIP '{safe_filename}'.",
    )


@router.put(
    "/api/downloads/prune",
    operation_id="prune_downloads",
    tags=["Downloads"],
    response_model=PruneDownloadCacheResponse,
)
async def put_prune_downloads(
    payload: PruneDownloadsPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.DOWNLOADS_PRUNE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> PruneDownloadCacheResponse:
    """
    Prunes old downloaded server archives from a specified cache subdirectory.
    """
    identity = current_user.username
    logger.info("Download cache cleanup requested by user '%s'.", identity)
    download_cache_base_dir = app_context.settings.get("paths.downloads")
    if not download_cache_base_dir:
        raise BSMError("DOWNLOAD_DIR setting is missing or empty in configuration.")

    try:
        resolved_target = await run_in_thread(
            resolve_contained_path,
            download_cache_base_dir,
            payload.directory,
            reject_symlink=True,
        )
    except BSMError as exc:
        logger.error(
            "API Prune Downloads: Security violation - Invalid directory path '%s'.",
            payload.directory,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid directory path: Path is outside the allowed download cache base directory.",
        ) from exc

    full_download_dir_path = str(resolved_target)

    if not await aiofiles.ospath.isdir(full_download_dir_path):
        logger.warning(
            "API Prune Downloads: Target cache directory not found: %s (from relative: '%s')",
            full_download_dir_path,
            payload.directory,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target cache directory not found.",
        )

    return await misc_api.prune_download_cache(
        request=PruneDownloadCacheRequest(
            download_dir=full_download_dir_path, keep_count=payload.keep
        ),
        app_context=app_context,
    )


@router.post(
    "/api/server/install",
    operation_id="install_server",
    tags=["Server Management"],
    response_model=InstallServerResponse,
)
async def post_install_server(  # noqa: C901
    request: Request,
    payload: InstallServerPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SERVERS_INSTALL]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> InstallServerResponse:
    identity = current_user.username
    logger.info(
        "New server install request from user '%s' for server '%s'.",
        identity,
        payload.server_name,
    )
    from ...utils.server import core_validate_server_name_format, validate_server

    core_validate_server_name_format(payload.server_name)

    server_zip_path = None
    if payload.server_version.upper() == "CUSTOM":
        if not payload.server_zip_path:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="server_zip_path is required for CUSTOM version.",
            )
        if (
            os.path.basename(payload.server_zip_path) != payload.server_zip_path
            or "\\" in payload.server_zip_path
        ):
            raise HTTPException(
                status_code=400,
                detail="Select a ZIP filename from the custom downloads directory.",
            )
        download_dir = app_context.settings.get("paths.downloads")
        if not isinstance(download_dir, str) or not download_dir:
            raise BSMError("DOWNLOAD_DIR setting is missing or empty in configuration.")

        def _resolve_custom_zip(base: str, filename: str) -> tuple[str, str, bool]:
            c_dir = os.path.realpath(os.path.join(base, "custom"))
            candidate = os.path.join(c_dir, filename)
            is_link = os.path.islink(candidate)
            z_path = os.path.realpath(candidate)
            return c_dir, z_path, is_link

        custom_dir, server_zip_path, is_symlink = await run_in_thread(
            _resolve_custom_zip, download_dir, payload.server_zip_path
        )
        if is_symlink:
            raise HTTPException(
                status_code=403,
                detail="File links are not supported.",
            )
        if os.path.commonpath([custom_dir, server_zip_path]) != custom_dir:
            raise HTTPException(
                status_code=400,
                detail="Custom ZIP must be inside the downloads directory.",
            )
        if not await aiofiles.ospath.isfile(server_zip_path):
            raise HTTPException(status_code=404, detail="Custom ZIP file not found.")

    server_exists = await validate_server(payload.server_name, app_context=app_context)

    if not payload.overwrite and server_exists:
        logger.debug(
            "Server '%s' already exists. Confirmation needed.", payload.server_name
        )

        return InstallConfirmationResponse(
            status="confirm_needed",
            message=f"Server '{payload.server_name}' already exists. Overwrite?",
            server_name=payload.server_name,
        )

    if payload.overwrite and server_exists:
        await require_context_permission(
            request, current_user, Permission.SERVERS_DELETE, payload.server_name
        )
        await require_recent_interactive(request, current_user, app_context)
        logger.info(
            "Overwrite flag set for existing server '%s'. Deleting first.",
            payload.server_name,
        )
        await server_api.delete_server_data(
            request=DeleteServerDataRequest(server_name=payload.server_name),
            app_context=app_context,
        )
        logger.debug(
            "Successfully deleted existing server '%s' for overwrite.",
            payload.server_name,
        )

    task_id = await app_context.task_manager.run_task(
        install_api.install_new_server,
        username=current_user.username,
        app_context=app_context,
        request=InstallNewServerRequest(
            server_name=payload.server_name,
            target_version=payload.server_version,
            server_zip_path=server_zip_path,
        ),
    )

    return InstallationAcceptedResponse(
        status="accepted",
        message="Server installation has started.",
        task_id=task_id,
        server_name=payload.server_name,
    )
