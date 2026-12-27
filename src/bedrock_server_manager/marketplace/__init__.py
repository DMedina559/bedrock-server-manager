"""Marketplace exports load lazily so models and providers stay isolated."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .models import ArtifactType as ArtifactType
    from .models import CatalogPluginEntry as CatalogPluginEntry
    from .models import DownloadedArtifact as DownloadedArtifact
    from .models import ItemKind as ItemKind
    from .models import SourceFetchResult as SourceFetchResult
    from .models import SourceMode as SourceMode
    from .models import SourceSnapshot as SourceSnapshot
    from .models import SourceType as SourceType
    from .service import MarketplaceService as MarketplaceService

_EXPORTS: dict[str, tuple[str, str]] = {
    "ArtifactType": (".models", "ArtifactType"),
    "CatalogPluginEntry": (".models", "CatalogPluginEntry"),
    "DownloadedArtifact": (".models", "DownloadedArtifact"),
    "ItemKind": (".models", "ItemKind"),
    "SourceFetchResult": (".models", "SourceFetchResult"),
    "SourceMode": (".models", "SourceMode"),
    "SourceSnapshot": (".models", "SourceSnapshot"),
    "SourceType": (".models", "SourceType"),
    "MarketplaceService": (".service", "MarketplaceService"),
}


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


__all__ = [
    "ArtifactType",
    "CatalogPluginEntry",
    "DownloadedArtifact",
    "ItemKind",
    "SourceFetchResult",
    "SourceMode",
    "SourceSnapshot",
    "SourceType",
    "MarketplaceService",
]
