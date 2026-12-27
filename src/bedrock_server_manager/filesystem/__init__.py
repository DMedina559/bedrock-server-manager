"""Reusable filesystem containment, streaming, archive, and transaction primitives."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .operations import (
        DEFAULT_CONTENT_UPLOAD_BYTES,
        DEFAULT_PLUGIN_UPLOAD_BYTES,
        DEFAULT_THEME_UPLOAD_BYTES,
        MAX_ARCHIVE_ENTRIES,
        MAX_ARCHIVE_UNCOMPRESSED_BYTES,
        FileSizeLimitError,
        FileTransaction,
        atomic_directory_archive,
        atomic_stream_file,
        atomic_world_archive,
        extract_archive,
        file_transaction,
        resolve_contained_path,
        validate_archive,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "DEFAULT_CONTENT_UPLOAD_BYTES": (".operations", "DEFAULT_CONTENT_UPLOAD_BYTES"),
    "DEFAULT_PLUGIN_UPLOAD_BYTES": (".operations", "DEFAULT_PLUGIN_UPLOAD_BYTES"),
    "DEFAULT_THEME_UPLOAD_BYTES": (".operations", "DEFAULT_THEME_UPLOAD_BYTES"),
    "FileSizeLimitError": (".operations", "FileSizeLimitError"),
    "FileTransaction": (".operations", "FileTransaction"),
    "MAX_ARCHIVE_ENTRIES": (".operations", "MAX_ARCHIVE_ENTRIES"),
    "MAX_ARCHIVE_UNCOMPRESSED_BYTES": (".operations", "MAX_ARCHIVE_UNCOMPRESSED_BYTES"),
    "atomic_directory_archive": (".operations", "atomic_directory_archive"),
    "atomic_stream_file": (".operations", "atomic_stream_file"),
    "atomic_world_archive": (".operations", "atomic_world_archive"),
    "extract_archive": (".operations", "extract_archive"),
    "file_transaction": (".operations", "file_transaction"),
    "resolve_contained_path": (".operations", "resolve_contained_path"),
    "validate_archive": (".operations", "validate_archive"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "DEFAULT_CONTENT_UPLOAD_BYTES",
    "DEFAULT_PLUGIN_UPLOAD_BYTES",
    "DEFAULT_THEME_UPLOAD_BYTES",
    "FileSizeLimitError",
    "FileTransaction",
    "MAX_ARCHIVE_ENTRIES",
    "MAX_ARCHIVE_UNCOMPRESSED_BYTES",
    "atomic_directory_archive",
    "atomic_stream_file",
    "atomic_world_archive",
    "extract_archive",
    "file_transaction",
    "resolve_contained_path",
    "validate_archive",
]
