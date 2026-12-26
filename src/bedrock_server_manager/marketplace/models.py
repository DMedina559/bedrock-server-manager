"""Domain models for BSM Marketplace sources and catalog entries."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

SourceType = Literal["local", "github", "http_catalog"]
SourceMode = Literal["catalog", "repo"]
ItemKind = Literal["plugin", "theme"]
ArtifactType = Literal["py", "zip", "directory", "css"]

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]+)\}", re.S)
_CSS_VAR_RE = re.compile(r"(--[a-zA-Z0-9_-]+)\s*:\s*([^;]+);")
_PALETTE_KEYS = ("--bsm-page", "--bsm-surface", "--bsm-surface-raised", "--bsm-accent")
_ALLOWED_PALETTE_MODES = frozenset({"dark", "light", "default"})


def sanitize_preview_colors(raw: Any) -> dict[str, list[str]]:
    """Validate and normalize a theme preview_colors mapping to safe hex values."""
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, list[str]] = {}
    for mode, colors in raw.items():
        mode_key = str(mode).strip().lower()
        if mode_key not in _ALLOWED_PALETTE_MODES or not isinstance(colors, list):
            continue
        valid_hex = [
            str(c).strip()
            for c in colors[:6]
            if isinstance(c, str) and _HEX_COLOR_RE.match(c.strip())
        ]
        if valid_hex:
            cleaned[mode_key] = valid_hex
    return cleaned


def extract_theme_palette_from_css(text: str) -> dict[str, list[str]]:
    """Extract dark/light BSM palette swatches from a theme CSS stylesheet."""
    palette: dict[str, list[str]] = {}
    for selector, body in _CSS_RULE_RE.findall(text):
        sel_lower = selector.lower()
        mode: str | None = None
        if 'data-mode="dark"' in sel_lower or "data-mode='dark'" in sel_lower:
            mode = "dark"
        elif 'data-mode="light"' in sel_lower or "data-mode='light'" in sel_lower:
            mode = "light"
        elif ":root" in sel_lower:
            mode = "default"
        if mode is None:
            continue
        vars_found: dict[str, str] = {}
        for var_name, raw_val in _CSS_VAR_RE.findall(body):
            val = raw_val.strip()
            if _HEX_COLOR_RE.match(val):
                vars_found[var_name.lower()] = val
        colors = [vars_found[k] for k in _PALETTE_KEYS if k in vars_found]
        if len(colors) >= 2 and mode not in palette:
            palette[mode] = colors
    if "dark" in palette or "light" in palette:
        palette.pop("default", None)
    return palette


class CatalogPluginEntry(BaseModel):
    """Normalized metadata for a single marketplace item offered by a source."""

    kind: ItemKind = "plugin"
    plugin_id: str
    name: str
    version: str
    description: str = ""
    author: str = ""
    artifact: str
    artifact_type: ArtifactType = "py"
    ref: str | None = None
    sha256: str | None = None
    min_bsm_version: str | None = None
    permissions: list[str] = Field(default_factory=list)
    homepage: str | None = None
    repository: str | None = None
    license: str | None = None
    license_url: str | None = None
    categories: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    release_notes: str | None = None
    preview_colors: dict[str, list[str]] = Field(default_factory=dict)


class SourceFetchResult(BaseModel):
    """Result returned by a source provider when refreshing a catalog."""

    entries: list[CatalogPluginEntry] = Field(default_factory=list)
    etag: str | None = None
    not_modified: bool = False


@dataclass(frozen=True)
class DownloadedArtifact:
    """Staged artifact file ready to pass to the plugin installer."""

    filename: str
    path: Path
    sha256: str
    resolved_ref: str | None = None
