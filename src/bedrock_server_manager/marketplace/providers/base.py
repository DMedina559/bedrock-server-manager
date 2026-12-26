"""Abstract base interface for BSM Marketplace source providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..models import (
    CatalogPluginEntry,
    DownloadedArtifact,
    SourceFetchResult,
    SourceMode,
    SourceSnapshot,
)


class MarketplaceSourceProvider(ABC):
    """Base contract for fetching catalogs and artifacts from a marketplace source."""

    source_type: str

    @abstractmethod
    def validate_location(
        self, location: str, mode: SourceMode, *, allow_insecure: bool = False
    ) -> str:
        """Validate and return the normalized location string for a source."""

    @abstractmethod
    async def fetch_catalog(
        self,
        source: SourceSnapshot,
        *,
        token: str | None = None,
        etag: str | None = None,
    ) -> SourceFetchResult:
        """Fetch and normalize the catalog entries exposed by ``source``."""

    @abstractmethod
    async def download_artifact(
        self,
        source: SourceSnapshot,
        entry: CatalogPluginEntry,
        dest_dir: Path,
        *,
        token: str | None = None,
        max_bytes: int | None = None,
    ) -> DownloadedArtifact:
        """Download or stage ``entry`` into ``dest_dir`` as a ``.py``, ``.zip``, or ``.css`` file."""
