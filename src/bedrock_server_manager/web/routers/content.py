"""FastAPI router for uploading, downloading, and deleting content templates (.mcworld, .mcpack, .mcaddon)."""

import asyncio
import logging
import os
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, Depends, File, HTTPException, Security, UploadFile
from fastapi.responses import FileResponse

from ...api import addon as addon_api
from ...api import application as app_api
from ...context import AppContext
from ...error import DependencyUnavailableError, UserInputError
from ...filesystem.operations import (
    _WINDOWS_RESERVED_NAMES,
    FileSizeLimitError,
    atomic_stream_file,
    validate_archive,
)
from ...foundation.concurrency import run_in_thread
from ...logging import log_operation_error
from ...models import (
    ContentCategory,
    ListAvailableAddonsRequest,
    ListAvailableWorldsRequest,
)
from ..deps import get_app_context
from ..deps.auth import require_permissions
from ..schemas import BaseApiResponse, ContentUploadResponse, UserResponse
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Content Management"])

ALLOWED_EXTENSIONS = {".mcworld", ".mcpack", ".mcaddon"}
SAFE_FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9._\- ()\[\]+',&~]+$")


def _is_safe_content_filename(filename: str) -> bool:
    """Return True if ``filename`` is safe for cross-platform content storage."""
    if (
        not filename
        or len(filename) > 255
        or ".." in filename
        or filename.startswith(".")
        or filename.endswith((" ", "."))
        or SAFE_FILENAME_PATTERN.fullmatch(filename) is None
    ):
        return False
    stem = filename.split(".", 1)[0].rstrip(" ").lower()
    return stem not in _WINDOWS_RESERVED_NAMES


def validate_upload(path: Path) -> None:
    """Validate that an uploaded content file is a safe ZIP archive."""
    try:
        with ZipFile(path) as archive:
            validate_archive(archive)
    except BadZipFile as error:
        reason = str(error).strip()
        logger.warning(
            "Content archive validation failed: %s", reason or type(error).__name__
        )
        detail = (
            f"Upload must contain a valid Minecraft archive ({reason})."
            if reason and reason != "File is not a zip file"
            else "Upload must contain a valid Minecraft archive."
        )
        raise UserInputError(detail) from error


async def resolve_content_file(
    app_context: AppContext,
    category: ContentCategory,
    filename: str,
) -> Path:
    if not _is_safe_content_filename(filename):
        raise HTTPException(status_code=400, detail="Invalid filename.")

    if category == "worlds":
        listing_files = (
            await app_api.list_available_worlds(
                request=ListAvailableWorldsRequest(), app_context=app_context
            )
        ).files
    elif category == "addons":
        listing_files = (
            await addon_api.list_available_addons(
                request=ListAvailableAddonsRequest(), app_context=app_context
            )
        ).files
    else:
        raise HTTPException(status_code=400, detail="Invalid content category.")

    matched = next(
        (Path(path) for path in listing_files if os.path.basename(path) == filename),
        None,
    )
    if matched is None:
        raise HTTPException(status_code=404, detail="Content file not found.")

    base_path = await asyncio.to_thread(matched.parent.resolve)

    def _check_path() -> Path:
        if not base_path.exists():
            raise HTTPException(status_code=404, detail="Content directory not found.")
        candidate = base_path / filename
        if candidate.is_symlink():
            raise HTTPException(status_code=403, detail="File links are not supported.")
        resolved_file = candidate.resolve()
        try:
            resolved_file.relative_to(base_path)
        except ValueError as err:
            raise HTTPException(
                status_code=403, detail="Access denied: Path traversal detected."
            ) from err
        if not resolved_file.exists() or not resolved_file.is_file():
            raise HTTPException(status_code=404, detail="Content file not found.")
        return resolved_file

    return await asyncio.to_thread(_check_path)


@router.post(
    "/content/upload",
    operation_id="upload_content_file",
    response_model=ContentUploadResponse,
)
async def upload_content_file(
    file: UploadFile = File(..., json_schema_extra={"format": "binary"}),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CONTENT_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ContentUploadResponse:
    """Upload a ``.mcworld``, ``.mcpack``, or ``.mcaddon`` template file to the content library."""
    filename = file.filename
    destination: Path | None = None
    primary: BaseException | None = None
    try:
        if not filename:
            raise UserInputError("Upload filename is required.")
        safe_filename = Path(filename.replace("\\", "/")).name
        if not _is_safe_content_filename(safe_filename):
            raise UserInputError("Upload filename is invalid or too long.")
        extension = Path(safe_filename).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            raise UserInputError(
                "Upload must be a .mcworld, .mcpack, or .mcaddon file."
            )
        category: ContentCategory = "worlds" if extension == ".mcworld" else "addons"
        content_dir_val = app_context.settings.get("paths.content")
        if not isinstance(content_dir_val, str) or not content_dir_val:
            raise DependencyUnavailableError("Content directory is not configured.")
        destination = Path(content_dir_val) / category / safe_filename
        max_upload_bytes = int(
            app_context.settings.get(
                "web.max_content_upload_bytes", 4 * 1024 * 1024 * 1024
            )
        )
        try:
            await run_in_thread(
                atomic_stream_file,
                file.file,
                destination,
                validate=validate_upload,
                max_bytes=max_upload_bytes,
            )
        except FileSizeLimitError as error:
            raise HTTPException(
                status_code=413,
                detail="Uploaded content file exceeds the maximum allowed size.",
            ) from error
        logger.info(
            "User '%s' uploaded content '%s' to %s.",
            current_user.username,
            safe_filename,
            category,
        )
        return ContentUploadResponse(
            filename=safe_filename,
            category=category,
            destination=f"{category}/{safe_filename}",
            message=f"Uploaded '{safe_filename}' to {category}.",
        )
    except UserInputError as error:
        logger.warning(
            "Rejected content upload '%s' from user '%s': %s",
            filename,
            current_user.username,
            error,
        )
        primary = error
        raise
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


@router.get(
    "/content/{category}/{filename}/download",
    operation_id="download_content_file",
    response_class=FileResponse,
    responses={
        200: {
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                }
            }
        }
    },
)
async def download_content_file(
    category: ContentCategory,
    filename: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CONTENT_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> FileResponse:
    """Download a world or addon archive from the content library."""
    file_path = await resolve_content_file(app_context, category, filename)
    return FileResponse(
        path=file_path,
        filename=filename,
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store"},
    )


@router.delete(
    "/content/{category}/{filename}",
    operation_id="delete_content_file",
    response_model=BaseApiResponse,
)
async def delete_content_file(
    category: ContentCategory,
    filename: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.CONTENT_DELETE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> BaseApiResponse:
    """Delete a world or addon archive from the content library."""
    file_path = await resolve_content_file(app_context, category, filename)
    try:
        await asyncio.to_thread(file_path.unlink)
    except OSError as error:
        log_operation_error(logger, "Content delete error: %s", error, error=error)
        raise HTTPException(
            status_code=500, detail="Could not delete content file."
        ) from error
    logger.info(
        "User '%s' deleted content '%s' from %s.",
        current_user.username,
        filename,
        category,
    )
    return BaseApiResponse(
        status="success",
        message=f"Deleted '{filename}' from {category}.",
    )
