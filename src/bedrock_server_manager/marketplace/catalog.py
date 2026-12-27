"""Shared catalog manifest parsing, item ID validation, and entry deduplication."""

from __future__ import annotations

import keyword
import re
from collections.abc import Callable
from typing import Any

from ..error import UserInputError
from .models import CatalogPluginEntry, ItemKind

MAX_CATALOG_ENTRIES = 1_000
_KIND_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_GENERIC_ITEM_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_THEME_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_STANDARD_THEMES_LOWER = frozenset(
    {
        "default",
        "light",
        "gradient",
        "black",
        "red",
        "green",
        "blue",
        "yellow",
        "pink",
    }
)
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)
_RESERVED_PLUGIN_NAMES = frozenset({"public", "shared", "private", "credentials"})


def _validate_theme_id(stem: str) -> str:
    if not stem or _THEME_NAME_PATTERN.fullmatch(stem) is None:
        raise UserInputError(
            "Theme name must be 1-64 characters using letters, digits, '_' or '-'."
        )
    lower = stem.lower()
    if lower in _STANDARD_THEMES_LOWER or lower in _WINDOWS_RESERVED_NAMES:
        raise UserInputError(f"Theme name '{stem}' is reserved and cannot be used.")
    return stem


def _validate_plugin_id(name: str) -> str:
    if not name or len(name) > 64:
        raise UserInputError("Plugin name must be between 1 and 64 characters long.")
    if (
        name.startswith(("_", "."))
        or not name.isidentifier()
        or keyword.iskeyword(name)
    ):
        raise UserInputError(
            f"Invalid plugin name '{name}'. Must be a valid Python identifier not starting with '_'."
        )
    lower = name.lower()
    if lower in _RESERVED_PLUGIN_NAMES or lower in _WINDOWS_RESERVED_NAMES:
        raise UserInputError(f"Plugin name '{name}' is reserved and cannot be used.")
    return name


def normalize_item_kind(raw_kind: Any, default_kind: ItemKind = "plugin") -> ItemKind:
    """Normalize and validate an artifact ``kind`` string."""
    candidate = str(raw_kind or default_kind).strip().lower() or default_kind
    if _KIND_PATTERN.fullmatch(candidate) is None:
        raise UserInputError(
            f"Invalid marketplace item kind '{candidate}'. "
            "Must start with a lowercase letter and use only letters, digits, '_' or '-'."
        )
    return candidate


def _validate_generic_item_id(item_id: str, kind: str) -> str:
    if not item_id or _GENERIC_ITEM_ID_PATTERN.fullmatch(item_id) is None:
        raise UserInputError(
            f"Invalid {kind} identifier '{item_id}'. "
            "Must be 1-64 characters using letters, digits, '_' or '-'."
        )
    if item_id.lower() in _WINDOWS_RESERVED_NAMES:
        raise UserInputError(
            f"Item identifier '{item_id}' is reserved and cannot be used."
        )
    return item_id


def validate_item_id(
    item_id: str,
    kind: str,
    *,
    validator: Callable[[str], str] | None = None,
) -> str:
    """Validate a marketplace item identifier according to its ``kind``."""
    if validator is not None:
        return validator(item_id)
    if kind == "theme":
        return _validate_theme_id(item_id)
    if kind == "plugin":
        return _validate_plugin_id(item_id)
    return _validate_generic_item_id(item_id, kind)


def extract_manifest_items(
    payload: Any,
    *,
    default_kind: ItemKind = "plugin",
    extra_sections: tuple[tuple[str, str], ...] = (),
) -> list[tuple[dict[str, Any], ItemKind]]:
    """Normalize a catalog or manifest JSON payload into ``(raw_item, default_kind)`` pairs."""
    return extract_extensible_manifest_items(
        payload,
        default_kind=default_kind,
        extra_sections=extra_sections,
    )


def extract_extensible_manifest_items(
    payload: Any,
    *,
    default_kind: str = "plugin",
    extra_sections: tuple[tuple[str, str], ...] = (),
) -> list[tuple[dict[str, Any], str]]:
    """Normalize a catalog payload supporting both built-in and custom ``extra_sections``."""
    if isinstance(payload, list):
        return [(item, default_kind) for item in payload if isinstance(item, dict)]

    if isinstance(payload, dict):
        section_specs: tuple[tuple[str, str], ...] = (
            ("items", default_kind),
            ("plugins", "plugin"),
            ("themes", "theme"),
            *extra_sections,
        )
        has_collection_key = any(key in payload for key, _ in section_specs)
        if has_collection_key:
            collected: list[tuple[dict[str, Any], str]] = []
            for key, key_default_kind in section_specs:
                section = payload.get(key)
                if section is None:
                    continue
                if not isinstance(section, list):
                    raise UserInputError(
                        f"Catalog manifest key '{key}' must be a JSON list."
                    )
                for item in section:
                    if isinstance(item, dict):
                        collected.append((item, key_default_kind))
            return collected
        return [(payload, default_kind)]

    raise UserInputError("Catalog manifest must be a JSON object or list.")


def deduplicate_entries(
    entries: list[CatalogPluginEntry],
    *,
    max_entries: int = MAX_CATALOG_ENTRIES,
) -> list[CatalogPluginEntry]:
    """Deduplicate catalog entries by ``(kind, plugin_id)`` and enforce an upper bound."""
    deduped: list[CatalogPluginEntry] = []
    seen: set[tuple[str, str]] = set()
    for entry in entries:
        key = (entry.kind, entry.plugin_id)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(entry)
        if len(deduped) >= max_entries:
            break
    return deduped
