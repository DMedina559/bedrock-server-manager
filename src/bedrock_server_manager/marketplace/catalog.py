"""Shared catalog manifest parsing, item ID validation, and entry deduplication."""

from __future__ import annotations

from typing import Any

from ..core.themes import validate_theme_stem
from ..error import UserInputError
from ..plugins.host.installer import validate_plugin_identifier
from .models import CatalogPluginEntry, ItemKind

MAX_CATALOG_ENTRIES = 1_000


def validate_item_id(item_id: str, kind: ItemKind) -> str:
    """Validate a marketplace item identifier according to its ``kind``."""
    if kind == "theme":
        return validate_theme_stem(item_id)
    return validate_plugin_identifier(item_id)


def extract_manifest_items(
    payload: Any,
    *,
    default_kind: ItemKind = "plugin",
) -> list[tuple[dict[str, Any], ItemKind]]:
    """Normalize a catalog or manifest JSON payload into ``(raw_item, default_kind)`` pairs.

    Supports top-level lists, objects containing any combination of ``items``,
    ``plugins``, and ``themes`` arrays, or a single-item ``plugin.json`` object.
    """
    if isinstance(payload, list):
        return [(item, default_kind) for item in payload if isinstance(item, dict)]

    if isinstance(payload, dict):
        has_collection_key = any(
            key in payload for key in ("items", "plugins", "themes")
        )
        if has_collection_key:
            collected: list[tuple[dict[str, Any], ItemKind]] = []
            for key, key_default_kind in (
                ("items", default_kind),
                ("plugins", "plugin"),
                ("themes", "theme"),
            ):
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
    seen: set[tuple[ItemKind, str]] = set()
    for entry in entries:
        key = (entry.kind, entry.plugin_id)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(entry)
        if len(deduped) >= max_entries:
            break
    return deduped
