"""Local filesystem marketplace source provider."""

from __future__ import annotations

import ast
import json
import logging
import os
import shutil
from pathlib import Path, PurePosixPath
from typing import Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from ...error import UserInputError
from ...filesystem.operations import FileSizeLimitError, validate_archive
from ...foundation.concurrency import run_in_thread
from ...plugins.host.installer import (
    MAX_PLUGIN_ARCHIVE_ENTRIES,
    MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES,
    validate_plugin_identifier,
)
from ...plugins.sdk.scopes import PluginScope
from ..catalog import (
    deduplicate_entries,
    extract_manifest_items,
    normalize_item_kind,
    validate_item_id,
)
from ..models import (
    ArtifactType,
    CatalogPluginEntry,
    DownloadedArtifact,
    ItemKind,
    SourceFetchResult,
    SourceMode,
    SourceSnapshot,
    extract_theme_palette_from_css,
    sanitize_preview_colors,
)
from ..security import compute_sha256, validate_local_directory, verify_sha256
from .base import MarketplaceSourceProvider

logger = logging.getLogger(__name__)

_IGNORED_FILENAMES = frozenset({"setup.py", "conftest.py", "__init__.py"})
_IGNORED_DIR_NAMES = frozenset({"__pycache__", ".git", ".venv", "venv", "node_modules"})
_MAX_LOCAL_MANIFEST_BYTES = 5 * 1024 * 1024  # 5 MiB
_MAX_ZIP_MANIFEST_BYTES = 256 * 1024  # 256 KiB
_MAX_THEME_CSS_PREVIEW_BYTES = 2 * 1024 * 1024  # 2 MiB


def _read_bounded_text(path: Path, max_bytes: int) -> str:
    if path.is_symlink():
        raise UserInputError(f"Symlink file is not allowed: {path.name!r}")
    size = path.stat().st_size
    if size > max_bytes:
        raise FileSizeLimitError(
            f"File '{path.name}' exceeds maximum allowed size of {max_bytes} bytes."
        )
    return path.read_text(encoding="utf-8-sig")


def _extract_ast_plugin_metadata(py_path: Path) -> dict[str, Any]:
    """Statically inspect a Python file's AST for PluginBase class metadata."""
    try:
        source = _read_bounded_text(py_path, _MAX_LOCAL_MANIFEST_BYTES)
        tree = ast.parse(source, filename=str(py_path))
    except (
        OSError,
        UnicodeDecodeError,
        SyntaxError,
        FileSizeLimitError,
        UserInputError,
    ):
        return {}

    module_consts: dict[str, Any] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            try:
                val = ast.literal_eval(stmt.value)
            except (ValueError, TypeError):
                continue
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    module_consts[target.id] = val
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.value is not None
        ):
            try:
                module_consts[stmt.target.id] = ast.literal_eval(stmt.value)
            except (ValueError, TypeError):
                continue

    scope_members = {
        name: member.value for name, member in PluginScope.__members__.items()
    }

    def _eval_node(node: ast.AST) -> Any:
        try:
            return ast.literal_eval(node)
        except (ValueError, TypeError):
            pass
        if isinstance(node, ast.Name):
            return module_consts.get(node.id)
        if isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "PluginScope"
                and node.attr in scope_members
            ):
                return scope_members[node.attr]
            return None
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            items: list[Any] = []
            for elt in node.elts:
                resolved = _eval_node(elt)
                if resolved is not None:
                    items.append(resolved)
            return items
        return None

    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        base_names = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                base_names.append(base.id)
            elif isinstance(base, ast.Attribute):
                base_names.append(base.attr)
        if "PluginBase" not in base_names:
            continue

        meta: dict[str, Any] = {}
        doc = ast.get_docstring(node)
        if doc:
            meta["description"] = doc.strip()

        detected_categories: set[str] = set()
        if "plugin-json-ui" in source:
            detected_categories.add("custom-ui")
        if "APIRouter" in source or "create_router(" in source:
            detected_categories.add("api-routes")

        for stmt in node.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if not isinstance(target, ast.Name):
                        continue
                    if target.id in {
                        "name",
                        "version",
                        "plugin_api_version",
                        "author",
                        "description",
                        "permissions",
                        "license",
                        "categories",
                    }:
                        val = _eval_node(stmt.value)
                        if val is not None:
                            meta[target.id] = val
                    if target.id in {"router", "routers"}:
                        detected_categories.add("api-routes")
                    elif target.id == "static_mounts":
                        detected_categories.add("custom-ui")
                    elif target.id in {
                        "settings_model",
                        "global_settings_model",
                        "server_settings_model",
                    }:
                        detected_categories.add("settings")
                    elif target.id == "credentials_model":
                        detected_categories.add("credentials")
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                if (
                    stmt.target.id
                    in {
                        "name",
                        "version",
                        "plugin_api_version",
                        "author",
                        "description",
                        "permissions",
                        "license",
                        "categories",
                    }
                    and stmt.value is not None
                ):
                    val = _eval_node(stmt.value)
                    if val is not None:
                        meta[stmt.target.id] = val
                if stmt.target.id in {"router", "routers"}:
                    detected_categories.add("api-routes")
                elif stmt.target.id == "static_mounts":
                    detected_categories.add("custom-ui")
                elif stmt.target.id in {
                    "settings_model",
                    "global_settings_model",
                    "server_settings_model",
                }:
                    detected_categories.add("settings")
                elif stmt.target.id == "credentials_model":
                    detected_categories.add("credentials")
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in stmt.decorator_list:
                    dec_name = None
                    if isinstance(dec, ast.Call):
                        if isinstance(dec.func, ast.Name):
                            dec_name = dec.func.id
                        elif isinstance(dec.func, ast.Attribute):
                            dec_name = dec.func.attr
                    elif isinstance(dec, ast.Name):
                        dec_name = dec.id
                    elif isinstance(dec, ast.Attribute):
                        dec_name = dec.attr
                    if dec_name == "scheduled_task":
                        detected_categories.add("scheduled-tasks")
                    elif dec_name == "task_loop":
                        detected_categories.add("background-tasks")
                    elif dec_name == "app_event":
                        detected_categories.add("events")
                    elif dec_name == "diagnostic_provider":
                        detected_categories.add("diagnostics")
                    elif dec_name == "data_provider":
                        detected_categories.add("data-provider")
                    elif dec_name == "player_profile_provider":
                        detected_categories.add("player-profile")

        explicit_cats = meta.get("categories")
        if isinstance(explicit_cats, list):
            detected_categories.update(str(c) for c in explicit_cats if c)
        meta["categories"] = sorted(detected_categories)
        return meta
    return {}


def _infer_artifact_type(path: Path) -> ArtifactType:
    if path.is_dir():
        return "directory"
    suffix = path.suffix.lower()
    if suffix == ".zip":
        return "zip"
    if suffix == ".css":
        return "css"
    return "py"


def _resolve_safe_path(root: Path, relative_path: str) -> Path:
    root_resolved = root.resolve()
    raw = (relative_path or "").strip()
    if not raw or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise UserInputError(f"Invalid marketplace artifact path '{relative_path}'.")
    candidate = root_resolved / raw
    # Reject symlinks at any segment between root and candidate.
    if raw != ".":
        current = root_resolved
        for part in Path(raw).parts:
            if part in {"", "."}:
                continue
            current = current / part
            if current.is_symlink():
                raise UserInputError(
                    f"Marketplace artifact path '{relative_path}' must not contain symlinks."
                )
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root_resolved):
        raise UserInputError(
            f"Marketplace artifact path '{relative_path}' escapes source directory."
        )
    if not resolved.exists():
        raise UserInputError(
            f"Marketplace artifact '{relative_path}' does not exist in source directory."
        )
    return resolved


def _parse_manifest_entry(
    raw: dict[str, Any],
    root: Path,
    *,
    default_artifact: str | None = None,
    default_kind: ItemKind = "plugin",
) -> CatalogPluginEntry:
    kind = normalize_item_kind(raw.get("kind"), default_kind)
    plugin_id = str(raw.get("plugin_id") or raw.get("id") or "").strip()
    if not plugin_id:
        raise UserInputError("Manifest entry is missing 'id' / 'plugin_id'.")
    validate_item_id(plugin_id, kind)

    artifact_rel = str(raw.get("artifact") or default_artifact or "").strip()
    if not artifact_rel:
        raise UserInputError(f"Manifest entry for '{plugin_id}' is missing 'artifact'.")
    resolved = _resolve_safe_path(root, artifact_rel)
    raw_artifact_type = raw.get("artifact_type")
    artifact_type: ArtifactType = (
        raw_artifact_type
        if raw_artifact_type in {"py", "zip", "directory", "css"}
        else _infer_artifact_type(resolved)
    )

    permissions_raw = raw.get("permissions") or []
    permissions = (
        [str(p) for p in permissions_raw] if isinstance(permissions_raw, list) else []
    )
    tags_raw = raw.get("tags") or []
    tags = [str(t) for t in tags_raw] if isinstance(tags_raw, list) else []
    cats_raw = raw.get("categories") or []
    categories = [str(c) for c in cats_raw] if isinstance(cats_raw, list) else []

    preview_colors = sanitize_preview_colors(raw.get("preview_colors"))
    if not preview_colors and kind == "theme" and resolved.is_file():
        try:
            preview_colors = extract_theme_palette_from_css(
                _read_bounded_text(resolved, _MAX_THEME_CSS_PREVIEW_BYTES)
            )
        except (OSError, UnicodeDecodeError, FileSizeLimitError, UserInputError):
            preview_colors = {}

    return CatalogPluginEntry(
        kind=kind,
        plugin_id=plugin_id,
        name=str(raw.get("name") or plugin_id),
        version=str(raw.get("version") or "0.0.0"),
        description=str(raw.get("description") or ""),
        author=str(raw.get("author") or ""),
        artifact=artifact_rel,
        artifact_type=artifact_type,
        ref=str(raw["ref"]) if raw.get("ref") is not None else None,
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
        permissions=permissions,
        homepage=str(raw["homepage"]) if raw.get("homepage") is not None else None,
        repository=(
            str(raw["repository"]) if raw.get("repository") is not None else None
        ),
        license=str(raw["license"]) if raw.get("license") is not None else None,
        license_url=(
            str(raw["license_url"]) if raw.get("license_url") is not None else None
        ),
        categories=categories,
        tags=tags,
        release_notes=(
            str(raw["release_notes"]) if raw.get("release_notes") is not None else None
        ),
        preview_colors=preview_colors,
    )


def _discover_zip_metadata(zip_path: Path) -> tuple[str, dict[str, Any]] | None:
    """Inspect a local ZIP archive and return ``(plugin_id, manifest)`` if it is a plugin."""
    fallback_id = zip_path.stem
    try:
        with ZipFile(zip_path) as archive:
            validate_archive(
                archive,
                max_entries=MAX_PLUGIN_ARCHIVE_ENTRIES,
                max_total_bytes=MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES,
            )
            members_by_name = {
                info.filename.replace("\\", "/"): info
                for info in archive.infolist()
                if not info.is_dir()
            }
            for candidate in ("plugin.json", f"{fallback_id}/plugin.json"):
                info = members_by_name.get(candidate)
                if info is None:
                    continue
                with archive.open(info) as stream:
                    raw_bytes = stream.read(_MAX_ZIP_MANIFEST_BYTES + 1)
                if len(raw_bytes) > _MAX_ZIP_MANIFEST_BYTES:
                    return None
                data = json.loads(raw_bytes.decode("utf-8-sig"))
                if isinstance(data, dict):
                    pid = str(data.get("plugin_id") or data.get("id") or fallback_id)
                    return pid, data

            # Without plugin.json, require a valid plugin package layout (__init__.py).
            part_tuples = [PurePosixPath(name).parts for name in members_by_name]
            has_root_init = any(parts == ("__init__.py",) for parts in part_tuples)
            if has_root_init:
                return fallback_id, {}
            top_dirs = {parts[0] for parts in part_tuples if len(parts) >= 2}
            has_root_files = any(len(parts) == 1 for parts in part_tuples)
            if not has_root_files and len(top_dirs) == 1:
                only_dir = next(iter(top_dirs))
                if any(parts == (only_dir, "__init__.py") for parts in part_tuples):
                    return only_dir, {}
    except (BadZipFile, OSError, ValueError):
        return None
    return None


def _scan_local_source(root: Path, mode: SourceMode) -> list[CatalogPluginEntry]:
    catalog_file = root / "catalog.json"
    if mode == "catalog" and catalog_file.exists():
        if catalog_file.is_symlink():
            raise UserInputError(
                f"catalog.json in local source '{root}' must not be a symlink."
            )
        if catalog_file.is_file():
            try:
                payload = json.loads(
                    _read_bounded_text(catalog_file, _MAX_LOCAL_MANIFEST_BYTES)
                )
            except (OSError, ValueError, FileSizeLimitError) as error:
                raise UserInputError(
                    f"Invalid catalog.json in local source '{root}': {error}"
                ) from error
            raw_pairs = extract_manifest_items(payload)
            parsed = [
                _parse_manifest_entry(item, root, default_kind=item_kind)
                for item, item_kind in raw_pairs
            ]
            return deduplicate_entries(parsed)

    root_manifest = root / "plugin.json"
    if root_manifest.exists():
        if root_manifest.is_symlink():
            raise UserInputError(
                f"plugin.json in local source '{root}' must not be a symlink."
            )
        if root_manifest.is_file():
            try:
                payload = json.loads(
                    _read_bounded_text(root_manifest, _MAX_LOCAL_MANIFEST_BYTES)
                )
            except (OSError, ValueError, FileSizeLimitError) as error:
                raise UserInputError(
                    f"Invalid plugin.json in local source '{root}': {error}"
                ) from error
            if not isinstance(payload, dict):
                raise UserInputError("plugin.json must contain a JSON object.")
            default_art = "." if (root / "__init__.py").is_file() else None
            return [_parse_manifest_entry(payload, root, default_artifact=default_art)]

    if mode == "repo" and (root / "__init__.py").is_file():
        plugin_id = validate_plugin_identifier(root.name)
        meta = _extract_ast_plugin_metadata(root / "__init__.py")
        perms = meta.get("permissions")
        return [
            CatalogPluginEntry(
                plugin_id=plugin_id,
                name=str(meta.get("name") or plugin_id),
                version=str(meta.get("version") or "0.0.0"),
                description=str(meta.get("description") or ""),
                author=str(meta.get("author") or ""),
                artifact=".",
                artifact_type="directory",
                license=str(meta["license"]) if meta.get("license") else None,
                categories=[str(c) for c in (meta.get("categories") or [])],
                permissions=[str(p) for p in perms] if isinstance(perms, list) else [],
            )
        ]

    # Auto-discover standalone .py files, package dirs, and .zip archives.
    entries: list[CatalogPluginEntry] = []

    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if child.name.startswith((".", "_")) or child.name in _IGNORED_DIR_NAMES:
            continue
        if child.is_symlink():
            continue

        if child.is_file() and child.suffix.lower() == ".py":
            if child.name in _IGNORED_FILENAMES:
                continue
            try:
                plugin_id = validate_plugin_identifier(child.stem)
            except UserInputError:
                continue
            meta = _extract_ast_plugin_metadata(child)
            if not meta:
                continue
            perms = meta.get("permissions")
            entries.append(
                CatalogPluginEntry(
                    plugin_id=plugin_id,
                    name=str(meta.get("name") or plugin_id),
                    version=str(meta.get("version") or "0.0.0"),
                    description=str(meta.get("description") or ""),
                    author=str(meta.get("author") or ""),
                    artifact=child.name,
                    artifact_type="py",
                    plugin_api_version=(
                        str(meta["plugin_api_version"])
                        if meta.get("plugin_api_version") is not None
                        else None
                    ),
                    license=str(meta["license"]) if meta.get("license") else None,
                    categories=[str(c) for c in (meta.get("categories") or [])],
                    permissions=(
                        [str(p) for p in perms] if isinstance(perms, list) else []
                    ),
                )
            )
        elif child.is_dir() and (child / "__init__.py").is_file():
            sub_manifest = child / "plugin.json"
            if sub_manifest.is_file() and not sub_manifest.is_symlink():
                try:
                    raw = json.loads(
                        _read_bounded_text(sub_manifest, _MAX_LOCAL_MANIFEST_BYTES)
                    )
                    if isinstance(raw, dict):
                        entry = _parse_manifest_entry(
                            raw, root, default_artifact=child.name
                        )
                        entries.append(entry)
                        continue
                except (OSError, ValueError, UserInputError, FileSizeLimitError) as err:
                    logger.warning(
                        "Skipping invalid sub-manifest '%s': %s", sub_manifest, err
                    )
            try:
                plugin_id = validate_plugin_identifier(child.name)
            except UserInputError:
                continue
            meta = _extract_ast_plugin_metadata(child / "__init__.py")
            if not meta:
                continue
            perms = meta.get("permissions")
            entries.append(
                CatalogPluginEntry(
                    plugin_id=plugin_id,
                    name=str(meta.get("name") or plugin_id),
                    version=str(meta.get("version") or "0.0.0"),
                    description=str(meta.get("description") or ""),
                    author=str(meta.get("author") or ""),
                    artifact=child.name,
                    artifact_type="directory",
                    plugin_api_version=(
                        str(meta["plugin_api_version"])
                        if meta.get("plugin_api_version") is not None
                        else None
                    ),
                    license=str(meta["license"]) if meta.get("license") else None,
                    categories=[str(c) for c in (meta.get("categories") or [])],
                    permissions=(
                        [str(p) for p in perms] if isinstance(perms, list) else []
                    ),
                )
            )
        elif child.is_file() and child.suffix.lower() == ".zip":
            discovered = _discover_zip_metadata(child)
            if discovered is None:
                continue
            pid_raw, meta = discovered
            try:
                plugin_id = validate_plugin_identifier(pid_raw)
            except UserInputError:
                continue
            perms = meta.get("permissions")
            tags = meta.get("tags")
            entries.append(
                CatalogPluginEntry(
                    plugin_id=plugin_id,
                    name=str(meta.get("name") or plugin_id),
                    version=str(meta.get("version") or "0.0.0"),
                    description=str(meta.get("description") or ""),
                    author=str(meta.get("author") or ""),
                    artifact=child.name,
                    artifact_type="zip",
                    sha256=(
                        str(meta["sha256"]) if meta.get("sha256") is not None else None
                    ),
                    min_bsm_version=(
                        str(meta["min_bsm_version"])
                        if meta.get("min_bsm_version") is not None
                        else None
                    ),
                    plugin_api_version=(
                        str(meta["plugin_api_version"])
                        if meta.get("plugin_api_version") is not None
                        else None
                    ),
                    permissions=(
                        [str(p) for p in perms] if isinstance(perms, list) else []
                    ),
                    tags=[str(t) for t in tags] if isinstance(tags, list) else [],
                )
            )

    return deduplicate_entries(entries)


def _zip_directory(
    source_dir: Path,
    plugin_id: str,
    dest_zip: Path,
    *,
    max_entries: int = MAX_PLUGIN_ARCHIVE_ENTRIES,
    max_uncompressed_bytes: int = MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES,
) -> None:
    entry_count = 0
    total_uncompressed = 0
    with ZipFile(dest_zip, "w", compression=ZIP_DEFLATED) as archive:
        for root, dirs, files in os.walk(source_dir, followlinks=False):
            root_path = Path(root)
            dirs[:] = [
                d
                for d in dirs
                if d not in _IGNORED_DIR_NAMES
                and not d.startswith(".")
                and not (root_path / d).is_symlink()
            ]
            for filename in files:
                if filename.endswith(".pyc") or filename.startswith("."):
                    continue
                file_path = root_path / filename
                if file_path.is_symlink() or not file_path.is_file():
                    continue
                entry_count += 1
                if entry_count > max_entries:
                    raise UserInputError(
                        f"Local plugin directory exceeds maximum of {max_entries} files."
                    )
                total_uncompressed += file_path.stat().st_size
                if total_uncompressed > max_uncompressed_bytes:
                    raise FileSizeLimitError(
                        f"Local plugin directory exceeds maximum uncompressed size of {max_uncompressed_bytes} bytes."
                    )
                rel = file_path.relative_to(source_dir).as_posix()
                archive.write(file_path, arcname=f"{plugin_id}/{rel}")


class LocalSourceProvider(MarketplaceSourceProvider):
    """Discover and stage plugins and themes from a local filesystem directory."""

    source_type = "local"

    def validate_location(
        self, location: str, mode: SourceMode, *, allow_insecure: bool = False
    ) -> str:
        del mode, allow_insecure
        resolved = validate_local_directory(location)
        return str(resolved)

    async def fetch_catalog(
        self,
        source: SourceSnapshot,
        *,
        token: str | None = None,
        etag: str | None = None,
    ) -> SourceFetchResult:
        del token, etag

        def _fetch() -> list[CatalogPluginEntry]:
            root = validate_local_directory(source.location)
            return _scan_local_source(root, source.mode)

        entries = await run_in_thread(_fetch)
        return SourceFetchResult(entries=entries, etag=None, not_modified=False)

    async def download_artifact(
        self,
        source: SourceSnapshot,
        entry: CatalogPluginEntry,
        dest_dir: Path,
        *,
        token: str | None = None,
        max_bytes: int | None = None,
    ) -> DownloadedArtifact:
        del token
        item_id = validate_item_id(entry.plugin_id, entry.kind)

        def _stage() -> DownloadedArtifact:
            root = validate_local_directory(source.location)
            resolved = _resolve_safe_path(root, entry.artifact)
            if resolved.is_dir():
                if entry.kind == "theme":
                    raise UserInputError(
                        f"Theme artifact '{resolved.name}' must be a .css file, not a directory."
                    )
                filename = f"{item_id}.zip"
                target = dest_dir / filename
                _zip_directory(resolved, item_id, target)
            else:
                ext = resolved.suffix.lower()
                allowed_exts = {".css"} if entry.kind == "theme" else {".py", ".zip"}
                if ext not in allowed_exts:
                    raise UserInputError(
                        f"Unsupported local artifact '{resolved.name}' for kind '{entry.kind}'."
                    )
                if max_bytes is not None and resolved.stat().st_size > max_bytes:
                    raise FileSizeLimitError(
                        f"Marketplace artifact exceeds maximum allowed size of {max_bytes} bytes."
                    )
                filename = f"{item_id}{ext}"
                target = dest_dir / filename
                shutil.copy2(resolved, target)

            if max_bytes is not None and target.stat().st_size > max_bytes:
                raise FileSizeLimitError(
                    f"Marketplace artifact exceeds maximum allowed size of {max_bytes} bytes."
                )

            if entry.sha256:
                digest = verify_sha256(target, entry.sha256)
            else:
                digest = compute_sha256(target)

            return DownloadedArtifact(
                filename=filename,
                path=target,
                sha256=digest,
                resolved_ref=entry.ref,
            )

        return await run_in_thread(_stage)
