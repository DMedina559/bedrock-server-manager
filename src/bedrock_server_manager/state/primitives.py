"""Generic in-memory state primitives independent of BSM domain models."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import ClassVar, Dict, Generic, Optional, TypeVar, cast

from pydantic import BaseModel, ConfigDict


def json_equal(left: object, right: object) -> bool:
    """Compare validated JSON snapshots without Python's bool/int equality alias."""
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


class PersistentRecord(BaseModel):
    """Strict, validated base record for persisted entity state."""

    model_config = ConfigDict(
        extra="forbid",
        hide_input_in_errors=True,
        strict=True,
        validate_assignment=True,
        validate_default=True,
        allow_inf_nan=False,
        revalidate_instances="always",
    )


T = TypeVar("T", bound=PersistentRecord)


@dataclass
class EntityStateMap(Generic[T]):
    """Typed entity map with per-key async locks and dirty-key tracking."""

    _model_type: ClassVar[type[PersistentRecord]]
    _key_field: ClassVar[str]

    _items: Dict[str, T] = field(default_factory=dict)
    _dirty: bool = field(default=False, init=False, repr=False)
    _dirty_since: float | None = field(default=None, init=False, repr=False)
    _dirty_keys: set[str] = field(init=False, repr=False, default_factory=set)
    _locks: Dict[str, asyncio.Lock] = field(
        init=False, repr=False, default_factory=dict
    )

    @property
    def count(self) -> int:
        return len(self._items)

    def _snapshots(self) -> Dict[str, T]:
        return {
            name: value.model_copy(deep=True) for name, value in self._items.items()
        }

    def replace_loaded(self, values: Dict[str, T]) -> None:
        model_cls = cast(type[T], self._model_type)
        self._items = {
            name: model_cls.model_validate(value).model_copy(deep=True)
            for name, value in values.items()
        }

    def remove(self, name: str) -> None:
        self._items.pop(name, None)
        self.remove_dirty(name)

    def get_lock(self, name: str) -> asyncio.Lock:
        if name not in self._locks:
            self._locks[name] = asyncio.Lock()
        return self._locks[name]

    def mark_dirty(self, name: Optional[str] = None) -> None:
        if not self._dirty:
            self._dirty_since = time.monotonic()
        self._dirty = True
        if name:
            self._dirty_keys.add(name)

    def remove_dirty(self, name: str) -> None:
        self._dirty_keys.discard(name)
        if not self._dirty_keys:
            self._dirty = False
            self._dirty_since = None

    def clear_dirty(self) -> None:
        self._dirty = False
        self._dirty_since = None
        self._dirty_keys.clear()

    @property
    def dirty_age_seconds(self) -> float | None:
        return (
            max(0, time.monotonic() - self._dirty_since)
            if self._dirty_since is not None
            else None
        )

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    @property
    def dirty_keys(self) -> set[str]:
        return set(self._dirty_keys)

    def get(self, name: str) -> Optional[T]:
        item = self._items.get(name)
        return item.model_copy(deep=True) if item is not None else None

    def set(self, item: T) -> None:
        model_cls = cast(type[T], self._model_type)
        validated = model_cls.model_validate(item).model_copy(deep=True)
        key = str(getattr(validated, self._key_field))
        self._items[key] = validated
        self.mark_dirty(key)

    def publish(self, item: T) -> None:
        """Publish an already-committed record without marking it dirty."""
        model_cls = cast(type[T], self._model_type)
        validated = model_cls.model_validate(item).model_copy(deep=True)
        key = str(getattr(validated, self._key_field))
        self._items[key] = validated
        self.remove_dirty(key)
