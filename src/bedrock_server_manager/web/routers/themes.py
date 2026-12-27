"""FastAPI router for listing, uploading, and deleting custom Web UI themes."""

import asyncio
import logging
import os
from pathlib import Path

import aiofiles.ospath
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Security,
    UploadFile,
    status,
)

from ...context import AppContext
from ...core.themes import (
    STANDARD_THEMES,
    THEME_NAME_PATTERN,
    install_theme_stream,
    normalize_theme_filename,
    validate_theme_css,
)
from ...core.themes import get_themes_dir as _get_themes_dir_from_settings
from ...core.themes import validate_theme_stem as _validate_theme_stem
from ...filesystem.operations import (
    DEFAULT_THEME_UPLOAD_BYTES,
    FileSizeLimitError,
    resolve_contained_path,
)

__all__ = [
    "STANDARD_THEMES",
    "THEME_NAME_PATTERN",
    "normalize_theme_filename",
    "router",
    "validate_theme_css",
]
from ...error import UserInputError
from ...foundation.concurrency import run_in_thread
from ...logging import log_operation_error
from ...state.updates import AccountPatch
from ..deps import get_app_context
from ..deps.auth import require_permissions
from ..schemas import (
    BaseApiResponse,
    ThemeListResponse,
    ThemeUploadResponse,
    UserResponse,
)
from ..security.access_metadata import describe_access
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Appearance"])


def _get_themes_dir(app_context: AppContext) -> Path:
    """Return the configured global themes directory path."""
    return _get_themes_dir_from_settings(app_context.settings)


@router.get(
    "/api/themes",
    operation_id="list_themes",
    response_model=ThemeListResponse,
)
@describe_access("public", authentication="none", additional_checks=[])
async def get_themes(
    app_context: AppContext = Depends(get_app_context),
) -> ThemeListResponse:
    """Return a list of available themes (standard and custom)."""
    themes = set(STANDARD_THEMES)
    themes_path = app_context.settings.get("paths.themes")

    if themes_path and await aiofiles.ospath.isdir(themes_path):

        def _list_themes() -> list[str]:
            return os.listdir(themes_path)

        filenames = await asyncio.to_thread(_list_themes)
        for filename in filenames:
            if filename.endswith(".css"):
                themes.add(filename[:-4])

    sorted_themes = sorted(themes)
    if "default" in sorted_themes:
        sorted_themes.remove("default")
        sorted_themes.insert(0, "default")

    return ThemeListResponse(status="success", themes=sorted_themes)


@router.post(
    "/api/themes/upload",
    operation_id="upload_theme",
    response_model=ThemeUploadResponse,
)
async def post_upload_theme(
    file: UploadFile = File(..., json_schema_extra={"format": "binary"}),
    overwrite: bool = Query(
        default=False,
        description="Overwrite an existing custom theme with the same name.",
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.THEMES_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ThemeUploadResponse:
    """Upload and validate a custom CSS theme into the global themes directory."""
    primary: BaseException | None = None
    try:
        themes_dir = _get_themes_dir(app_context)
        max_upload_bytes = int(
            app_context.settings.get(
                "web.max_theme_upload_bytes", DEFAULT_THEME_UPLOAD_BYTES
            )
        )
        async with app_context.marketplace.theme_lock:
            try:
                theme_name, safe_filename, size_bytes = await run_in_thread(
                    install_theme_stream,
                    themes_dir,
                    file.file,
                    file.filename,
                    overwrite=overwrite,
                    max_bytes=max_upload_bytes,
                )
            except FileSizeLimitError as error:
                raise HTTPException(
                    status_code=413,
                    detail="Uploaded theme file exceeds the maximum allowed size.",
                ) from error
            except FileExistsError as error:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=str(error),
                ) from error

            # Manual uploads supersede any previous marketplace provenance for this theme.
            async with app_context.storage.write_lock:
                async with app_context.storage.transaction() as session:
                    await app_context.storage.marketplace_repo.delete_installation(
                        session, f"theme:{theme_name}"
                    )

        logger.info(
            "User '%s' uploaded custom theme '%s' (%d bytes).",
            current_user.username,
            theme_name,
            size_bytes,
        )
        return ThemeUploadResponse(
            status="success",
            theme_name=theme_name,
            filename=safe_filename,
            size_bytes=size_bytes,
            url=f"/themes/{safe_filename}",
            message=f"Uploaded custom theme '{theme_name}'.",
        )
    except UserInputError as error:
        logger.warning(
            "Rejected theme upload '%s' from user '%s': %s",
            file.filename,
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


@router.delete(
    "/api/themes/{theme_name}",
    operation_id="delete_theme",
    response_model=BaseApiResponse,
)
async def delete_theme(
    theme_name: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.THEMES_DELETE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> BaseApiResponse:
    """Delete a custom CSS theme from the global themes directory."""
    validated_name = _validate_theme_stem(theme_name)
    safe_filename = f"{validated_name}.css"
    themes_dir = _get_themes_dir(app_context)

    def _resolve_existing() -> Path:
        if not themes_dir.is_dir():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Custom theme '{validated_name}' not found.",
            )
        resolved = resolve_contained_path(
            themes_dir,
            safe_filename,
            single_segment=True,
            reject_symlink=True,
        )
        if not resolved.exists() or not resolved.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Custom theme '{validated_name}' not found.",
            )
        return resolved

    async with app_context.marketplace.theme_lock:
        target = await run_in_thread(_resolve_existing)
        try:
            await asyncio.to_thread(target.unlink)
            async with app_context.storage.write_lock:
                async with app_context.storage.transaction() as session:
                    await app_context.storage.marketplace_repo.delete_installation(
                        session, f"theme:{validated_name}"
                    )
        except OSError as error:
            log_operation_error(logger, "Theme delete error: %s", error, error=error)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not delete custom theme.",
            ) from error

    # Reset any users who currently have this theme selected back to 'default'.
    affected_users = [
        u.username
        for u in list(app_context.state.users.users.values())
        if u.theme == validated_name
    ]
    for username in affected_users:
        try:
            await app_context.user_service.update_account(
                action="theme",
                username=username,
                values=AccountPatch(theme="default"),
                actor_id=current_user.id,
            )
        except Exception as error:
            logger.warning(
                "Failed to reset deleted theme '%s' for user '%s': %s",
                validated_name,
                username,
                error,
            )

    logger.info(
        "User '%s' deleted custom theme '%s'.",
        current_user.username,
        validated_name,
    )
    return BaseApiResponse(
        status="success",
        message=f"Deleted custom theme '{validated_name}'.",
    )
