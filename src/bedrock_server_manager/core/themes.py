"""Domain helpers for validating, listing, and installing custom CSS themes."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, BinaryIO

from ..error import DependencyUnavailableError, UserInputError
from ..filesystem.operations import (
    _WINDOWS_RESERVED_NAMES,
    atomic_stream_file,
    resolve_contained_path,
)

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


def get_themes_dir(settings: Any) -> Path:
    """Return the configured global themes directory path."""
    themes_dir_val = settings.get("paths.themes")
    if not isinstance(themes_dir_val, str) or not themes_dir_val.strip():
        raise DependencyUnavailableError("Themes directory is not configured.")
    return Path(themes_dir_val)


def validate_theme_stem(stem: str) -> str:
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
    stem = validate_theme_stem(safe_name[:-4])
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


def list_installed_custom_themes(themes_dir: Path | str | None) -> set[str]:
    """Return the set of installed custom theme stems in ``themes_dir``, ignoring symlinks."""
    if not themes_dir:
        return set()
    root = Path(themes_dir)
    if not root.is_dir() or root.is_symlink():
        return set()
    installed: set[str] = set()
    for entry in root.iterdir():
        if (
            not entry.is_symlink()
            and entry.is_file()
            and entry.suffix.lower() == ".css"
        ):
            installed.add(entry.stem)
    return installed


def install_theme_stream(
    themes_dir: Path,
    source: BinaryIO,
    filename: str | None,
    *,
    overwrite: bool = False,
    max_bytes: int | None = None,
) -> tuple[str, str, int]:
    """Validate and atomically install a CSS theme stream into ``themes_dir``."""
    theme_name, safe_filename = normalize_theme_filename(filename)
    themes_dir.mkdir(parents=True, exist_ok=True)
    dest = resolve_contained_path(
        themes_dir,
        safe_filename,
        single_segment=True,
        reject_symlink=True,
    )
    folded = theme_name.casefold()
    for existing in themes_dir.iterdir():
        if existing.suffix.lower() != ".css" or existing.is_symlink():
            continue
        if existing.stem != theme_name and existing.stem.casefold() == folded:
            raise UserInputError(
                f"Theme '{theme_name}' collides case-insensitively with existing theme '{existing.stem}'."
            )
    if not overwrite and dest.exists():
        raise FileExistsError(
            f"Custom theme '{theme_name}' already exists. "
            "Pass overwrite=true to replace it."
        )
    size_bytes = atomic_stream_file(
        source,
        dest,
        validate=validate_theme_css,
        max_bytes=max_bytes,
        overwrite=overwrite,
    )
    return theme_name, safe_filename, size_bytes
