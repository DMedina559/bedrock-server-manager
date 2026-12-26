"""GitHub repository and release plugin source provider."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

import aiohttp

from ...core.files import FileSizeLimitError, validate_archive
from ...error import UserInputError
from ...plugins.installer import (
    MAX_PLUGIN_ARCHIVE_ENTRIES,
    MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES,
    validate_plugin_identifier,
)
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
from ..security import (
    compute_sha256,
    validate_github_repo,
    validate_remote_url,
    verify_sha256,
)
from .base import MarketplaceSourceProvider

if TYPE_CHECKING:
    from ...db.models import MarketplaceSource

DEFAULT_GITHUB_API_BASE = "https://api.github.com"
_GITHUB_ALLOWED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "raw.githubusercontent.com",
        "objects.githubusercontent.com",
        "codeload.github.com",
        "release-assets.githubusercontent.com",
    }
)
_IGNORED_ARCHIVE_PARTS = frozenset({"__pycache__", ".git", "__MACOSX"})


def _slug_to_plugin_id(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", name.strip()).strip("_").lower()
    if cleaned and cleaned[0].isdigit():
        cleaned = f"plugin_{cleaned}"
    return validate_plugin_identifier(cleaned or "plugin")


def _github_headers(
    *,
    token: str | None = None,
    accept: str = "application/vnd.github+json",
    etag: str | None = None,
) -> dict[str, str]:
    headers = {
        "Accept": accept,
        "User-Agent": "bedrock-server-manager",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if etag:
        headers["If-None-Match"] = etag
    return headers


def _parse_github_manifest_items(
    raw_items: list[dict[str, Any]],
    *,
    repo_slug: str,
    default_ref: str | None,
    release_assets_by_name: dict[str, dict[str, Any]] | None = None,
    release_notes: str | None = None,
) -> list[CatalogPluginEntry]:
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

        artifact_raw = str(raw.get("artifact") or "").strip()
        artifact_type_raw = raw.get("artifact_type")
        ref = str(raw.get("ref") or default_ref or "") or None

        if release_assets_by_name and artifact_raw in release_assets_by_name:
            asset = release_assets_by_name[artifact_raw]
            artifact = str(asset.get("url") or asset.get("browser_download_url") or "")
            inferred_type: ArtifactType = (
                "zip"
                if artifact_raw.lower().endswith(".zip")
                else ("css" if artifact_raw.lower().endswith(".css") else "py")
            )
        elif artifact_raw.startswith("https://"):
            artifact = artifact_raw
            inferred_type = (
                "zip"
                if artifact_raw.lower().endswith(".zip")
                else ("css" if artifact_raw.lower().endswith(".css") else "py")
            )
        elif artifact_raw:
            rel_path = artifact_raw.lstrip("/")
            if rel_path.lower().endswith((".py", ".zip", ".css")):
                artifact = f"contents:{rel_path}@{ref or 'HEAD'}"
                inferred_type = (
                    "zip"
                    if rel_path.lower().endswith(".zip")
                    else ("css" if rel_path.lower().endswith(".css") else "py")
                )
            else:
                artifact = f"subdir:{rel_path}@{ref or 'HEAD'}"
                inferred_type = "directory"
        else:
            artifact = f"zipball:{ref or 'HEAD'}"
            inferred_type = "zip"

        artifact_type: ArtifactType = (
            artifact_type_raw
            if artifact_type_raw in {"py", "zip", "directory", "css"}
            else inferred_type
        )
        perms = raw.get("permissions")
        tags = raw.get("tags")
        cats = raw.get("categories")
        entries.append(
            CatalogPluginEntry(
                kind=kind,
                plugin_id=plugin_id,
                name=str(raw.get("name") or plugin_id),
                version=str(raw.get("version") or ref or "0.0.0"),
                description=str(raw.get("description") or ""),
                author=str(raw.get("author") or repo_slug.split("/", 1)[0]),
                artifact=artifact,
                artifact_type=artifact_type,
                ref=ref,
                sha256=str(raw["sha256"]) if raw.get("sha256") is not None else None,
                min_bsm_version=(
                    str(raw["min_bsm_version"])
                    if raw.get("min_bsm_version") is not None
                    else None
                ),
                permissions=[str(p) for p in perms] if isinstance(perms, list) else [],
                homepage=(
                    str(raw["homepage"]) if raw.get("homepage") is not None else None
                ),
                repository=str(
                    raw.get("repository") or f"https://github.com/{repo_slug}"
                ),
                license=str(raw["license"]) if raw.get("license") is not None else None,
                license_url=(
                    str(raw["license_url"])
                    if raw.get("license_url") is not None
                    else None
                ),
                categories=[str(c) for c in cats] if isinstance(cats, list) else [],
                tags=[str(t) for t in tags] if isinstance(tags, list) else [],
                release_notes=(
                    str(raw["release_notes"])
                    if raw.get("release_notes") is not None
                    else release_notes
                ),
                preview_colors=sanitize_preview_colors(raw.get("preview_colors")),
            )
        )
    return entries


def _repack_zipball(
    raw_zip: Path,
    dest_zip: Path,
    plugin_id: str,
    *,
    subdir: str | None = None,
) -> None:
    """Extract target package from a GitHub zipball and repack as ``<plugin_id>/...``."""
    subdir_parts = (
        tuple(p for p in PurePosixPath(subdir.strip("/")).parts if p not in {"", "."})
        if subdir
        else ()
    )
    try:
        with ZipFile(raw_zip) as src_archive:
            validate_archive(
                src_archive,
                max_entries=MAX_PLUGIN_ARCHIVE_ENTRIES,
                max_total_bytes=MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES,
            )
            members: list[tuple[Any, tuple[str, ...]]] = []
            for info in src_archive.infolist():
                if info.is_dir():
                    continue
                parts = PurePosixPath(info.filename.replace("\\", "/")).parts
                if len(parts) < 2:
                    continue
                # Strip GitHub's single top-level wrapper directory ({owner}-{repo}-{sha}).
                rel = parts[1:]
                if any(part in _IGNORED_ARCHIVE_PARTS for part in rel):
                    continue
                if subdir_parts:
                    if rel[: len(subdir_parts)] != subdir_parts:
                        continue
                    rel = rel[len(subdir_parts) :]
                if not rel:
                    continue
                members.append((info, rel))

            if not members:
                raise UserInputError(
                    f"GitHub archive did not contain any files for plugin '{plugin_id}'."
                )

            # If no explicit subdir and root lacks __init__.py, check if there's a nested
            # package folder matching plugin_id (or a single package directory).
            if not subdir_parts and not any(
                rel == ("__init__.py",) for _, rel in members
            ):
                if any(rel == (plugin_id, "__init__.py") for _, rel in members):
                    members = [
                        (info, rel[1:])
                        for info, rel in members
                        if rel[0] == plugin_id and len(rel) > 1
                    ]
                else:
                    pkg_dirs = {
                        rel[0]
                        for _, rel in members
                        if len(rel) >= 2 and rel[1] == "__init__.py"
                    }
                    if len(pkg_dirs) == 1:
                        only_pkg = next(iter(pkg_dirs))
                        members = [
                            (info, rel[1:])
                            for info, rel in members
                            if rel[0] == only_pkg and len(rel) > 1
                        ]

            with ZipFile(dest_zip, "w", compression=ZIP_DEFLATED) as dst_archive:
                for info, rel in members:
                    arcname = f"{plugin_id}/{'/'.join(rel)}"
                    dst_archive.writestr(arcname, src_archive.read(info))
    except BadZipFile as error:
        raise UserInputError(
            f"Downloaded GitHub archive is not a valid ZIP: {error}"
        ) from error


class GitHubSourceProvider(MarketplaceSourceProvider):
    """Fetch plugin catalogs and artifacts from public or private GitHub repositories."""

    source_type = "github"

    def __init__(
        self,
        *,
        api_base_url: str = DEFAULT_GITHUB_API_BASE,
        allow_insecure_local: bool = False,
        timeout_seconds: float = 30.0,
    ):
        self.api_base_url = api_base_url.rstrip("/")
        self.allow_insecure_local = allow_insecure_local
        self.timeout_seconds = timeout_seconds

    def validate_location(
        self, location: str, mode: SourceMode, *, allow_insecure: bool = False
    ) -> str:
        del mode, allow_insecure
        return validate_github_repo(location)

    def _validate_url(self, url: str) -> str:
        if self.allow_insecure_local:
            return validate_remote_url(url, allow_insecure_local=True)
        return validate_remote_url(url, allowed_hosts=_GITHUB_ALLOWED_HOSTS)

    async def _request_json(
        self,
        session: aiohttp.ClientSession,
        url: str,
        *,
        token: str | None,
        etag: str | None = None,
    ) -> tuple[int, Any, str | None]:
        self._validate_url(url)
        async with session.get(
            url, headers=_github_headers(token=token, etag=etag)
        ) as resp:
            resp_etag = resp.headers.get("ETag")
            if resp.status == 304:
                return 304, None, resp_etag or etag
            if resp.status == 404:
                return 404, None, resp_etag
            if resp.status in {401, 403}:
                detail = await resp.text()
                raise UserInputError(
                    f"GitHub API authentication/permission error ({resp.status}): {detail[:200]}"
                )
            if resp.status >= 400:
                detail = await resp.text()
                raise UserInputError(
                    f"GitHub API request failed ({resp.status}): {detail[:200]}"
                )
            data = await resp.json()
            return resp.status, data, resp_etag

    async def _download_stream(
        self,
        session: aiohttp.ClientSession,
        url: str,
        target: Path,
        *,
        token: str | None,
        accept: str = "application/octet-stream",
        max_bytes: int | None = None,
    ) -> None:
        """Stream a GitHub asset/archive without leaking Authorization across redirects."""
        self._validate_url(url)
        headers = _github_headers(token=token, accept=accept)
        async with session.get(url, headers=headers, allow_redirects=False) as resp:
            if resp.status in {301, 302, 303, 307, 308}:
                redirect_url = resp.headers.get("Location")
                if not redirect_url:
                    raise UserInputError(
                        "GitHub redirect response missing Location header."
                    )
                self._validate_url(redirect_url)
                # Strip Authorization header when following redirect to external blob storage.
                redirect_headers = {"User-Agent": "bedrock-server-manager"}
                async with session.get(
                    redirect_url, headers=redirect_headers, allow_redirects=True
                ) as final_resp:
                    await self._write_response_to_file(final_resp, target, max_bytes)
                return
            await self._write_response_to_file(resp, target, max_bytes)

    async def _write_response_to_file(
        self,
        resp: aiohttp.ClientResponse,
        target: Path,
        max_bytes: int | None,
    ) -> None:
        if resp.status in {401, 403}:
            raise UserInputError(
                f"GitHub artifact download denied ({resp.status}). Check your source token."
            )
        if resp.status >= 400:
            raise UserInputError(
                f"GitHub artifact download failed with HTTP {resp.status}."
            )
        total = 0
        with target.open("wb") as out:
            async for chunk in resp.content.iter_chunked(64 * 1024):
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise FileSizeLimitError(
                        f"Downloaded artifact exceeds maximum allowed size of {max_bytes} bytes."
                    )
                out.write(chunk)

    async def _fetch_contents_json(
        self,
        session: aiohttp.ClientSession,
        repo_slug: str,
        file_path: str,
        ref: str,
        *,
        token: str | None,
        etag: str | None = None,
    ) -> tuple[int, Any, str | None]:
        url = f"{self.api_base_url}/repos/{repo_slug}/contents/{file_path}?ref={ref}"
        status, data, resp_etag = await self._request_json(
            session, url, token=token, etag=etag
        )
        if status != 200 or not isinstance(data, dict):
            return status, None, resp_etag
        content_b64 = data.get("content")
        if not isinstance(content_b64, str):
            return 404, None, resp_etag
        try:
            decoded = base64.b64decode(content_b64).decode("utf-8")
            return 200, json.loads(decoded), resp_etag
        except (ValueError, UnicodeDecodeError) as error:
            raise UserInputError(
                f"Invalid JSON in '{file_path}' from GitHub repo '{repo_slug}': {error}"
            ) from error

    async def fetch_catalog(
        self,
        source: "MarketplaceSource",
        *,
        token: str | None = None,
        etag: str | None = None,
    ) -> SourceFetchResult:
        repo_slug = validate_github_repo(source.location)
        mode: SourceMode = "repo" if source.mode == "repo" else "catalog"
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            # 1. Releases-first when no explicit branch/ref pin is configured.
            if not source.ref:
                rel_url = f"{self.api_base_url}/repos/{repo_slug}/releases/latest"
                status, release, resp_etag = await self._request_json(
                    session, rel_url, token=token, etag=etag
                )
                if status == 304:
                    return SourceFetchResult(not_modified=True, etag=resp_etag or etag)
                if status == 200 and isinstance(release, dict):
                    tag_name = str(release.get("tag_name") or "0.0.0")
                    notes = str(release.get("body") or "") or None
                    assets = [
                        a for a in (release.get("assets") or []) if isinstance(a, dict)
                    ]
                    assets_by_name = {
                        str(a.get("name")): a for a in assets if a.get("name")
                    }

                    manifest_name = (
                        "catalog.json"
                        if "catalog.json" in assets_by_name
                        else (
                            "plugin.json" if "plugin.json" in assets_by_name else None
                        )
                    )
                    if manifest_name is not None:
                        asset_url = str(
                            assets_by_name[manifest_name].get("url")
                            or assets_by_name[manifest_name].get(
                                "browser_download_url", ""
                            )
                        )
                        self._validate_url(asset_url)
                        async with session.get(
                            asset_url,
                            headers=_github_headers(
                                token=token, accept="application/octet-stream"
                            ),
                        ) as manifest_resp:
                            if manifest_resp.status >= 400:
                                raise UserInputError(
                                    f"Failed to download {manifest_name} from release {tag_name}."
                                )
                            manifest_data = json.loads(await manifest_resp.text())
                        raw_items = (
                            manifest_data.get("items")
                            or manifest_data.get("plugins", [])
                            if isinstance(manifest_data, dict)
                            and ("items" in manifest_data or "plugins" in manifest_data)
                            else (
                                [manifest_data]
                                if isinstance(manifest_data, dict)
                                else manifest_data
                            )
                        )
                        entries = _parse_github_manifest_items(
                            raw_items,
                            repo_slug=repo_slug,
                            default_ref=tag_name,
                            release_assets_by_name=assets_by_name,
                            release_notes=notes,
                        )
                        return SourceFetchResult(entries=entries, etag=resp_etag)

                    # No manifest asset: build entries directly from .zip / .py release assets.
                    plugin_assets = [
                        a
                        for a in assets
                        if str(a.get("name", "")).lower().endswith((".zip", ".py"))
                    ]
                    if plugin_assets:
                        entries = []
                        for asset in plugin_assets:
                            asset_name = str(asset["name"])
                            pid = _slug_to_plugin_id(Path(asset_name).stem)
                            asset_url = str(
                                asset.get("url")
                                or asset.get("browser_download_url", "")
                            )
                            entries.append(
                                CatalogPluginEntry(
                                    plugin_id=pid,
                                    name=str(release.get("name") or pid),
                                    version=tag_name.lstrip("vV") or tag_name,
                                    description=(
                                        (notes or "").splitlines()[0] if notes else ""
                                    ),
                                    author=repo_slug.split("/", 1)[0],
                                    artifact=asset_url,
                                    artifact_type=(
                                        "zip"
                                        if asset_name.lower().endswith(".zip")
                                        else "py"
                                    ),
                                    ref=tag_name,
                                    repository=f"https://github.com/{repo_slug}",
                                    release_notes=notes,
                                )
                            )
                        return SourceFetchResult(entries=entries, etag=resp_etag)

            # 2. Branch/tag fallback (or explicit source.ref).
            ref = source.ref
            if not ref:
                repo_url = f"{self.api_base_url}/repos/{repo_slug}"
                status, repo_meta, _ = await self._request_json(
                    session, repo_url, token=token
                )
                if status != 200 or not isinstance(repo_meta, dict):
                    raise UserInputError(
                        f"GitHub repository '{repo_slug}' was not found or is inaccessible."
                    )
                ref = str(repo_meta.get("default_branch") or "main")

            manifest_candidates = (
                ("catalog.json", "plugin.json")
                if mode == "catalog"
                else ("plugin.json", "catalog.json")
            )
            for manifest_file in manifest_candidates:
                status, manifest_data, resp_etag = await self._fetch_contents_json(
                    session, repo_slug, manifest_file, ref, token=token, etag=etag
                )
                if status == 304:
                    return SourceFetchResult(not_modified=True, etag=resp_etag or etag)
                if status == 200 and manifest_data is not None:
                    raw_items = (
                        manifest_data.get("items") or manifest_data.get("plugins", [])
                        if isinstance(manifest_data, dict)
                        and ("items" in manifest_data or "plugins" in manifest_data)
                        else (
                            [manifest_data]
                            if isinstance(manifest_data, dict)
                            else manifest_data
                        )
                    )
                    entries = _parse_github_manifest_items(
                        raw_items,
                        repo_slug=repo_slug,
                        default_ref=ref,
                    )
                    return SourceFetchResult(entries=entries, etag=resp_etag)

            if mode == "repo":
                repo_name = repo_slug.split("/", 1)[1]
                pid = _slug_to_plugin_id(repo_name)
                return SourceFetchResult(
                    entries=[
                        CatalogPluginEntry(
                            plugin_id=pid,
                            name=repo_name,
                            version=ref,
                            description=f"Plugin from GitHub repository {repo_slug} ({ref})",
                            author=repo_slug.split("/", 1)[0],
                            artifact=f"zipball:{ref}",
                            artifact_type="zip",
                            ref=ref,
                            repository=f"https://github.com/{repo_slug}",
                        )
                    ],
                    etag=None,
                )

            raise UserInputError(
                f"GitHub catalog '{repo_slug}' (ref '{ref}') does not contain a catalog.json or plugin.json."
            )

    async def download_artifact(
        self,
        source: "MarketplaceSource",
        entry: CatalogPluginEntry,
        dest_dir: Path,
        *,
        token: str | None = None,
        max_bytes: int | None = None,
    ) -> DownloadedArtifact:
        repo_slug = validate_github_repo(source.location)
        if entry.kind == "theme":
            from ...web.routers.themes import _validate_theme_stem

            plugin_id = _validate_theme_stem(entry.plugin_id)
        else:
            plugin_id = validate_plugin_identifier(entry.plugin_id)
        timeout = aiohttp.ClientTimeout(total=max(self.timeout_seconds, 60.0))

        async with aiohttp.ClientSession(timeout=timeout) as session:
            artifact = entry.artifact
            if artifact.startswith(("https://", "http://")):
                ext = (
                    ".css"
                    if entry.artifact_type == "css"
                    else (".zip" if entry.artifact_type == "zip" else ".py")
                )
                filename = f"{plugin_id}{ext}"
                target = dest_dir / filename
                await self._download_stream(
                    session,
                    artifact,
                    target,
                    token=token,
                    accept="application/octet-stream",
                    max_bytes=max_bytes,
                )
            elif artifact.startswith("contents:"):
                spec = artifact[len("contents:") :]
                rel_path, _, ref = spec.rpartition("@")
                if not rel_path:
                    rel_path, ref = spec, (entry.ref or source.ref or "HEAD")
                ext = (
                    ".css"
                    if rel_path.lower().endswith(".css")
                    else (".zip" if rel_path.lower().endswith(".zip") else ".py")
                )
                filename = f"{plugin_id}{ext}"
                target = dest_dir / filename
                url = f"{self.api_base_url}/repos/{repo_slug}/contents/{rel_path.lstrip('/')}?ref={ref}"
                await self._download_stream(
                    session,
                    url,
                    target,
                    token=token,
                    accept="application/vnd.github.raw+json",
                    max_bytes=max_bytes,
                )
            elif artifact.startswith(("zipball:", "subdir:")):
                if artifact.startswith("zipball:"):
                    subdir = None
                    ref = (
                        artifact[len("zipball:") :] or entry.ref or source.ref or "HEAD"
                    )
                else:
                    spec = artifact[len("subdir:") :]
                    subdir, _, ref = spec.rpartition("@")
                    if not subdir:
                        subdir, ref = spec, (entry.ref or source.ref or "HEAD")
                raw_zip = dest_dir / f"{plugin_id}_raw.zip"
                url = f"{self.api_base_url}/repos/{repo_slug}/zipball/{ref}"
                await self._download_stream(
                    session,
                    url,
                    raw_zip,
                    token=token,
                    accept="application/vnd.github+json",
                    max_bytes=max_bytes,
                )
                filename = f"{plugin_id}.zip"
                target = dest_dir / filename
                await run_in_thread(
                    _repack_zipball, raw_zip, target, plugin_id, subdir=subdir
                )
                raw_zip.unlink(missing_ok=True)
            else:
                raise UserInputError(
                    f"Unsupported GitHub artifact descriptor: {artifact!r}"
                )

        if entry.sha256:
            digest = await run_in_thread(verify_sha256, target, entry.sha256)
        else:
            digest = await run_in_thread(compute_sha256, target)

        return DownloadedArtifact(
            filename=filename,
            path=target,
            sha256=digest,
            resolved_ref=entry.ref or source.ref,
        )
