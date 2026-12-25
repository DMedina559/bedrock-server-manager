"""Validated startup configuration after CLI/environment/file precedence."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator
from sqlalchemy.engine import make_url

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "NOTSET"]


class BootstrapConfig(BaseModel):
    # Legacy and extension configuration is retained as JSON for migration.
    model_config = ConfigDict(
        extra="allow", strict=True, validate_default=True, allow_inf_nan=False
    )
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

    data_dir: Annotated[str, Field(min_length=1)]
    db_url: Annotated[str, Field(min_length=1)]
    logging_level: LogLevel = "DEBUG"
    console_logging_level: LogLevel = "INFO"
    log_keep: Annotated[int, Field(ge=1, le=100)] = 5
    log_max_bytes: Annotated[int, Field(ge=65_536, le=104_857_600)] = 10 * 1024 * 1024
    log_backup_count: Annotated[int, Field(ge=0, le=50)] = 4

    @field_validator("db_url")
    @classmethod
    def validate_db_url(cls, value: str) -> str:
        try:
            make_url(value)
        except Exception as error:
            raise ValueError("Invalid database URL") from error
        return value

    @field_validator("logging_level", "console_logging_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.upper()
            return {"WARN": "WARNING", "FATAL": "CRITICAL"}.get(value, value)
        return value
