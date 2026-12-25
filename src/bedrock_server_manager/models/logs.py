"""Typed request and response models for log browsing, filtering, streaming, and config."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..config.models import LogLevel
from .common import APIRequest, ServerName, SuccessResponse


class WaitForServerLogRequest(APIRequest):
    server_name: ServerName
    text: Annotated[str, Field(min_length=1, max_length=4096)]
    generation: str | None = None
    exact: bool = False
    after_sequence: Annotated[int, Field(ge=0)] | None = None
    timeout: Annotated[float, Field(gt=0, le=300)] = 30


class WaitForServerLogResponse(SuccessResponse):
    server_name: ServerName
    generation: str
    sequence: int
    line: str


class LogFileInfo(BaseModel):
    """Metadata for a single discoverable application or server log file."""

    filename: str
    scope: Literal["app", "server"]
    server_name: str | None = None
    size_bytes: int
    modified_at: str
    is_active: bool = False
    is_rotated: bool = False


class ListLogFilesResponse(BaseModel):
    """Inventory of available log files for an application or server scope."""

    files: list[LogFileInfo]
    active_filename: str | None = None


class LogEntry(BaseModel):
    """One structured application log record with optional multiline traceback."""

    line_number: int
    timestamp: str | None = None
    level: str
    logger: str
    server_name: str | None = None
    message: str
    traceback: str | None = None


class LogEntriesPageResponse(BaseModel):
    """Filtered, paginated structured application log entries with facet counts."""

    filename: str
    file_id: str
    entries: list[LogEntry]
    total_entries: int
    total_matched: int
    offset: int
    limit: int
    has_more: bool
    truncated: bool = False
    level_counts: dict[str, int]
    loggers: list[str]
    servers: list[str]


class LogRawSearchMatch(BaseModel):
    """One matching line from a raw log text search."""

    line_number: int
    line: str


class LogRawSearchResponse(BaseModel):
    """Bounded text search matches for a raw or server log file."""

    filename: str
    file_id: str
    matches: list[LogRawSearchMatch]
    total_matched: int
    truncated: bool = False


class LoggingConfigResponse(BaseModel):
    """Effective DB-free bootstrap logging configuration."""

    logging_level: LogLevel
    console_logging_level: LogLevel
    log_keep: int
    log_max_bytes: int
    log_backup_count: int


class UpdateLoggingConfigRequest(BaseModel):
    """Partial update payload for DB-free bootstrap logging settings."""

    model_config = ConfigDict(extra="forbid")

    logging_level: LogLevel | None = None
    console_logging_level: LogLevel | None = None
    log_keep: Annotated[int, Field(ge=1, le=100)] | None = None
    log_max_bytes: Annotated[int, Field(ge=65_536, le=104_857_600)] | None = None
    log_backup_count: Annotated[int, Field(ge=0, le=50)] | None = None

    @field_validator("logging_level", "console_logging_level", mode="before")
    @classmethod
    def normalize_level(cls, value: object) -> object:
        if isinstance(value, str):
            upper = value.upper()
            return {"WARN": "WARNING", "FATAL": "CRITICAL"}.get(upper, upper)
        return value
