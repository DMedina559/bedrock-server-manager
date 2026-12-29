Marketplace Subsystem
=====================

Internal contributor reference for the BSM Marketplace subsystem.

Architecture Overview
---------------------

The marketplace subsystem follows BSM's ``UI > API > Subsystems`` layering:

- ``marketplace/service.py`` (``MarketplaceService``) owns source CRUD, per-source locking, concurrent bounded catalog caching, provenance tracking, and delegating installs to registered ``ArtifactHandler`` implementations (wired in ``services/marketplace_handlers.py`` for ``plugins/host/installer.py`` and ``web/themes.py``).
- ``marketplace/models.py`` defines immutable ``SourceSnapshot`` DTOs (decoupling providers from SQLAlchemy ORM models) and Pydantic ``CatalogPluginEntry`` / ``SourceFetchResult`` models with external URL and CSS palette sanitization.
- ``marketplace/http.py`` provides SSRF-hardened, multi-hop redirect-validated, byte-bounded HTTP helpers shared by remote providers.
- ``marketplace/catalog.py`` normalizes ``catalog.json`` / ``plugin.json`` envelopes (``items``, ``plugins``, ``themes``, lists, and single objects) and deduplicates entries by ``(kind, plugin_id)``.
- ``marketplace/security.py`` implements URL/IP/DNS SSRF checks, Git ref and relative path validation, SHA-256 verification, and version comparison.
- ``marketplace/credentials.py`` stores source tokens in ``0600`` JSON files under ``<config_dir>/credentials/marketplace_sources/``.

Implementing a Custom Provider
------------------------------

Subclass :class:`~bedrock_server_manager.marketplace.providers.base.MarketplaceSourceProvider`
and register it via :meth:`~bedrock_server_manager.marketplace.service.MarketplaceService.register_provider`:

.. code-block:: python

   from pathlib import Path
   from bedrock_server_manager.marketplace.models import (
       CatalogPluginEntry,
       DownloadedArtifact,
       SourceFetchResult,
       SourceMode,
       SourceSnapshot,
   )
   from bedrock_server_manager.marketplace.providers.base import (
       MarketplaceSourceProvider,
   )

   class CustomRegistryProvider(MarketplaceSourceProvider):
       source_type = "custom_registry"

       def validate_location(
           self, location: str, mode: SourceMode, *, allow_insecure: bool = False
       ) -> str:
           ...

       async def fetch_catalog(
           self,
           source: SourceSnapshot,
           *,
           token: str | None = None,
           etag: str | None = None,
       ) -> SourceFetchResult:
           ...

       async def download_artifact(
           self,
           source: SourceSnapshot,
           entry: CatalogPluginEntry,
           dest_dir: Path,
           *,
           token: str | None = None,
           max_bytes: int | None = None,
       ) -> DownloadedArtifact:
           ...

Module Reference
----------------

.. automodule:: bedrock_server_manager.marketplace.service
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.models
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.security
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.http
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.catalog
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.credentials
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.providers.base
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.providers.local
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.providers.github
   :members:
   :undoc-members:

.. automodule:: bedrock_server_manager.marketplace.providers.http_catalog
   :members:
   :undoc-members:
