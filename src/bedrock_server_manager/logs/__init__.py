"""Dedicated log file discovery, parsing, filtering, and bounded reading subsystem."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .inventory import (
        LogFileMeta,
        is_rotated_log_filename,
        is_valid_log_filename,
        list_app_log_files,
        list_server_log_files,
        resolve_log_file,
    )
    from .parser import (
        ParsedLogEntry,
        StructuredLogResult,
        parse_application_log_text,
        parse_server_log_text,
        query_application_log,
        query_server_log,
    )
    from .reader import (
        BytePage,
        RawSearchMatch,
        RawSearchResult,
        compute_file_id,
        read_byte_page,
        search_raw_log_lines,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "BytePage": (".reader", "BytePage"),
    "LogFileMeta": (".inventory", "LogFileMeta"),
    "ParsedLogEntry": (".parser", "ParsedLogEntry"),
    "RawSearchMatch": (".reader", "RawSearchMatch"),
    "RawSearchResult": (".reader", "RawSearchResult"),
    "StructuredLogResult": (".parser", "StructuredLogResult"),
    "compute_file_id": (".reader", "compute_file_id"),
    "is_rotated_log_filename": (".inventory", "is_rotated_log_filename"),
    "is_valid_log_filename": (".inventory", "is_valid_log_filename"),
    "list_app_log_files": (".inventory", "list_app_log_files"),
    "list_server_log_files": (".inventory", "list_server_log_files"),
    "parse_application_log_text": (".parser", "parse_application_log_text"),
    "parse_server_log_text": (".parser", "parse_server_log_text"),
    "query_application_log": (".parser", "query_application_log"),
    "query_server_log": (".parser", "query_server_log"),
    "read_byte_page": (".reader", "read_byte_page"),
    "resolve_log_file": (".inventory", "resolve_log_file"),
    "search_raw_log_lines": (".reader", "search_raw_log_lines"),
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
    "BytePage",
    "LogFileMeta",
    "ParsedLogEntry",
    "RawSearchMatch",
    "RawSearchResult",
    "StructuredLogResult",
    "compute_file_id",
    "is_rotated_log_filename",
    "is_valid_log_filename",
    "list_app_log_files",
    "list_server_log_files",
    "parse_application_log_text",
    "parse_server_log_text",
    "query_application_log",
    "query_server_log",
    "read_byte_page",
    "resolve_log_file",
    "search_raw_log_lines",
]
