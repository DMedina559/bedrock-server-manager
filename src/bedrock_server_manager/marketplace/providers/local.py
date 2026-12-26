"""Local filesystem plugin source provider."""

from __future__ import annotations

import ast
import json
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from ...core.files import FileSizeLimitError
from ...error import UserInputError
from ...plugins.installer import validate_plugin_identifier
from ...plugins.scopes import PluginScope
from ...utils.threads import run_in_thread
from ..models import (
    ArtifactType,
    CatalogPluginEntry,
    DownloadedArtifact,
    ItemKind,
    SourceFetchResult,
    SourceMode,
    extract_theme_palette_from_css,
    sanitize_preview_colors,
)
from ..security import compute_sha256, validate_local_directory, verify_sha256
from .base import MarketplaceSourceProvider

if TYPE_CHECKING:
    from ...db.models import MarketplaceSource

_IGNORED_FILENAMES = frozenset({"setup.py", "conftest.py", "__init__.py"})
_IGNORED_DIR_NAMES = frozenset({"__pycache__", ".git", ".venv", "venv", "node_modules"})


def _extract_ast_plugin_metadata(py_path: Path) -> dict[str, Any]:
    """Statically inspect a Python file's AST for PluginBase class metadata."""
    try:
        source = py_path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source, filename=str(py_path))
    except (OSError, UnicodeDecodeError, SyntaxError):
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

        for stmt in node.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if not isinstance(target, ast.Name):
                        continue
                    if target.id in {
                        "name",
                        "version",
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


def _validate_item_id(item_id: str, kind: ItemKind) -> str:
    if kind == "theme":
        from ...web.routers.themes import _validate_theme_stem

        return _validate_theme_stem(item_id)
    return validate_plugin_identifier(item_id)


def _resolve_safe_path(root: Path, relative_path: str) -> Path:
    candidate = (root / relative_path).resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise UserInputError(
            f"Plugin artifact path '{relative_path}' escapes source directory."
        )
    if not candidate.exists():
        raise UserInputError(
            f"Plugin artifact '{relative_path}' does not exist in source directory."
        )
    return candidate


def _parse_manifest_entry(
    raw: dict[str, Any],
    root: Path,
    *,
    default_artifact: str | None = None,
    default_kind: ItemKind = "plugin",
) -> CatalogPluginEntry:
    kind_raw = str(raw.get("kind") or default_kind).strip().lower()
    kind: ItemKind = "theme" if kind_raw == "theme" else "plugin"
    plugin_id = str(raw.get("plugin_id") or raw.get("id") or "").strip()
    if not plugin_id:
        raise UserInputError("Manifest entry is missing 'id' / 'plugin_id'.")
    _validate_item_id(plugin_id, kind)

    artifact_rel = str(raw.get("artifact") or default_artifact or "").strip()
    if not artifact_rel:
        raise UserInputError(f"Manifest entry for '{plugin_id}' is missing 'artifact'.")
    resolved = _resolve_safe_path(root, artifact_rel)
    artifact_type: ArtifactType = raw.get("artifact_type") or _infer_artifact_type(
        resolved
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
                resolved.read_text(encoding="utf-8-sig")
            )
        except OSError:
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


def _discover_zip_metadata(zip_path: Path) -> tuple[str, dict[str, Any]]:
    fallback_id = zip_path.stem
    try:
        with ZipFile(zip_path) as archive:
            names = [n.replace("\\", "/") for n in archive.namelist()]
            for candidate in ("plugin.json", f"{fallback_id}/plugin.json"):
                if candidate in names:
                    data = json.loads(archive.read(candidate).decode("utf-8"))
                    if isinstance(data, dict):
                        pid = str(
                            data.get("plugin_id") or data.get("id") or fallback_id
                        )
                        return pid, data
    except (BadZipFile, OSError, ValueError):
        pass
    return fallback_id, {}


def _scan_local_source(root: Path, mode: SourceMode) -> list[CatalogPluginEntry]:
    catalog_file = root / "catalog.json"
    if mode == "catalog" and catalog_file.is_file():
        try:
            payload = json.loads(catalog_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise UserInputError(
                f"Invalid catalog.json in local source '{root}': {error}"
            ) from error
        parsed: list[CatalogPluginEntry] = []
        if isinstance(payload, list):
            parsed.extend(
                _parse_manifest_entry(item, root)
                for item in payload
                if isinstance(item, dict)
            )
        elif isinstance(payload, dict):
            if isinstance(payload.get("items"), list):
                parsed.extend(
                    _parse_manifest_entry(item, root)
                    for item in payload["items"]
                    if isinstance(item, dict)
                )
            if isinstance(payload.get("plugins"), list):
                parsed.extend(
                    _parse_manifest_entry(item, root, default_kind="plugin")
                    for item in payload["plugins"]
                    if isinstance(item, dict)
                )
            if isinstance(payload.get("themes"), list):
                parsed.extend(
                    _parse_manifest_entry(item, root, default_kind="theme")
                    for item in payload["themes"]
                    if isinstance(item, dict)
                )
        else:
            raise UserInputError("catalog.json must contain a list or object.")
        return parsed

    root_manifest = root / "plugin.json"
    if root_manifest.is_file():
        try:
            payload = json.loads(root_manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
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
    seen_ids: set[str] = set()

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
            if plugin_id in seen_ids:
                continue
            meta = _extract_ast_plugin_metadata(child)
            if not meta:
                continue
            seen_ids.add(plugin_id)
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
                    license=str(meta["license"]) if meta.get("license") else None,
                    categories=[str(c) for c in (meta.get("categories") or [])],
                    permissions=(
                        [str(p) for p in perms] if isinstance(perms, list) else []
                    ),
                )
            )
        elif child.is_dir() and (child / "__init__.py").is_file():
            sub_manifest = child / "plugin.json"
            if sub_manifest.is_file():
                try:
                    raw = json.loads(sub_manifest.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        entry = _parse_manifest_entry(
                            raw, root, default_artifact=child.name
                        )
                        if entry.plugin_id not in seen_ids:
                            seen_ids.add(entry.plugin_id)
                            entries.append(entry)
                        continue
                except (OSError, ValueError, UserInputError):
                    pass
            try:
                plugin_id = validate_plugin_identifier(child.name)
            except UserInputError:
                continue
            if plugin_id in seen_ids:
                continue
            meta = _extract_ast_plugin_metadata(child / "__init__.py")
            seen_ids.add(plugin_id)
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
                    license=str(meta["license"]) if meta.get("license") else None,
                    categories=[str(c) for c in (meta.get("categories") or [])],
                    permissions=(
                        [str(p) for p in perms] if isinstance(perms, list) else []
                    ),
                )
            )
        elif child.is_file() and child.suffix.lower() == ".zip":
            pid_raw, meta = _discover_zip_metadata(child)
            try:
                plugin_id = validate_plugin_identifier(pid_raw)
            except UserInputError:
                continue
            if plugin_id in seen_ids:
                continue
            seen_ids.add(plugin_id)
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
                    permissions=(
                        [str(p) for p in perms] if isinstance(perms, list) else []
                    ),
                    tags=[str(t) for t in tags] if isinstance(tags, list) else [],
                )
            )

    return entries


def _zip_directory(source_dir: Path, plugin_id: str, dest_zip: Path) -> None:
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
                rel = file_path.relative_to(source_dir).as_posix()
                archive.write(file_path, arcname=f"{plugin_id}/{rel}")


class LocalSourceProvider(MarketplaceSourceProvider):
    """Discover and stage plugins from a local filesystem directory."""

    source_type = "local"

    def validate_location(
        self, location: str, mode: SourceMode, *, allow_insecure: bool = False
    ) -> str:
        del mode, allow_insecure
        resolved = validate_local_directory(location)
        return str(resolved)

    async def fetch_catalog(
        self,
        source: "MarketplaceSource",
        *,
        token: str | None = None,
        etag: str | None = None,
    ) -> SourceFetchResult:
        root = validate_local_directory(source.location)
        mode: SourceMode = "repo" if source.mode == "repo" else "catalog"
        entries = await run_in_thread(_scan_local_source, root, mode)
        return SourceFetchResult(entries=entries, etag=None, not_modified=False)

    async def download_artifact(
        self,
        source: "MarketplaceSource",
        entry: CatalogPluginEntry,
        dest_dir: Path,
        *,
        token: str | None = None,
        max_bytes: int | None = None,
    ) -> DownloadedArtifact:
        root = validate_local_directory(source.location)
        resolved = _resolve_safe_path(root, entry.artifact)
        item_id = _validate_item_id(entry.plugin_id, entry.kind)

        def _stage() -> DownloadedArtifact:
            if resolved.is_dir():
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
                filename = f"{item_id}{ext}"
                target = dest_dir / filename
                shutil.copy2(resolved, target)

            if max_bytes is not None and target.stat().st_size > max_bytes:
                raise FileSizeLimitError(
                    f"Plugin artifact exceeds maximum allowed size of {max_bytes} bytes."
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
