"""Generic HTTPS JSON catalog marketplace source provider."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urljoin, urlparse

import aiohttp

from ...error import UserInputError
from ...foundation.concurrency import run_in_thread
from ..catalog import (
    deduplicate_entries,
    extract_manifest_items,
    normalize_item_kind,
    validate_item_id,
)
from ..http import (
    MAX_CATALOG_RESPONSE_BYTES,
    create_validated_session,
    safe_download_to_file,
    safe_get_bytes,
)
from ..models import (
    ArtifactType,
    CatalogPluginEntry,
    DownloadedArtifact,
    SourceFetchResult,
    SourceMode,
    SourceSnapshot,
    sanitize_preview_colors,
)
from ..security import (
    compute_sha256,
    validate_remote_url,
    validate_remote_url_async,
    verify_sha256,
)
from .base import MarketplaceSourceProvider


def _url_origin(url: str) -> tuple[str, str, int]:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or (443 if scheme == "https" else 80)
    return (scheme, host, port)


class HttpCatalogSourceProvider(MarketplaceSourceProvider):
    """Fetch marketplace catalogs and artifacts from any HTTPS ``catalog.json`` URL."""

    source_type = "http_catalog"

    def __init__(
        self,
        *,
        allow_insecure_local: bool = False,
        timeout_seconds: float = 30.0,
    ):
        self.allow_insecure_local = allow_insecure_local
        self.timeout_seconds = timeout_seconds

    def _effective_insecure(self, allow_insecure: bool) -> bool:
        return self.allow_insecure_local or allow_insecure

    def validate_location(
        self, location: str, mode: SourceMode, *, allow_insecure: bool = False
    ) -> str:
        del mode
        return validate_remote_url(
            location, allow_insecure_local=self._effective_insecure(allow_insecure)
        )

    async def fetch_catalog(
        self,
        source: SourceSnapshot,
        *,
        token: str | None = None,
        etag: str | None = None,
    ) -> SourceFetchResult:
        allow_insecure = self._effective_insecure(source.allow_insecure)
        catalog_url = await validate_remote_url_async(
            source.location, allow_insecure_local=allow_insecure
        )
        catalog_origin = _url_origin(catalog_url)

        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": "bedrock-server-manager",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if etag:
            headers["If-None-Match"] = etag

        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
        async with create_validated_session(
            timeout=timeout,
            allow_insecure_local=allow_insecure,
        ) as session:
            status, body, resp_headers = await safe_get_bytes(
                session,
                catalog_url,
                headers=headers,
                allow_insecure_local=allow_insecure,
                auth_allowed_check=lambda u: _url_origin(u) == catalog_origin,
                max_bytes=MAX_CATALOG_RESPONSE_BYTES,
            )
            resp_etag = resp_headers.get("ETag")
            if status == 304:
                return SourceFetchResult(not_modified=True, etag=resp_etag or etag)
            if status in {401, 403}:
                raise UserInputError(
                    f"Catalog authentication/permission error ({status})."
                )
            if status >= 400:
                raise UserInputError(f"Catalog request failed with HTTP {status}.")
            try:
                payload = json.loads(body.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError) as error:
                raise UserInputError(
                    f"Catalog URL did not return valid JSON: {error}"
                ) from error

        raw_pairs = extract_manifest_items(payload)

        entries: list[CatalogPluginEntry] = []
        for raw, default_kind in raw_pairs:
            kind = normalize_item_kind(raw.get("kind"), default_kind)
            plugin_id = str(raw.get("plugin_id") or raw.get("id") or "").strip()
            if not plugin_id:
                continue
            validate_item_id(plugin_id, kind)

            artifact_raw = str(raw.get("artifact") or raw.get("url") or "").strip()
            if not artifact_raw:
                raise UserInputError(
                    f"Catalog entry '{plugin_id}' is missing 'artifact' URL."
                )
            resolved_url = await validate_remote_url_async(
                urljoin(catalog_url, artifact_raw), allow_insecure_local=allow_insecure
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
                    plugin_api_version=(
                        str(raw["plugin_api_version"])
                        if raw.get("plugin_api_version") is not None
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
        return SourceFetchResult(entries=deduplicate_entries(entries), etag=resp_etag)

    async def download_artifact(
        self,
        source: SourceSnapshot,
        entry: CatalogPluginEntry,
        dest_dir: Path,
        *,
        token: str | None = None,
        max_bytes: int | None = None,
    ) -> DownloadedArtifact:
        allow_insecure = self._effective_insecure(source.allow_insecure)
        catalog_origin = _url_origin(source.location)
        artifact_url = await validate_remote_url_async(
            entry.artifact, allow_insecure_local=allow_insecure
        )
        plugin_id = validate_item_id(entry.plugin_id, entry.kind)
        ext = (
            ".css"
            if entry.artifact_type == "css"
            else (".zip" if entry.artifact_type == "zip" else ".py")
        )
        filename = f"{plugin_id}{ext}"
        target = dest_dir / filename

        headers: dict[str, str] = {"User-Agent": "bedrock-server-manager"}
        # Only forward token when downloading from the exact same origin as the catalog.
        if token and _url_origin(artifact_url) == catalog_origin:
            headers["Authorization"] = f"Bearer {token}"

        timeout = aiohttp.ClientTimeout(total=max(self.timeout_seconds, 60.0))
        async with create_validated_session(
            timeout=timeout,
            allow_insecure_local=allow_insecure,
        ) as session:
            await safe_download_to_file(
                session,
                artifact_url,
                target,
                headers=headers,
                allow_insecure_local=allow_insecure,
                auth_allowed_check=lambda u: _url_origin(u) == catalog_origin,
                max_bytes=max_bytes,
                error_prefix="Artifact download",
            )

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
