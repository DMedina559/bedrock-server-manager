"""GitHub repository and release marketplace source provider."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlparse
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

import aiohttp

from ...error import UserInputError
from ...filesystem.operations import FileSizeLimitError, validate_archive
from ...foundation.concurrency import run_in_thread
from ...plugins.host.installer import (
    MAX_PLUGIN_ARCHIVE_ENTRIES,
    MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES,
    validate_plugin_identifier,
)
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
    ItemKind,
    SourceFetchResult,
    SourceMode,
    SourceSnapshot,
    sanitize_preview_colors,
)
from ..security import (
    compute_sha256,
    validate_git_ref,
    validate_github_repo,
    validate_relative_repo_path,
    validate_remote_url,
    verify_sha256,
)
from .base import MarketplaceSourceProvider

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


def _extract_github_error_message(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8", errors="replace"))
        if isinstance(payload, dict) and isinstance(payload.get("message"), str):
            return str(payload["message"])[:200]
    except ValueError:
        pass
    text = body.decode("utf-8", errors="replace").strip()
    return text[:200] if text else "unexpected error"


def _scoped_etag_value(stored_etag: str | None, scope: str) -> str | None:
    """Return the raw HTTP ETag only when it matches ``scope`` (or is legacy unscoped)."""
    if not stored_etag:
        return None
    prefix = f"{scope}|"
    if stored_etag.startswith(prefix):
        return stored_etag[len(prefix) :]
    # Backwards compatibility for unscoped ETags already persisted before scoping.
    if "|" not in stored_etag:
        return stored_etag
    return None


def _wrap_scoped_etag(scope: str, raw_etag: str | None) -> str | None:
    if not raw_etag:
        return None
    return f"{scope}|{raw_etag}"


def _parse_github_manifest_items(
    raw_pairs: list[tuple[dict[str, Any], ItemKind]],
    *,
    repo_slug: str,
    default_ref: str | None,
    validate_url_fn: Any,
    release_assets_by_name: dict[str, dict[str, Any]] | None = None,
    release_notes: str | None = None,
) -> list[CatalogPluginEntry]:
    entries: list[CatalogPluginEntry] = []
    for raw, default_kind in raw_pairs:
        kind = normalize_item_kind(raw.get("kind"), default_kind)
        plugin_id = str(raw.get("plugin_id") or raw.get("id") or "").strip()
        if not plugin_id:
            continue
        validate_item_id(plugin_id, kind)

        artifact_raw = str(raw.get("artifact") or "").strip()
        artifact_type_raw = raw.get("artifact_type")
        ref_raw = str(raw.get("ref") or default_ref or "").strip()
        ref = validate_git_ref(ref_raw) if ref_raw else None

        if release_assets_by_name and artifact_raw in release_assets_by_name:
            asset = release_assets_by_name[artifact_raw]
            artifact = str(asset.get("url") or asset.get("browser_download_url") or "")
            if not artifact:
                continue
            validate_url_fn(artifact)
            inferred_type: ArtifactType = (
                "zip"
                if artifact_raw.lower().endswith(".zip")
                else ("css" if artifact_raw.lower().endswith(".css") else "py")
            )
        elif artifact_raw.startswith(("https://", "http://")):
            artifact = validate_url_fn(artifact_raw)
            url_path_lower = urlparse(artifact).path.lower()
            inferred_type = (
                "zip"
                if url_path_lower.endswith(".zip")
                else ("css" if url_path_lower.endswith(".css") else "py")
            )
        elif artifact_raw:
            rel_path = validate_relative_repo_path(artifact_raw)
            if rel_path.lower().endswith((".py", ".zip", ".css")):
                artifact = f"contents:{rel_path}"
                inferred_type = (
                    "zip"
                    if rel_path.lower().endswith(".zip")
                    else ("css" if rel_path.lower().endswith(".css") else "py")
                )
            else:
                artifact = f"subdir:{rel_path}"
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
                plugin_api_version=(
                    str(raw["plugin_api_version"])
                    if raw.get("plugin_api_version") is not None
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
    return deduplicate_entries(entries)


def _repack_zipball(
    raw_zip: Path,
    dest_zip: Path,
    plugin_id: str,
    *,
    subdir: str | None = None,
    max_uncompressed_bytes: int = MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES,
) -> None:
    """Extract target package from a GitHub zipball and repack as ``<plugin_id>/...``."""
    subdir_parts: tuple[str, ...] = ()
    if subdir:
        safe_subdir = validate_relative_repo_path(subdir)
        subdir_parts = PurePosixPath(safe_subdir).parts

    try:
        with ZipFile(raw_zip) as src_archive:
            validate_archive(
                src_archive,
                max_entries=MAX_PLUGIN_ARCHIVE_ENTRIES,
                max_total_bytes=max_uncompressed_bytes,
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

            total_decompressed = 0
            with ZipFile(dest_zip, "w", compression=ZIP_DEFLATED) as dst_archive:
                for info, rel in members:
                    arcname = f"{plugin_id}/{'/'.join(rel)}"
                    with (
                        src_archive.open(info, "r") as src_stream,
                        dst_archive.open(arcname, "w") as dst_stream,
                    ):
                        while chunk := src_stream.read(64 * 1024):
                            total_decompressed += len(chunk)
                            if total_decompressed > max_uncompressed_bytes:
                                raise FileSizeLimitError(
                                    f"GitHub archive uncompressed size exceeds limit ({max_uncompressed_bytes} bytes)."
                                )
                            dst_stream.write(chunk)
    except BadZipFile as error:
        raise UserInputError(
            f"Downloaded GitHub archive is not a valid ZIP: {error}"
        ) from error


class GitHubSourceProvider(MarketplaceSourceProvider):
    """Fetch marketplace catalogs and artifacts from public or private GitHub repositories."""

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

    @property
    def _allowed_hosts(self) -> frozenset[str] | None:
        return None if self.allow_insecure_local else _GITHUB_ALLOWED_HOSTS

    def _validate_url(self, url: str) -> str:
        return validate_remote_url(
            url,
            allowed_hosts=self._allowed_hosts,
            allow_insecure_local=self.allow_insecure_local,
        )

    def _is_repo_api_url(self, url: str, repo_slug: str) -> bool:
        """Return True only when ``url`` targets the configured ``repo_slug`` API namespace."""
        base = urlparse(self.api_base_url)
        target = urlparse(url)
        if (
            target.scheme.lower() != base.scheme.lower()
            or (target.hostname or "").lower().rstrip(".")
            != (base.hostname or "").lower().rstrip(".")
            or target.port != base.port
        ):
            return False
        base_prefix = base.path.rstrip("/")
        repo_prefix = f"{base_prefix}/repos/{repo_slug}"
        path = target.path
        return path == repo_prefix or path.startswith(f"{repo_prefix}/")

    async def _request_json(
        self,
        session: aiohttp.ClientSession,
        url: str,
        *,
        repo_slug: str,
        token: str | None,
        etag: str | None = None,
    ) -> tuple[int, Any, str | None]:
        status, body, headers = await safe_get_bytes(
            session,
            url,
            headers=_github_headers(token=token, etag=etag),
            allowed_hosts=self._allowed_hosts,
            allow_insecure_local=self.allow_insecure_local,
            auth_allowed_check=lambda u: self._is_repo_api_url(u, repo_slug),
            max_bytes=MAX_CATALOG_RESPONSE_BYTES,
        )
        resp_etag = headers.get("ETag")
        if status == 304:
            return 304, None, resp_etag or etag
        if status == 404:
            return 404, None, resp_etag
        if status in {401, 403}:
            detail = _extract_github_error_message(body)
            raise UserInputError(
                f"GitHub API authentication/permission error ({status}): {detail}"
            )
        if status >= 400:
            detail = _extract_github_error_message(body)
            raise UserInputError(f"GitHub API request failed ({status}): {detail}")
        try:
            data = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as error:
            raise UserInputError(
                f"GitHub API did not return valid JSON: {error}"
            ) from error
        return status, data, resp_etag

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
        safe_path = validate_relative_repo_path(file_path)
        safe_ref = validate_git_ref(ref)
        encoded_path = quote(safe_path, safe="/")
        encoded_ref = quote(safe_ref, safe="")
        url = f"{self.api_base_url}/repos/{repo_slug}/contents/{encoded_path}?ref={encoded_ref}"
        status, body, headers = await safe_get_bytes(
            session,
            url,
            headers=_github_headers(
                token=token,
                accept="application/vnd.github.raw+json",
                etag=etag,
            ),
            allowed_hosts=self._allowed_hosts,
            allow_insecure_local=self.allow_insecure_local,
            auth_allowed_check=lambda u: self._is_repo_api_url(u, repo_slug),
            max_bytes=MAX_CATALOG_RESPONSE_BYTES,
        )
        resp_etag = headers.get("ETag")
        if status == 304:
            return 304, None, resp_etag or etag
        if status == 404:
            return 404, None, resp_etag
        if status in {401, 403}:
            detail = _extract_github_error_message(body)
            raise UserInputError(
                f"GitHub API authentication/permission error ({status}): {detail}"
            )
        if status >= 400:
            detail = _extract_github_error_message(body)
            raise UserInputError(f"GitHub API request failed ({status}): {detail}")

        try:
            parsed = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as error:
            raise UserInputError(
                f"Invalid JSON in '{file_path}' from GitHub repo '{repo_slug}': {error}"
            ) from error

        # Support legacy/mock GitHub Contents API JSON envelopes ({content: base64, encoding: "base64"}).
        if (
            isinstance(parsed, dict)
            and parsed.get("encoding") == "base64"
            and isinstance(parsed.get("content"), str)
        ):
            try:
                decoded = base64.b64decode(parsed["content"]).decode("utf-8-sig")
                return 200, json.loads(decoded), resp_etag
            except (ValueError, UnicodeDecodeError) as error:
                raise UserInputError(
                    f"Invalid JSON in '{file_path}' from GitHub repo '{repo_slug}': {error}"
                ) from error

        return 200, parsed, resp_etag

    async def fetch_catalog(
        self,
        source: SourceSnapshot,
        *,
        token: str | None = None,
        etag: str | None = None,
    ) -> SourceFetchResult:
        repo_slug = validate_github_repo(source.location)
        mode: SourceMode = source.mode
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)

        async with create_validated_session(
            timeout=timeout,
            allowed_hosts=self._allowed_hosts,
            allow_insecure_local=self.allow_insecure_local,
        ) as session:
            # 1. Releases-first when no explicit branch/ref pin is configured.
            if not source.ref:
                rel_scope = "release"
                rel_url = f"{self.api_base_url}/repos/{repo_slug}/releases/latest"
                status, release, resp_etag = await self._request_json(
                    session,
                    rel_url,
                    repo_slug=repo_slug,
                    token=token,
                    etag=_scoped_etag_value(etag, rel_scope),
                )
                if status == 304:
                    return SourceFetchResult(
                        not_modified=True,
                        etag=_wrap_scoped_etag(rel_scope, resp_etag) or etag,
                    )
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
                        m_status, m_body, _ = await safe_get_bytes(
                            session,
                            asset_url,
                            headers=_github_headers(
                                token=token, accept="application/octet-stream"
                            ),
                            allowed_hosts=self._allowed_hosts,
                            allow_insecure_local=self.allow_insecure_local,
                            auth_allowed_check=lambda u: self._is_repo_api_url(
                                u, repo_slug
                            ),
                            max_bytes=MAX_CATALOG_RESPONSE_BYTES,
                        )
                        if m_status >= 400:
                            raise UserInputError(
                                f"Failed to download {manifest_name} from release {tag_name} (HTTP {m_status})."
                            )
                        try:
                            manifest_data = json.loads(m_body.decode("utf-8-sig"))
                        except (UnicodeDecodeError, ValueError) as error:
                            raise UserInputError(
                                f"Invalid JSON in release {manifest_name}: {error}"
                            ) from error
                        raw_pairs = extract_manifest_items(manifest_data)
                        entries = _parse_github_manifest_items(
                            raw_pairs,
                            repo_slug=repo_slug,
                            default_ref=tag_name,
                            validate_url_fn=self._validate_url,
                            release_assets_by_name=assets_by_name,
                            release_notes=notes,
                        )
                        return SourceFetchResult(
                            entries=entries,
                            etag=_wrap_scoped_etag(rel_scope, resp_etag),
                        )

                    # No manifest asset: build entries directly from .zip / .py / .css release assets.
                    item_assets = [
                        a
                        for a in assets
                        if str(a.get("name", ""))
                        .lower()
                        .endswith((".zip", ".py", ".css"))
                    ]
                    if item_assets:
                        asset_entries: list[CatalogPluginEntry] = []
                        single_asset = len(item_assets) == 1
                        for asset in item_assets:
                            asset_name = str(asset["name"])
                            lower_name = asset_name.lower()
                            is_theme = lower_name.endswith(".css")
                            kind: ItemKind = "theme" if is_theme else "plugin"
                            stem = Path(asset_name).stem
                            try:
                                pid = (
                                    validate_item_id(stem, "theme")
                                    if is_theme
                                    else _slug_to_plugin_id(stem)
                                )
                            except UserInputError:
                                continue
                            asset_url = str(
                                asset.get("url")
                                or asset.get("browser_download_url", "")
                            )
                            if not asset_url:
                                continue
                            self._validate_url(asset_url)
                            art_type: ArtifactType = (
                                "css"
                                if is_theme
                                else ("zip" if lower_name.endswith(".zip") else "py")
                            )
                            display_name = (
                                str(release.get("name") or pid)
                                if single_asset
                                else stem
                            )
                            asset_entries.append(
                                CatalogPluginEntry(
                                    kind=kind,
                                    plugin_id=pid,
                                    name=display_name,
                                    version=tag_name.lstrip("vV") or tag_name,
                                    description=(
                                        (notes or "").splitlines()[0] if notes else ""
                                    ),
                                    author=repo_slug.split("/", 1)[0],
                                    artifact=asset_url,
                                    artifact_type=art_type,
                                    ref=tag_name,
                                    repository=f"https://github.com/{repo_slug}",
                                    release_notes=notes,
                                )
                            )
                        if asset_entries:
                            return SourceFetchResult(
                                entries=deduplicate_entries(asset_entries),
                                etag=_wrap_scoped_etag(rel_scope, resp_etag),
                            )

            # 2. Branch/tag fallback (or explicit source.ref).
            ref = validate_git_ref(source.ref) if source.ref else None
            if not ref:
                repo_url = f"{self.api_base_url}/repos/{repo_slug}"
                status, repo_meta, _ = await self._request_json(
                    session, repo_url, repo_slug=repo_slug, token=token
                )
                if status != 200 or not isinstance(repo_meta, dict):
                    raise UserInputError(
                        f"GitHub repository '{repo_slug}' was not found or is inaccessible."
                    )
                ref = validate_git_ref(str(repo_meta.get("default_branch") or "main"))

            manifest_candidates = (
                ("catalog.json", "plugin.json")
                if mode == "catalog"
                else ("plugin.json", "catalog.json")
            )
            for manifest_file in manifest_candidates:
                file_scope = f"contents:{manifest_file}:{ref}"
                status, manifest_data, resp_etag = await self._fetch_contents_json(
                    session,
                    repo_slug,
                    manifest_file,
                    ref,
                    token=token,
                    etag=_scoped_etag_value(etag, file_scope),
                )
                if status == 304:
                    return SourceFetchResult(
                        not_modified=True,
                        etag=_wrap_scoped_etag(file_scope, resp_etag) or etag,
                    )
                if status == 200 and manifest_data is not None:
                    raw_pairs = extract_manifest_items(manifest_data)
                    entries = _parse_github_manifest_items(
                        raw_pairs,
                        repo_slug=repo_slug,
                        default_ref=ref,
                        validate_url_fn=self._validate_url,
                    )
                    return SourceFetchResult(
                        entries=entries,
                        etag=_wrap_scoped_etag(file_scope, resp_etag),
                    )

            if mode == "repo":
                # Best-effort commit SHA resolution so branch-tracked repos detect new commits.
                resolved_ref = ref
                try:
                    encoded_ref = quote(ref, safe="")
                    commit_url = (
                        f"{self.api_base_url}/repos/{repo_slug}/commits/{encoded_ref}"
                    )
                    c_status, commit_meta, _ = await self._request_json(
                        session, commit_url, repo_slug=repo_slug, token=token
                    )
                    if (
                        c_status == 200
                        and isinstance(commit_meta, dict)
                        and isinstance(commit_meta.get("sha"), str)
                        and commit_meta["sha"].strip()
                    ):
                        resolved_ref = commit_meta["sha"].strip()[:12]
                except Exception:
                    pass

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
                            ref=resolved_ref,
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
        source: SourceSnapshot,
        entry: CatalogPluginEntry,
        dest_dir: Path,
        *,
        token: str | None = None,
        max_bytes: int | None = None,
    ) -> DownloadedArtifact:
        repo_slug = validate_github_repo(source.location)
        plugin_id = validate_item_id(entry.plugin_id, entry.kind)
        timeout = aiohttp.ClientTimeout(total=max(self.timeout_seconds, 60.0))

        async with create_validated_session(
            timeout=timeout,
            allowed_hosts=self._allowed_hosts,
            allow_insecure_local=self.allow_insecure_local,
        ) as session:
            artifact = entry.artifact
            if artifact.startswith(("https://", "http://")):
                ext = (
                    ".css"
                    if entry.artifact_type == "css"
                    else (".zip" if entry.artifact_type == "zip" else ".py")
                )
                filename = f"{plugin_id}{ext}"
                target = dest_dir / filename
                await safe_download_to_file(
                    session,
                    artifact,
                    target,
                    headers=_github_headers(
                        token=token, accept="application/octet-stream"
                    ),
                    allowed_hosts=self._allowed_hosts,
                    allow_insecure_local=self.allow_insecure_local,
                    auth_allowed_check=lambda u: self._is_repo_api_url(u, repo_slug),
                    max_bytes=max_bytes,
                    error_prefix="GitHub artifact download",
                )
            elif artifact.startswith("contents:"):
                spec = artifact[len("contents:") :]
                # Support both new ("contents:<rel_path>") and legacy ("contents:<rel_path>@<ref>") formats.
                if "@" in spec and not entry.ref:
                    rel_raw, _, ref_raw = spec.rpartition("@")
                else:
                    rel_raw = spec.rpartition("@")[0] if "@" in spec else spec
                    ref_raw = entry.ref or source.ref or "HEAD"
                rel_path = validate_relative_repo_path(rel_raw)
                ref = validate_git_ref(ref_raw or "HEAD")
                ext = (
                    ".css"
                    if rel_path.lower().endswith(".css")
                    else (".zip" if rel_path.lower().endswith(".zip") else ".py")
                )
                filename = f"{plugin_id}{ext}"
                target = dest_dir / filename
                encoded_path = quote(rel_path, safe="/")
                encoded_ref = quote(ref, safe="")
                url = f"{self.api_base_url}/repos/{repo_slug}/contents/{encoded_path}?ref={encoded_ref}"
                await safe_download_to_file(
                    session,
                    url,
                    target,
                    headers=_github_headers(
                        token=token, accept="application/vnd.github.raw+json"
                    ),
                    allowed_hosts=self._allowed_hosts,
                    allow_insecure_local=self.allow_insecure_local,
                    auth_allowed_check=lambda u: self._is_repo_api_url(u, repo_slug),
                    max_bytes=max_bytes,
                    error_prefix="GitHub artifact download",
                )
            elif artifact.startswith(("zipball:", "subdir:")):
                if artifact.startswith("zipball:"):
                    subdir = None
                    ref_raw = (
                        artifact[len("zipball:") :] or entry.ref or source.ref or "HEAD"
                    )
                else:
                    spec = artifact[len("subdir:") :]
                    if "@" in spec and not entry.ref:
                        subdir_raw, _, ref_raw = spec.rpartition("@")
                    else:
                        subdir_raw = spec.rpartition("@")[0] if "@" in spec else spec
                        ref_raw = entry.ref or source.ref or "HEAD"
                    subdir = validate_relative_repo_path(subdir_raw)
                ref = validate_git_ref(ref_raw or "HEAD")
                raw_zip = dest_dir / f"{plugin_id}_raw.zip"
                encoded_ref = quote(ref, safe="")
                url = f"{self.api_base_url}/repos/{repo_slug}/zipball/{encoded_ref}"
                await safe_download_to_file(
                    session,
                    url,
                    raw_zip,
                    headers=_github_headers(
                        token=token, accept="application/vnd.github+json"
                    ),
                    allowed_hosts=self._allowed_hosts,
                    allow_insecure_local=self.allow_insecure_local,
                    auth_allowed_check=lambda u: self._is_repo_api_url(u, repo_slug),
                    max_bytes=max_bytes,
                    error_prefix="GitHub artifact download",
                )
                filename = f"{plugin_id}.zip"
                target = dest_dir / filename
                await run_in_thread(
                    _repack_zipball, raw_zip, target, plugin_id, subdir=subdir
                )
                raw_zip.unlink(missing_ok=True)
                if max_bytes is not None and target.stat().st_size > max_bytes:
                    raise FileSizeLimitError(
                        f"Repacked artifact exceeds maximum allowed size of {max_bytes} bytes."
                    )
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
