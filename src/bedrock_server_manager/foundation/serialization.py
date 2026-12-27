"""Generic Pydantic/Python JSON-compatible serialization helpers."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, SecretStr
from pydantic_core import to_jsonable_python


def to_plain_json_data(value: Any) -> Any:
    """Recursively convert Pydantic models (including ``SecretStr``) into plain JSON values."""
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, BaseModel):
        return to_plain_json_data(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {key: to_plain_json_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain_json_data(item) for item in value]
    return to_jsonable_python(value)
