"""Supported plugin file access scoped to an owner-specific configuration tree."""

import errno
import json
import os
import shutil
import stat
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from ...backups.kernel.archive import safe_name
from ...credentials.protocols import PluginFileStorage, register_plugin_file_storage
from ...credentials.storage import (
    CREDENTIALS_DIR_NAME,
    atomic_bytes,
    atomic_json,
    fsync_directory,
    private_directory,
)
from ...error import BackupRestoreError, UserInputError
from ..sdk.settings import prune_dropped_fields

RESERVED_PLUGIN_DIRS = frozenset({"public", "shared", "private", "credentials"})
RESERVED_PLUGIN_NAMES = RESERVED_PLUGIN_DIRS
PluginDataPathScope = Literal["private", "public"]
PluginFileScope = Literal["private", "public", "credentials"]
PluginFileFormat = Literal["json", "text", "bytes", "key"]

MAX_KEY_FILE_BYTES = 8192
MAX_KEY_VALUE_LENGTH = 4096


class PluginFileStat(BaseModel):
    """Metadata for a plugin-scoped file without exposing host paths or contents."""

    model_config = ConfigDict(frozen=True)

    path: str
    scope: PluginFileScope
    size: int
    modified_at: datetime


def validate_plugin_identifier(plugin_name: str) -> str:
    """Validate that ``plugin_name`` is a single safe, non-reserved plugin directory name."""
    if not plugin_name or plugin_name in {".", ".."}:
        raise UserInputError("Invalid plugin identifier.")
    try:
        safe_name(plugin_name)
    except BackupRestoreError as err:
        raise UserInputError("Invalid plugin identifier.") from err
    if (
        Path(plugin_name).name != plugin_name
        or plugin_name.lower() in RESERVED_PLUGIN_DIRS
    ):
        raise UserInputError("Invalid plugin identifier.")
    return plugin_name


_validate_plugin_identifier = validate_plugin_identifier


def _resolve_scope_parts(plugin_name: str, scope: str) -> tuple[str, ...]:
    if scope == "public":
        if plugin_name:
            validate_plugin_identifier(plugin_name)
        return ("plugins", "public")
    if scope == "private":
        validated = validate_plugin_identifier(plugin_name)
        return ("plugins", validated)
    if scope == "credentials":
        validated = validate_plugin_identifier(plugin_name)
        return (CREDENTIALS_DIR_NAME, "plugins", validated)
    raise UserInputError("Invalid plugin file scope.")


def reject_symlinks_along(root_path: Path, segments: tuple[str, ...]) -> None:
    """Raise :class:`UserInputError` if ``root_path`` or any joined segment is a symlink."""
    current = root_path
    if current.is_symlink():
        raise UserInputError("Plugin paths must not follow symbolic links.")
    for segment in segments:
        current = current / segment
        if current.is_symlink():
            raise UserInputError("Plugin paths must not follow symbolic links.")


_reject_symlinks_along = reject_symlinks_along


def _ensure_scope_parent_dirs(
    config_dir: str,
    plugin_name: str,
    clean_filename: str,
    *,
    scope: PluginFileScope,
) -> Path:
    scope_parts = _resolve_scope_parts(plugin_name, scope)
    file_parts = PurePosixPath(clean_filename).parts
    parent_segments = (*scope_parts, *file_parts[:-1])
    root_path = Path(config_dir)
    _reject_symlinks_along(root_path, (*scope_parts, *file_parts))

    if scope == "credentials":
        current = root_path
        for segment in parent_segments:
            current = current / segment
            if current.is_symlink():
                raise UserInputError("Plugin paths must not follow symbolic links.")
            private_directory(current)
    else:
        parent = root_path.joinpath(*parent_segments)
        parent.mkdir(parents=True, exist_ok=True)

    target = plugin_path(config_dir, plugin_name, clean_filename, scope=scope)
    if target.is_symlink():
        raise UserInputError("Plugin paths must not follow symbolic links.")
    return target


def _read_regular_bytes(target: Path, *, max_bytes: int | None = None) -> bytes:
    if target.is_symlink():
        raise UserInputError("Plugin paths must not follow symbolic links.")
    if target.is_dir():
        raise IsADirectoryError(f"Plugin path is a directory: {target.name}")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags)
    except OSError as error:
        if error.errno in {errno.ELOOP, getattr(errno, "EMLINK", -1)}:
            raise UserInputError(
                "Plugin paths must not follow symbolic links."
            ) from None
        raise
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if stat.S_ISDIR(st.st_mode):
            raise IsADirectoryError(f"Plugin path is a directory: {target.name}")
        if not stat.S_ISREG(st.st_mode):
            raise UserInputError("Plugin file must be a regular file.")
        if max_bytes is not None:
            data = stream.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise UserInputError(
                    f"Plugin file exceeds maximum allowed size of {max_bytes} bytes."
                )
            return data
        return stream.read()


def _parse_key_bytes(raw: bytes) -> str:
    if len(raw) > MAX_KEY_FILE_BYTES:
        raise UserInputError("Key plugin file exceeds maximum allowed size.")
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise UserInputError("Key plugin file must be valid UTF-8 text.") from error
    text = decoded.rstrip("\r\n")
    if (
        not 1 <= len(text) <= MAX_KEY_VALUE_LENGTH
        or "\n" in text
        or "\r" in text
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in text)
    ):
        raise UserInputError(
            "Key plugin file must contain a single-line printable UTF-8 secret."
        )
    return text


def _encode_key_value(value: Any) -> bytes:
    if not isinstance(value, str):
        raise UserInputError("Key plugin files require a string value.")
    if (
        not 1 <= len(value) <= MAX_KEY_VALUE_LENGTH
        or "\n" in value
        or "\r" in value
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise UserInputError(
            "Key plugin files require a non-empty single-line printable string."
        )
    encoded = f"{value}\n".encode("utf-8")
    if len(encoded) > MAX_KEY_FILE_BYTES:
        raise UserInputError(
            f"Key plugin file exceeds maximum allowed size of {MAX_KEY_FILE_BYTES} bytes."
        )
    return encoded


def plugin_path(
    config_dir: str,
    plugin_name: str,
    filename: str = "",
    *,
    scope: PluginFileScope = "private",
) -> Path:
    """Resolve and validate a path inside a plugin's scoped directory tree.

    Rejects path traversal, reserved plugin identifiers, and symbolic links
    anywhere from ``config_dir`` down to the resolved target.
    """
    scope_parts = _resolve_scope_parts(plugin_name, scope)
    clean_name = safe_name(filename) if filename else ""
    file_parts = PurePosixPath(clean_name).parts if clean_name else ()

    root_path = Path(config_dir)
    _reject_symlinks_along(root_path, (*scope_parts, *file_parts))

    base = root_path.joinpath(*scope_parts)
    if scope == "private":
        plugins_root = root_path / "plugins"
        legacy_base = root_path / "config" / "plugins" / plugin_name
        if legacy_base.exists() and not legacy_base.is_symlink() and not base.exists():
            plugins_root.mkdir(parents=True, exist_ok=True)
            try:
                os.replace(legacy_base, base)
            except OSError:
                pass

    target = base / clean_name if clean_name else base
    root = root_path.resolve()
    expected = root.joinpath(*scope_parts)
    if clean_name:
        expected = expected / clean_name
    if target.resolve() != expected:
        raise UserInputError("Plugin paths must not follow symbolic links.")
    return target


def read_plugin_json(
    config_dir: str,
    plugin_name: str,
    filename: str,
    *,
    scope: PluginFileScope = "private",
) -> Any:
    """Read and parse a JSON file from the selected plugin storage scope."""
    if not filename:
        raise UserInputError("Filename is required.")
    target = plugin_path(config_dir, plugin_name, filename, scope=scope)
    return json.loads(_read_regular_bytes(target))


def write_plugin_json(
    config_dir: str,
    plugin_name: str,
    filename: str,
    value: Any,
    *,
    scope: PluginFileScope = "private",
) -> None:
    """Atomically write a JSON file into the selected plugin storage scope."""
    if not filename:
        raise UserInputError("Filename is required.")
    clean_name = safe_name(filename)
    target = _ensure_scope_parent_dirs(config_dir, plugin_name, clean_name, scope=scope)
    atomic_json(target, value)


def read_plugin_content(
    config_dir: str,
    plugin_name: str,
    filename: str,
    *,
    scope: PluginFileScope = "private",
    format: PluginFileFormat = "json",
) -> Any:
    """Read and decode a file from the selected plugin storage scope."""
    if not filename:
        raise UserInputError("Filename is required.")
    target = plugin_path(config_dir, plugin_name, filename, scope=scope)
    if format == "json":
        return json.loads(_read_regular_bytes(target))
    if format == "text":
        return _read_regular_bytes(target).decode("utf-8")
    if format == "bytes":
        return _read_regular_bytes(target)
    if format == "key":
        return _parse_key_bytes(
            _read_regular_bytes(target, max_bytes=MAX_KEY_FILE_BYTES)
        )
    raise UserInputError("Invalid plugin file format.")


def write_plugin_content(
    config_dir: str,
    plugin_name: str,
    filename: str,
    value: Any,
    *,
    scope: PluginFileScope = "private",
    format: PluginFileFormat = "json",
) -> None:
    """Atomically write a file into the selected plugin storage scope."""
    if not filename:
        raise UserInputError("Filename is required.")
    if format == "json":
        write_plugin_json(config_dir, plugin_name, filename, value, scope=scope)
        return
    if format == "text":
        if not isinstance(value, str):
            raise UserInputError("Text plugin files require a string value.")
        payload = value.encode("utf-8")
    elif format == "bytes":
        if not isinstance(value, (bytes, bytearray)):
            raise UserInputError("Binary plugin files require bytes.")
        payload = bytes(value)
    elif format == "key":
        payload = _encode_key_value(value)
    else:
        raise UserInputError("Invalid plugin file format.")

    clean_name = safe_name(filename)
    target = _ensure_scope_parent_dirs(config_dir, plugin_name, clean_name, scope=scope)
    atomic_bytes(target, payload)


def delete_plugin_file(
    config_dir: str,
    plugin_name: str,
    filename: str,
    *,
    scope: PluginFileScope = "private",
    missing_ok: bool = False,
) -> bool:
    """Delete a regular file from the selected plugin storage scope.

    :returns: ``True`` if the file was deleted, or ``False`` if it was missing
        and ``missing_ok`` is ``True``.
    :raises FileNotFoundError: If the file does not exist and ``missing_ok`` is ``False``.
    :raises IsADirectoryError: If ``filename`` refers to a directory.
    """
    if not filename:
        raise UserInputError("Filename is required.")
    target = plugin_path(config_dir, plugin_name, filename, scope=scope)
    if target.is_symlink():
        raise UserInputError("Plugin paths must not follow symbolic links.")
    if not target.exists():
        if missing_ok:
            return False
        raise FileNotFoundError(f"Plugin file not found: {filename}")
    if target.is_dir():
        raise IsADirectoryError(f"Cannot delete directory as a plugin file: {filename}")
    target.unlink()
    fsync_directory(target.parent)
    return True


def list_plugin_files(
    config_dir: str,
    plugin_name: str,
    prefix: str = "",
    *,
    scope: PluginFileScope = "private",
    recursive: bool = True,
) -> list[str]:
    """List regular files in the selected plugin storage scope as sorted relative POSIX paths.

    Returns an empty list without creating directories if the scope root or
    optional ``prefix`` directory does not exist. Skips symlinks and atomic
    temporary staging files.
    """
    base = plugin_path(config_dir, plugin_name, "", scope=scope)
    search_root = (
        plugin_path(config_dir, plugin_name, prefix, scope=scope) if prefix else base
    )
    if not search_root.exists():
        return []
    if not search_root.is_dir():
        raise NotADirectoryError(f"Plugin path is not a directory: {prefix}")

    results: list[str] = []
    if recursive:
        for root, dirs, files in os.walk(search_root, followlinks=False):
            root_dir = Path(root)
            dirs[:] = [d for d in dirs if not (root_dir / d).is_symlink()]
            for entry_name in files:
                if entry_name.startswith(".bsm-"):
                    continue
                candidate = root_dir / entry_name
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                results.append(candidate.relative_to(base).as_posix())
    else:
        for candidate in search_root.iterdir():
            if candidate.name.startswith(".bsm-"):
                continue
            if candidate.is_symlink() or not candidate.is_file():
                continue
            results.append(candidate.relative_to(base).as_posix())

    results.sort()
    return results


def plugin_file_exists(
    config_dir: str,
    plugin_name: str,
    filename: str,
    *,
    scope: PluginFileScope = "private",
) -> bool:
    """Return whether a regular non-symlink file exists in the selected plugin scope."""
    if not filename:
        raise UserInputError("Filename is required.")
    target = plugin_path(config_dir, plugin_name, filename, scope=scope)
    if target.is_symlink():
        raise UserInputError("Plugin paths must not follow symbolic links.")
    return target.is_file()


def stat_plugin_file(
    config_dir: str,
    plugin_name: str,
    filename: str,
    *,
    scope: PluginFileScope = "private",
) -> PluginFileStat:
    """Return metadata for a regular file in the selected plugin scope without reading its contents."""
    if not filename:
        raise UserInputError("Filename is required.")
    clean_name = safe_name(filename)
    target = plugin_path(config_dir, plugin_name, clean_name, scope=scope)
    if target.is_symlink():
        raise UserInputError("Plugin paths must not follow symbolic links.")
    st = os.lstat(target)
    if stat.S_ISLNK(st.st_mode):
        raise UserInputError("Plugin paths must not follow symbolic links.")
    if stat.S_ISDIR(st.st_mode):
        raise IsADirectoryError(f"Plugin path is a directory: {filename}")
    if not stat.S_ISREG(st.st_mode):
        raise UserInputError("Plugin file must be a regular file.")
    return PluginFileStat(
        path=clean_name,
        scope=scope,
        size=st.st_size,
        modified_at=datetime.fromtimestamp(st.st_mtime, tz=timezone.utc),
    )


def purge_plugin_credentials(config_dir: str, plugin_name: str) -> bool:
    """Explicitly remove a plugin's isolated credentials directory without touching core credentials.

    :returns: ``True`` if the plugin's credentials directory existed and was removed,
        ``False`` if it did not exist.
    """
    creds_dir = plugin_path(config_dir, plugin_name, "", scope="credentials")
    if not creds_dir.exists():
        return False
    if not creds_dir.is_dir():
        raise UserInputError("Plugin credential namespace is not a directory.")
    for root, dirs, files in os.walk(creds_dir, followlinks=False):
        root_dir = Path(root)
        for name in dirs + files:
            if (root_dir / name).is_symlink():
                raise UserInputError("Plugin paths must not follow symbolic links.")
    shutil.rmtree(creds_dir)
    fsync_directory(creds_dir.parent)
    return True


def _register_credentials_file_storage() -> None:

    register_plugin_file_storage(
        PluginFileStorage(
            read_content=read_plugin_content,
            stat_file=stat_plugin_file,
            write_content=write_plugin_content,
            delete_file=delete_plugin_file,
            prune_dropped_fields=prune_dropped_fields,
        )
    )


_register_credentials_file_storage()
