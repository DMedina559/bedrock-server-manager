"""Abstract base interface for BSM Marketplace source providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING

from ..models import (
    CatalogPluginEntry,
    DownloadedArtifact,
    SourceFetchResult,
    SourceMode,
)

if TYPE_CHECKING:
    from ...db.models import MarketplaceSource


class MarketplaceSourceProvider(ABC):
    """Base contract for fetching catalogs and artifacts from a plugin source."""

    source_type: str

    @abstractmethod
    def validate_location(
        self, location: str, mode: SourceMode, *, allow_insecure: bool = False
    ) -> str:
        """Validate and return the normalized location string for a source."""

    @abstractmethod
    async def fetch_catalog(
        self,
        source: "MarketplaceSource",
        *,
        token: str | None = None,
        etag: str | None = None,
    ) -> SourceFetchResult:
        """Fetch and normalize the catalog entries exposed by ``source``."""

    @abstractmethod
    async def download_artifact(
        self,
        source: "MarketplaceSource",
        entry: CatalogPluginEntry,
        dest_dir: Path,
        *,
        token: str | None = None,
        max_bytes: int | None = None,
    ) -> DownloadedArtifact:
        """Download or stage ``entry`` into ``dest_dir`` as a ``.py`` or ``.zip`` file."""
