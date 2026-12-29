"""Generic in-memory state primitives independent of BSM domain models."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, ClassVar, Dict, Generic, Optional, TypeVar, cast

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
    _unkeyed_dirty: bool = field(default=False, init=False, repr=False)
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
        lock = self._locks.get(name)
        if lock is not None and not lock.locked():
            self._locks.pop(name, None)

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
        else:
            self._unkeyed_dirty = True

    def remove_dirty(self, name: str) -> None:
        self._dirty_keys.discard(name)
        if not self._dirty_keys and not self._unkeyed_dirty:
            self._dirty = False
            self._dirty_since = None

    def clear_dirty(self) -> None:
        self._dirty = False
        self._unkeyed_dirty = False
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


class StateRegistry:
    """Generic named registry of entity state stores independent of any application domain."""

    def __init__(self) -> None:
        self._stores: Dict[str, Any] = {}

    def register(self, name: str, store: Any) -> Any:
        """Register a named state store and return it.

        :raises ValueError: When ``name`` is empty or already registered.
        """
        if not name or not name.strip():
            raise ValueError("State store name must be non-empty")
        if name in self._stores:
            raise ValueError(f"State store '{name}' is already registered")
        self._stores[name] = store
        return store

    def get(self, name: str) -> Any:
        """Return a registered state store by name."""
        return self._stores[name]

    @property
    def names(self) -> tuple[str, ...]:
        """Names of all registered state stores."""
        return tuple(self._stores)

    @property
    def is_dirty(self) -> bool:
        """Return ``True`` when any registered store reports dirty state."""
        return any(
            bool(getattr(store, "is_dirty", False)) for store in self._stores.values()
        )

    def dirty_stores(self) -> tuple[str, ...]:
        """Return names of registered stores currently marked dirty."""
        return tuple(
            name
            for name, store in self._stores.items()
            if bool(getattr(store, "is_dirty", False))
        )

    def clear_all_dirty(self) -> None:
        """Clear dirty flags on every registered store that supports ``clear_dirty``."""
        for store in self._stores.values():
            clear = getattr(store, "clear_dirty", None)
            if callable(clear):
                clear()
