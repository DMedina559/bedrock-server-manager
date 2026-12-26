"""Pluggable plugin source providers."""

from .base import PluginSourceProvider
from .github import GitHubSourceProvider
from .http_catalog import HttpCatalogSourceProvider
from .local import LocalSourceProvider

__all__ = [
    "GitHubSourceProvider",
    "HttpCatalogSourceProvider",
    "LocalSourceProvider",
    "PluginSourceProvider",
]
