"""Dedicated log file discovery, parsing, filtering, and bounded reading subsystem."""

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
