"""Generic HTTPS JSON catalog plugin source provider."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlparse

import aiohttp

from ...core.files import FileSizeLimitError
from ...error import UserInputError
from ...plugins.installer import validate_plugin_identifier
from ...utils.threads import run_in_thread
from ..models import (
    ArtifactType,
    CatalogPluginEntry,
    DownloadedArtifact,
    ItemKind,
    SourceFetchResult,
    SourceMode,
    sanitize_preview_colors,
)
from ..security import compute_sha256, validate_remote_url, verify_sha256
from .base import MarketplaceSourceProvider

if TYPE_CHECKING:
    from ...db.models import MarketplaceSource


class HttpCatalogSourceProvider(MarketplaceSourceProvider):
    """Fetch plugin catalogs and artifacts from any HTTPS ``catalog.json`` URL."""

    source_type = "http_catalog"

    def __init__(
        self,
        *,
        allow_insecure_local: bool = False,
        timeout_seconds: float = 30.0,
    ):
        self.allow_insecure_local = allow_insecure_local
        self.timeout_seconds = timeout_seconds

    def _validate_url(self, url: str, *, allow_insecure: bool = False) -> str:
        return validate_remote_url(
            url, allow_insecure_local=self.allow_insecure_local or allow_insecure
        )

    def validate_location(
        self, location: str, mode: SourceMode, *, allow_insecure: bool = False
    ) -> str:
        del mode
        return self._validate_url(location, allow_insecure=allow_insecure)

    async def fetch_catalog(
        self,
        source: "MarketplaceSource",
        *,
        token: str | None = None,
        etag: str | None = None,
    ) -> SourceFetchResult:
        allow_insecure = bool(getattr(source, "allow_insecure", False))
        catalog_url = self._validate_url(source.location, allow_insecure=allow_insecure)
        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": "bedrock-server-manager",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if etag:
            headers["If-None-Match"] = etag

        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(catalog_url, headers=headers) as resp:
                resp_etag = resp.headers.get("ETag")
                if resp.status == 304:
                    return SourceFetchResult(not_modified=True, etag=resp_etag or etag)
                if resp.status in {401, 403}:
                    raise UserInputError(
                        f"Catalog authentication/permission error ({resp.status})."
                    )
                if resp.status >= 400:
                    raise UserInputError(
                        f"Catalog request failed with HTTP {resp.status}."
                    )
                text = await resp.text()
                try:
                    payload = json.loads(text)
                except ValueError as error:
                    raise UserInputError(
                        f"Catalog URL did not return valid JSON: {error}"
                    ) from error

        raw_items: Any = (
            payload.get("items") or payload.get("plugins", [])
            if isinstance(payload, dict)
            and ("items" in payload or "plugins" in payload)
            else ([payload] if isinstance(payload, dict) else payload)
        )
        if not isinstance(raw_items, list):
            raise UserInputError("Remote catalog JSON must contain a list of items.")

        entries: list[CatalogPluginEntry] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            kind_raw = str(raw.get("kind") or "plugin").strip().lower()
            kind: ItemKind = "theme" if kind_raw == "theme" else "plugin"
            plugin_id = str(raw.get("plugin_id") or raw.get("id") or "").strip()
            if not plugin_id:
                continue
            if kind == "theme":
                from ...web.routers.themes import _validate_theme_stem

                _validate_theme_stem(plugin_id)
            else:
                validate_plugin_identifier(plugin_id)

            artifact_raw = str(raw.get("artifact") or raw.get("url") or "").strip()
            if not artifact_raw:
                raise UserInputError(
                    f"Catalog entry '{plugin_id}' is missing 'artifact' URL."
                )
            resolved_url = self._validate_url(
                urljoin(catalog_url, artifact_raw), allow_insecure=allow_insecure
            )
            artifact_type_raw = raw.get("artifact_type")
            url_path_lower = urlparse(resolved_url).path.lower()
            inferred: ArtifactType = (
                "css"
                if url_path_lower.endswith(".css")
                else ("zip" if url_path_lower.endswith(".zip") else "py")
            )
            artifact_type: ArtifactType = (
                artifact_type_raw
                if artifact_type_raw in {"py", "zip", "css"}
                else inferred
            )
            perms = raw.get("permissions")
            tags = raw.get("tags")
            cats = raw.get("categories")
            entries.append(
                CatalogPluginEntry(
                    kind=kind,
                    plugin_id=plugin_id,
                    name=str(raw.get("name") or plugin_id),
                    version=str(raw.get("version") or "0.0.0"),
                    description=str(raw.get("description") or ""),
                    author=str(raw.get("author") or ""),
                    artifact=resolved_url,
                    artifact_type=artifact_type,
                    ref=str(raw["ref"]) if raw.get("ref") is not None else None,
                    sha256=(
                        str(raw["sha256"]) if raw.get("sha256") is not None else None
                    ),
                    min_bsm_version=(
                        str(raw["min_bsm_version"])
                        if raw.get("min_bsm_version") is not None
                        else None
                    ),
                    permissions=(
                        [str(p) for p in perms] if isinstance(perms, list) else []
                    ),
                    homepage=(
                        str(raw["homepage"])
                        if raw.get("homepage") is not None
                        else None
                    ),
                    repository=(
                        str(raw["repository"])
                        if raw.get("repository") is not None
                        else None
                    ),
                    license=(
                        str(raw["license"]) if raw.get("license") is not None else None
                    ),
                    license_url=(
                        str(raw["license_url"])
                        if raw.get("license_url") is not None
                        else None
                    ),
                    categories=(
                        [str(c) for c in cats] if isinstance(cats, list) else []
                    ),
                    tags=[str(t) for t in tags] if isinstance(tags, list) else [],
                    release_notes=(
                        str(raw["release_notes"])
                        if raw.get("release_notes") is not None
                        else None
                    ),
                    preview_colors=sanitize_preview_colors(raw.get("preview_colors")),
                )
            )
        return SourceFetchResult(entries=entries, etag=resp_etag)

    async def download_artifact(
        self,
        source: "MarketplaceSource",
        entry: CatalogPluginEntry,
        dest_dir: Path,
        *,
        token: str | None = None,
        max_bytes: int | None = None,
    ) -> DownloadedArtifact:
        allow_insecure = bool(getattr(source, "allow_insecure", False))
        catalog_host = (urlparse(source.location).hostname or "").lower()
        artifact_url = self._validate_url(entry.artifact, allow_insecure=allow_insecure)
        artifact_host = (urlparse(artifact_url).hostname or "").lower()
        if entry.kind == "theme":
            from ...web.routers.themes import _validate_theme_stem

            plugin_id = _validate_theme_stem(entry.plugin_id)
        else:
            plugin_id = validate_plugin_identifier(entry.plugin_id)
        ext = (
            ".css"
            if entry.artifact_type == "css"
            else (".zip" if entry.artifact_type == "zip" else ".py")
        )
        filename = f"{plugin_id}{ext}"
        target = dest_dir / filename

        headers: dict[str, str] = {"User-Agent": "bedrock-server-manager"}
        # Only forward token when downloading from the same host as the catalog.
        if token and artifact_host == catalog_host:
            headers["Authorization"] = f"Bearer {token}"

        timeout = aiohttp.ClientTimeout(total=max(self.timeout_seconds, 60.0))
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                artifact_url, headers=headers, allow_redirects=False
            ) as resp:
                if resp.status in {301, 302, 303, 307, 308}:
                    redirect_url = resp.headers.get("Location")
                    if not redirect_url:
                        raise UserInputError(
                            "Redirect response missing Location header."
                        )
                    validated_redirect = self._validate_url(
                        urljoin(artifact_url, redirect_url),
                        allow_insecure=allow_insecure,
                    )
                    redirect_headers = {"User-Agent": "bedrock-server-manager"}
                    async with session.get(
                        validated_redirect,
                        headers=redirect_headers,
                        allow_redirects=True,
                    ) as final_resp:
                        await self._write_stream(final_resp, target, max_bytes)
                else:
                    await self._write_stream(resp, target, max_bytes)

        if entry.sha256:
            digest = await run_in_thread(verify_sha256, target, entry.sha256)
        else:
            digest = await run_in_thread(compute_sha256, target)

        return DownloadedArtifact(
            filename=filename,
            path=target,
            sha256=digest,
            resolved_ref=entry.ref,
        )

    @staticmethod
    async def _write_stream(
        resp: aiohttp.ClientResponse,
        target: Path,
        max_bytes: int | None,
    ) -> None:
        if resp.status in {401, 403}:
            raise UserInputError(
                f"Artifact download denied ({resp.status}). Check your source token."
            )
        if resp.status >= 400:
            raise UserInputError(f"Artifact download failed with HTTP {resp.status}.")
        total = 0
        with target.open("wb") as out:
            async for chunk in resp.content.iter_chunked(64 * 1024):
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise FileSizeLimitError(
                        f"Downloaded artifact exceeds maximum allowed size of {max_bytes} bytes."
                    )
                out.write(chunk)
