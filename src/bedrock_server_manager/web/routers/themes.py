"""FastAPI router for listing, uploading, and deleting custom Web UI themes."""

import asyncio
import logging
import os
import re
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
from ...core.files import (
    _WINDOWS_RESERVED_NAMES,
    FileSizeLimitError,
    atomic_stream_file,
    resolve_contained_path,
)
from ...error import DependencyUnavailableError, UserInputError
from ...logging import log_operation_error
from ...state.updates import AccountPatch
from ...utils.threads import run_in_thread
from ..access_metadata import describe_access
from ..access_policy import Permission
from ..deps import get_app_context
from ..deps.auth import require_permissions
from ..middleware.upload_limit import DEFAULT_THEME_UPLOAD_BYTES
from ..schemas import (
    BaseApiResponse,
    ThemeListResponse,
    ThemeUploadResponse,
    UserResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Appearance"])

STANDARD_THEMES = (
    "default",
    "light",
    "gradient",
    "black",
    "red",
    "green",
    "blue",
    "yellow",
    "pink",
)
_STANDARD_THEMES_LOWER = frozenset(name.lower() for name in STANDARD_THEMES)
THEME_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_FORBIDDEN_MARKUP_PATTERN = re.compile(
    r"<\s*(?:script|!doctype|html|svg)\b", re.IGNORECASE
)


def _get_themes_dir(app_context: AppContext) -> Path:
    """Return the configured global themes directory path."""
    themes_dir_val = app_context.settings.get("paths.themes")
    if not isinstance(themes_dir_val, str) or not themes_dir_val.strip():
        raise DependencyUnavailableError("Themes directory is not configured.")
    return Path(themes_dir_val)


def _validate_theme_stem(stem: str) -> str:
    """Validate a custom theme identifier and reject built-in or unsafe names."""
    if not stem or THEME_NAME_PATTERN.fullmatch(stem) is None:
        raise UserInputError(
            f"Invalid theme name '{stem}'. Theme name must be 1-64 characters using letters, numbers, hyphens, or underscores."
        )
    if stem.lower() in _WINDOWS_RESERVED_NAMES:
        raise UserInputError(f"Theme name '{stem}' is reserved and cannot be used.")
    if stem.lower() in _STANDARD_THEMES_LOWER:
        raise UserInputError(
            f"Theme name '{stem}' conflicts with a built-in theme and cannot be overwritten."
        )
    return stem


def normalize_theme_filename(filename: str | None) -> tuple[str, str]:
    """Validate and normalize an uploaded theme filename into ``(theme_name, filename)``."""
    if not filename:
        raise UserInputError("Upload filename is required.")
    safe_name = Path(filename.replace("\\", "/")).name
    if not safe_name.lower().endswith(".css"):
        raise UserInputError("Theme upload must be a .css file.")
    stem = _validate_theme_stem(safe_name[:-4])
    return stem, f"{stem}.css"


def validate_theme_css(path: Path) -> None:
    """Validate that an uploaded file is non-empty UTF-8 CSS with balanced braces."""
    raw = path.read_bytes()
    if not raw:
        raise UserInputError("Theme CSS file cannot be empty.")
    if b"\x00" in raw:
        raise UserInputError("Theme CSS file must be plain text without binary data.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise UserInputError("Theme CSS file must be valid UTF-8 text.") from error
    if not text.strip():
        raise UserInputError("Theme CSS file cannot be empty.")
    if _FORBIDDEN_MARKUP_PATTERN.search(text):
        raise UserInputError("Theme CSS file must not contain HTML or script markup.")

    # Strip block comments and string literals before checking brace balance.
    length = len(text)
    index = 0
    depth = 0
    has_block = False
    has_colon = False
    while index < length:
        ch = text[index]
        if ch == "/" and index + 1 < length and text[index + 1] == "*":
            end = text.find("*/", index + 2)
            if end == -1:
                raise UserInputError("Theme CSS contains an unclosed comment.")
            index = end + 2
            continue
        if ch in {'"', "'"}:
            quote = ch
            index += 1
            closed = False
            while index < length:
                cur = text[index]
                if cur == "\\":
                    index += 2
                    continue
                if cur == quote:
                    closed = True
                    index += 1
                    break
                if cur == "\n":
                    break
                index += 1
            if not closed:
                raise UserInputError("Theme CSS contains an unclosed string literal.")
            continue
        if ch == "{":
            depth += 1
            has_block = True
        elif ch == "}":
            depth -= 1
            if depth < 0:
                raise UserInputError("Theme CSS contains unmatched closing braces.")
        elif ch == ":" and depth > 0:
            has_colon = True
        index += 1

    if depth != 0:
        raise UserInputError("Theme CSS contains unclosed braces.")
    if not has_block or not has_colon:
        raise UserInputError(
            "Theme CSS must contain at least one valid CSS rule declaration."
        )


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
        require_permissions, scopes=[Permission.SETTINGS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ThemeUploadResponse:
    """Upload and validate a custom CSS theme into the global themes directory."""
    primary: BaseException | None = None
    try:
        theme_name, safe_filename = normalize_theme_filename(file.filename)
        themes_dir = _get_themes_dir(app_context)

        def _prepare_destination() -> Path:
            themes_dir.mkdir(parents=True, exist_ok=True)
            resolved = resolve_contained_path(
                themes_dir,
                safe_filename,
                single_segment=True,
                reject_symlink=True,
            )
            if not overwrite and resolved.exists():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Custom theme '{theme_name}' already exists. "
                        "Pass overwrite=true to replace it."
                    ),
                )
            return resolved

        destination = await run_in_thread(_prepare_destination)
        max_upload_bytes = int(
            app_context.settings.get(
                "web.max_theme_upload_bytes", DEFAULT_THEME_UPLOAD_BYTES
            )
        )
        try:
            size_bytes = await run_in_thread(
                atomic_stream_file,
                file.file,
                destination,
                validate=validate_theme_css,
                max_bytes=max_upload_bytes,
                overwrite=overwrite,
            )
        except FileSizeLimitError as error:
            raise HTTPException(
                status_code=413,
                detail="Uploaded theme file exceeds the maximum allowed size.",
            ) from error
        except FileExistsError as error:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Custom theme '{theme_name}' already exists. "
                    "Pass overwrite=true to replace it."
                ),
            ) from error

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
        require_permissions, scopes=[Permission.SETTINGS_MANAGE]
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

    target = await run_in_thread(_resolve_existing)
    try:
        await asyncio.to_thread(target.unlink)
        async with app_context.storage.write_lock:
            async with app_context.storage.transaction() as session:
                await app_context.storage.plugin_source_repo.delete_installation(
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
