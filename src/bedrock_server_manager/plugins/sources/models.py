"""Domain models for plugin marketplace sources and catalog entries."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

SourceType = Literal["local", "github", "http_catalog"]
SourceMode = Literal["catalog", "repo"]
ItemKind = Literal["plugin", "theme"]
ArtifactType = Literal["py", "zip", "directory", "css"]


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
