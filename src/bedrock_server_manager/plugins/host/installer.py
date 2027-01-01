"""Validate, install, and delete uploaded standalone and package plugins."""

from __future__ import annotations

import ast
import importlib.util
import inspect
import keyword
import logging
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, BinaryIO, Literal
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from pydantic import BaseModel

from ...error import ConfigurationError, UserInputError
from ...filesystem.operations import (
    _WINDOWS_RESERVED_NAMES,
    FileSizeLimitError,
    validate_archive,
)
from ...foundation.concurrency import run_in_thread
from ...models.plugins import DeletePluginResponse, PluginUploadResponse
from ..sdk.plugin_base import PluginBase
from ..sdk.scopes import plugin_permissions
from ..sdk.version import check_plugin_api_compatibility, validate_plugin_version
from .files import RESERVED_PLUGIN_NAMES, plugin_path, purge_plugin_credentials

if TYPE_CHECKING:
    from .plugin_manager import PluginManager

logger = logging.getLogger(__name__)

MAX_PLUGIN_ARCHIVE_ENTRIES = 2_000
MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MiB
_IGNORED_ARCHIVE_BASENAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})


@dataclass(frozen=True)
class ValidatedPluginMetadata:
    """Validated metadata extracted from a staged standalone or package plugin."""

    plugin_name: str
    plugin_type: Literal["standalone", "package"]
    version: str
    author: str
    description: str
    permissions: list[str]
    plugin_api_version: str | None = None
    api_compatibility: Literal["compatible", "legacy_deprecated"] = "compatible"
    api_compatibility_message: str | None = None


def validate_plugin_identifier(name: str) -> str:
    """Validate that ``name`` is a safe, importable plugin identifier."""
    if not name or len(name) > 64:
        raise UserInputError("Plugin name must be between 1 and 64 characters long.")
    if (
        name.startswith(("_", "."))
        or not name.isidentifier()
        or keyword.iskeyword(name)
    ):
        raise UserInputError(
            f"Invalid plugin name '{name}'. Must be a valid Python identifier not starting with '_'."
        )
    lower = name.lower()
    if lower in RESERVED_PLUGIN_NAMES or lower in _WINDOWS_RESERVED_NAMES:
        raise UserInputError(f"Plugin name '{name}' is reserved and cannot be used.")
    return name


def _is_ignored_archive_member(parts: tuple[str, ...]) -> bool:
    if not parts:
        return True
    if parts[0] == "__MACOSX":
        return True
    return parts[-1].lower() in _IGNORED_ARCHIVE_BASENAMES


def _validate_python_source(py_path: Path, display_name: str) -> None:
    """Verify that a Python source file is valid UTF-8 and parses cleanly."""
    raw = py_path.read_bytes()
    if not raw:
        raise UserInputError(f"Plugin file '{display_name}' cannot be empty.")
    if b"\x00" in raw:
        raise UserInputError(
            f"Plugin file '{display_name}' contains invalid binary NUL bytes."
        )
    try:
        source = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise UserInputError(
            f"Plugin file '{display_name}' must be valid UTF-8 text."
        ) from error
    try:
        ast.parse(source, filename=display_name)
    except SyntaxError as error:
        line_info = f" (line {error.lineno})" if error.lineno else ""
        raise UserInputError(
            f"Python syntax error in '{display_name}'{line_info}: {error.msg}."
        ) from error


def _extract_and_validate_package_zip(
    zip_path: Path, staging_dir: Path, fallback_name: str
) -> tuple[str, Path]:
    """Validate a plugin ZIP archive and extract it into ``staging_dir``."""
    try:
        with ZipFile(zip_path) as archive:
            validate_archive(
                archive,
                max_entries=MAX_PLUGIN_ARCHIVE_ENTRIES,
                max_total_bytes=MAX_PLUGIN_ARCHIVE_UNCOMPRESSED_BYTES,
            )
            file_members = []
            for member in archive.infolist():
                if member.is_dir():
                    continue
                normalized = member.filename.replace("\\", "/")
                parts = PurePosixPath(normalized).parts
                if _is_ignored_archive_member(parts):
                    continue
                file_members.append((member, parts))

            if not file_members:
                raise UserInputError("Plugin ZIP archive does not contain any files.")

            has_root_init = any(parts == ("__init__.py",) for _, parts in file_members)
            if has_root_init:
                plugin_name = validate_plugin_identifier(fallback_name)
                package_root = staging_dir / plugin_name
                package_root.mkdir(parents=True, exist_ok=True)
                for member, parts in file_members:
                    target = (package_root / Path(*parts)).resolve()
                    if not target.is_relative_to(package_root.resolve()):
                        raise UserInputError(
                            f"Unsafe archive entry: {member.filename!r}"
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
            else:
                top_dirs = {parts[0] for _, parts in file_members if len(parts) >= 2}
                has_root_files = any(len(parts) == 1 for _, parts in file_members)
                if has_root_files or len(top_dirs) != 1:
                    raise UserInputError(
                        "Plugin ZIP archive must contain either '__init__.py' at the root "
                        "or a single top-level package directory with '__init__.py'."
                    )
                pkg_dir_name = next(iter(top_dirs))
                if not any(
                    parts == (pkg_dir_name, "__init__.py") for _, parts in file_members
                ):
                    raise UserInputError(
                        f"Plugin package '{pkg_dir_name}' is missing '__init__.py'."
                    )
                plugin_name = validate_plugin_identifier(pkg_dir_name)
                package_root = staging_dir / plugin_name
                package_root.mkdir(parents=True, exist_ok=True)
                for member, parts in file_members:
                    rel_parts = parts[1:]
                    target = (package_root / Path(*rel_parts)).resolve()
                    if not target.is_relative_to(package_root.resolve()):
                        raise UserInputError(
                            f"Unsafe archive entry: {member.filename!r}"
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
    except BadZipFile as error:
        reason = str(error).strip()
        detail = (
            f"Upload must be a valid plugin ZIP archive ({reason})."
            if reason and reason != "File is not a zip file"
            else "Upload must be a valid plugin ZIP archive."
        )
        raise UserInputError(detail) from error

    for py_file in sorted(package_root.rglob("*.py")):
        rel = py_file.relative_to(staging_dir).as_posix()
        _validate_python_source(py_file, rel)

    return plugin_name, package_root


def _inspect_staged_plugin(
    entry_path: Path, plugin_name: str, is_package: bool
) -> ValidatedPluginMetadata:
    """Import a staged plugin in an isolated temporary namespace and verify its contract."""
    temp_module_name = f"_bsm_plugin_validate_{uuid4().hex}"
    existing_modules = set(sys.modules)

    def _cleanup() -> None:
        sys.modules.pop(temp_module_name, None)
        prefix = f"{temp_module_name}."
        for mod_name in list(sys.modules):
            if mod_name.startswith(prefix) and mod_name not in existing_modules:
                sys.modules.pop(mod_name, None)

    try:
        submodule_locations = [str(entry_path.parent)] if is_package else None
        spec = importlib.util.spec_from_file_location(
            temp_module_name,
            entry_path,
            submodule_search_locations=submodule_locations,
        )
        if spec is None or spec.loader is None:
            raise UserInputError(
                f"Could not create import spec for plugin '{plugin_name}'."
            )
        module = importlib.util.module_from_spec(spec)
        sys.modules[temp_module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception as error:
            raise UserInputError(
                f"Plugin '{plugin_name}' failed to import during validation: {error}"
            ) from error

        plugin_class: type[PluginBase] | None = None
        for _, obj in inspect.getmembers(module):
            if (
                inspect.isclass(obj)
                and issubclass(obj, PluginBase)
                and obj is not PluginBase
            ):
                plugin_class = obj
                break

        if plugin_class is None:
            raise UserInputError(
                f"Plugin '{plugin_name}' does not define a concrete PluginBase subclass."
            )

        try:
            version = validate_plugin_version(getattr(plugin_class, "version", None))
        except ValueError as error:
            raise UserInputError(f"Plugin '{plugin_name}': {error}") from error

        compat = check_plugin_api_compatibility(
            getattr(plugin_class, "plugin_api_version", None)
        )
        if not compat.compatible:
            raise UserInputError(
                f"Plugin '{plugin_name}' is incompatible with this installation: {compat.reason}"
            )

        try:
            permissions = sorted(plugin_permissions(plugin_class, validate_known=True))
        except (TypeError, ValueError) as error:
            raise UserInputError(
                f"Plugin '{plugin_name}' declares invalid permissions: {error}"
            ) from error

        scoped = getattr(plugin_class, "global_settings_model", None) or getattr(
            plugin_class, "server_settings_model", None
        )
        if scoped and (
            "." in plugin_name or "__" in plugin_name or plugin_name.startswith("_")
        ):
            raise UserInputError(
                "Scoped plugin settings require a single safe namespace segment."
            )
        for attr in (
            "settings_model",
            "global_settings_model",
            "server_settings_model",
            "credentials_model",
        ):
            model = getattr(plugin_class, attr, None)
            if model is not None:
                if not isinstance(model, type) or not issubclass(model, BaseModel):
                    raise UserInputError(
                        f"Plugin '{plugin_name}' attribute '{attr}' must be a Pydantic BaseModel subclass."
                    )
                if attr == "credentials_model":
                    from ...credentials.plugins import validate_credentials_model

                    try:
                        validate_credentials_model(model)
                    except ConfigurationError as error:
                        raise UserInputError(str(error)) from error
                try:
                    model.model_json_schema()
                except Exception as error:
                    raise UserInputError(
                        f"Plugin '{plugin_name}' attribute '{attr}' has an invalid schema: {error}"
                    ) from error

        description = (
            plugin_class.__doc__.strip()
            if plugin_class.__doc__
            else str(getattr(plugin_class, "description", "") or "").strip()
        )
        author = str(getattr(plugin_class, "author", "") or "")
        compat_status: Literal["compatible", "legacy_deprecated"] = (
            "legacy_deprecated" if compat.deprecated_legacy else "compatible"
        )
        return ValidatedPluginMetadata(
            plugin_name=plugin_name,
            plugin_type="package" if is_package else "standalone",
            version=version.strip(),
            author=author,
            description=description,
            permissions=permissions,
            plugin_api_version=compat.declared,
            api_compatibility=compat_status,
            api_compatibility_message=compat.reason,
        )
    finally:
        _cleanup()


def _stream_to_temp(source: BinaryIO, target: Path, max_bytes: int | None) -> int:
    total = 0
    with target.open("wb") as output:
        while chunk := source.read(1024 * 1024):
            total += len(chunk)
            if max_bytes is not None and total > max_bytes:
                raise FileSizeLimitError(
                    f"Upload exceeds maximum allowed size of {max_bytes} bytes."
                )
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())
    return total


def _clear_plugin_modules(plugin_name: str) -> None:
    full_name = f"bsm_plugins.{plugin_name}"
    sys.modules.pop(full_name, None)
    prefix = f"{full_name}."
    for mod_name in list(sys.modules):
        if mod_name.startswith(prefix):
            sys.modules.pop(mod_name, None)


async def install_uploaded_plugin(
    plugin_manager: "PluginManager",
    source_file: BinaryIO,
    filename: str | None,
    *,
    overwrite: bool = False,
    max_bytes: int | None = None,
) -> PluginUploadResponse:
    """Validate and atomically install an uploaded standalone or package plugin."""
    if not filename:
        raise UserInputError("Upload filename is required.")
    safe_filename = Path(filename.replace("\\", "/")).name
    ext = Path(safe_filename).suffix.lower()
    if ext not in {".py", ".zip"}:
        raise UserInputError(
            "Plugin upload must be a standalone .py file or a .zip package archive."
        )
    fallback_stem = Path(safe_filename).stem

    user_dir = plugin_manager.user_plugin_dir
    user_dir.mkdir(parents=True, exist_ok=True)

    staging_root = Path(tempfile.mkdtemp(prefix="bsm-plugin-stage-", dir=user_dir))
    backup_root: Path | None = None
    try:
        backup_root = Path(tempfile.mkdtemp(prefix="bsm-plugin-backup-", dir=user_dir))
        raw_upload = staging_root / f"upload{ext}"
        await run_in_thread(_stream_to_temp, source_file, raw_upload, max_bytes)

        def _stage_and_validate() -> tuple[ValidatedPluginMetadata, Path]:
            if ext == ".py":
                plugin_name = validate_plugin_identifier(fallback_stem)
                staged_py = staging_root / f"{plugin_name}.py"
                os.replace(raw_upload, staged_py)
                _validate_python_source(staged_py, f"{plugin_name}.py")
                meta = _inspect_staged_plugin(staged_py, plugin_name, is_package=False)
                return meta, staged_py
            pkg_stage = staging_root / "pkg"
            pkg_stage.mkdir(parents=True, exist_ok=True)
            plugin_name, package_dir = _extract_and_validate_package_zip(
                raw_upload, pkg_stage, fallback_stem
            )
            meta = _inspect_staged_plugin(
                package_dir / "__init__.py", plugin_name, is_package=True
            )
            return meta, package_dir

        metadata, staged_artifact = await run_in_thread(_stage_and_validate)
        plugin_name = metadata.plugin_name
        is_package = metadata.plugin_type == "package"

        async with plugin_manager._lifecycle_lock:
            folded_name = plugin_name.casefold()
            for existing_name in plugin_manager.plugin_config:
                if (
                    existing_name != plugin_name
                    and existing_name.casefold() == folded_name
                ):
                    raise UserInputError(
                        f"Plugin '{plugin_name}' collides case-insensitively with existing plugin '{existing_name}'."
                    )
            existing_entries = plugin_manager.find_user_plugin_entries(plugin_name)
            if existing_entries and not overwrite:
                raise FileExistsError(
                    f"Plugin '{plugin_name}' already exists in the user plugins directory. "
                    "Pass overwrite=true to replace it."
                )

            overrides_builtin = plugin_manager.has_builtin_plugin(plugin_name)
            existing_cfg = plugin_manager.plugin_config.get(plugin_name)
            was_enabled = bool(
                existing_cfg.get("enabled", False)
                if isinstance(existing_cfg, dict)
                else existing_cfg
            )
            was_loaded = plugin_manager.get_plugin(plugin_name) is not None

            if was_loaded:
                unloaded = await plugin_manager.unload_plugin_by_name(plugin_name)
                if not unloaded or plugin_manager.get_plugin(plugin_name) is not None:
                    raise UserInputError(
                        f"Cannot replace plugin '{plugin_name}' while it is still loaded or draining."
                    )
            plugin_manager._loader.purge_plugin_modules(plugin_name)
            _clear_plugin_modules(plugin_name)

            backed_up: list[tuple[Path, Path]] = []
            installed_target = (
                user_dir / plugin_name if is_package else user_dir / f"{plugin_name}.py"
            )
            target_installed = False
            rollback_failed = False
            try:
                for entry in existing_entries:
                    backup_dest = backup_root / entry.name
                    shutil.move(str(entry), str(backup_dest))
                    backed_up.append((backup_dest, entry))

                shutil.move(str(staged_artifact), str(installed_target))
                target_installed = True
                plugin_manager._runtime_records.pop(plugin_name, None)
                plugin_manager._discovery_failed_plugins.discard(plugin_name)
                plugin_manager._incompatible_plugins.discard(plugin_name)
                await plugin_manager._synchronize_config_with_disk()

                if was_enabled:
                    loaded = await plugin_manager.load_plugin_by_name(plugin_name)
                    if not loaded:
                        raise UserInputError(
                            f"Uploaded plugin '{plugin_name}' failed to load after installation."
                        )
            except BaseException:
                # Roll back only filesystem changes this installer actually performed.
                if target_installed and installed_target.exists():
                    try:
                        if installed_target.is_dir():
                            shutil.rmtree(installed_target)
                        else:
                            installed_target.unlink(missing_ok=True)
                    except Exception:
                        rollback_failed = True
                        logger.exception(
                            "Failed to remove partial plugin replacement '%s' during rollback.",
                            installed_target,
                        )
                for backup_dest, original in reversed(backed_up):
                    if backup_dest.exists():
                        try:
                            shutil.move(str(backup_dest), str(original))
                        except Exception:
                            rollback_failed = True
                            logger.exception(
                                "Failed to restore original plugin '%s' from recovery path '%s'; "
                                "preserving recovery directory.",
                                original,
                                backup_dest,
                            )
                plugin_manager._loader.purge_plugin_modules(plugin_name)
                _clear_plugin_modules(plugin_name)
                try:
                    plugin_manager._runtime_records.pop(plugin_name, None)
                    plugin_manager._discovery_failed_plugins.discard(plugin_name)
                    plugin_manager._incompatible_plugins.discard(plugin_name)
                    await plugin_manager._synchronize_config_with_disk()
                    if was_enabled and was_loaded and not rollback_failed:
                        await plugin_manager.load_plugin_by_name(plugin_name)
                except Exception:
                    logger.exception(
                        "Failed to restore previous state for plugin '%s' after upload rollback.",
                        plugin_name,
                    )
                raise

        source_label: Literal["user", "override"] = (
            "override" if overrides_builtin else "user"
        )
        msg = (
            f"Uploaded plugin '{plugin_name}' v{metadata.version} (overrides built-in plugin)."
            if overrides_builtin
            else f"Uploaded plugin '{plugin_name}' v{metadata.version}."
        )
        return PluginUploadResponse(
            status="success",
            plugin_name=plugin_name,
            plugin_type=metadata.plugin_type,
            source=source_label,
            overrides_builtin=overrides_builtin,
            version=metadata.version,
            author=metadata.author,
            description=metadata.description,
            permissions=metadata.permissions,
            enabled=was_enabled,
            plugin_api_version=metadata.plugin_api_version,
            api_compatibility=metadata.api_compatibility,
            api_compatibility_message=metadata.api_compatibility_message,
            message=msg,
        )
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
        if backup_root is not None:
            if locals().get("rollback_failed", False):
                logger.error(
                    "Preserving plugin recovery directory '%s' after rollback failure.",
                    backup_root,
                )
            else:
                shutil.rmtree(backup_root, ignore_errors=True)


async def delete_user_plugin(
    plugin_manager: "PluginManager",
    plugin_name: str,
    *,
    purge_credentials: bool = False,
) -> DeletePluginResponse:
    """Unload and remove a user-installed plugin or built-in override from ``paths.plugins``.

    Plugin credentials under ``<config_dir>/credentials/plugins/<plugin_name>/``
    are retained by default and removed only when ``purge_credentials`` is ``True``.
    """
    validated_name = validate_plugin_identifier(plugin_name)
    credentials_purged = False

    async with plugin_manager._lifecycle_lock:
        existing_entries = plugin_manager.find_user_plugin_entries(validated_name)
        has_builtin = plugin_manager.has_builtin_plugin(validated_name)
        if not existing_entries:
            if has_builtin:
                raise UserInputError(
                    f"Built-in plugin '{validated_name}' cannot be deleted."
                )
            raise FileNotFoundError(f"Plugin '{validated_name}' not found.")

        if has_builtin and purge_credentials:
            raise UserInputError(
                f"Cannot purge credentials while reverting custom override for built-in plugin '{validated_name}'."
            )

        if purge_credentials:

            def _preflight_credential_purge() -> None:
                creds_dir = plugin_path(
                    plugin_manager.settings.config_dir,
                    validated_name,
                    scope="credentials",
                )
                if not creds_dir.exists() and not creds_dir.is_symlink():
                    return
                if creds_dir.is_symlink():
                    raise UserInputError(
                        f"Refusing to purge symlinked credentials directory for plugin '{validated_name}'."
                    )
                for root, dirs, files in os.walk(creds_dir, followlinks=False):
                    root_path = Path(root)
                    for entry in (*dirs, *files):
                        if (root_path / entry).is_symlink():
                            raise UserInputError(
                                f"Refusing to purge credentials containing symlink '{entry}' for plugin '{validated_name}'."
                            )

            await run_in_thread(_preflight_credential_purge)

        existing_cfg = plugin_manager.plugin_config.get(validated_name)
        was_enabled = bool(
            existing_cfg.get("enabled", False)
            if isinstance(existing_cfg, dict)
            else existing_cfg
        )
        if plugin_manager.get_plugin(validated_name) is not None:
            unloaded = await plugin_manager.unload_plugin_by_name(validated_name)
            if not unloaded or plugin_manager.get_plugin(validated_name) is not None:
                raise UserInputError(
                    f"Cannot delete plugin '{validated_name}' while it is still loaded or draining."
                )
        plugin_manager._loader.purge_plugin_modules(validated_name)
        _clear_plugin_modules(validated_name)

        def _remove_entries() -> None:
            for entry in existing_entries:
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink(missing_ok=True)

        try:
            await run_in_thread(_remove_entries)
            if purge_credentials:
                credentials_purged = await run_in_thread(
                    purge_plugin_credentials,
                    plugin_manager.settings.config_dir,
                    validated_name,
                )
            async with plugin_manager.storage.write_lock:
                async with plugin_manager.storage.transaction() as session:
                    await plugin_manager.storage.marketplace_repo.delete_installation(
                        session, validated_name
                    )
        finally:
            await plugin_manager._synchronize_config_with_disk()

        builtin_reloaded = True
        if has_builtin and was_enabled:
            builtin_reloaded = bool(
                await plugin_manager.load_plugin_by_name(validated_name)
            )
            if not builtin_reloaded:
                logger.warning(
                    "Removed custom override for '%s', but reloading the built-in plugin failed.",
                    validated_name,
                )

    response_status: Literal["success", "partial"] = "success"
    if has_builtin and was_enabled and not builtin_reloaded:
        response_status = "partial"
        message = (
            f"Removed custom override for '{validated_name}', but reloading the built-in plugin failed. "
            "Reload plugins or restart to retry activation."
        )
    elif has_builtin:
        message = f"Removed custom override for '{validated_name}' and reverted to the built-in plugin."
    elif credentials_purged:
        message = (
            f"Deleted plugin '{validated_name}' and purged its stored credentials."
        )
    else:
        message = f"Deleted plugin '{validated_name}'."
    return DeletePluginResponse(
        status=response_status,
        plugin_name=validated_name,
        reverted_to_builtin=has_builtin,
        credentials_purged=credentials_purged,
        message=message,
    )
