"""Addon archive extraction and pack installation helpers."""

from __future__ import annotations

import glob
import logging
import os
import re
import threading
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiofiles.ospath

from ....error import (
    AppFileNotFoundError,
    ConfigParseError,
    ExtractError,
    FileOperationError,
    UserInputError,
)
from ....filesystem.operations import (
    extract_archive,
    file_transaction,
    resolve_contained_path,
)
from ....foundation.concurrency import run_in_thread
from ....foundation.io import (
    copy_tree_concurrent,
    get_io_workers,
    temporary_directory,
)
from ....logging import log_operation_error
from ...manifests import PackManifest

if TYPE_CHECKING:
    from ...server_instance import BedrockServer


class _AddonArchiveMixin:
    """Archive extraction and manifest inspection for ServerAddons."""

    server: BedrockServer
    logger: logging.Logger | logging.LoggerAdapter[logging.Logger]

    if TYPE_CHECKING:

        async def _scan_physical_packs(
            self, *args: Any, **kwargs: Any
        ) -> list[dict[str, Any]]: ...

        async def _update_world_pack_json_file(
            self, *args: Any, **kwargs: Any
        ) -> None: ...

    async def _process_mcaddon_archive(self, mcaddon_file_path: str) -> None:
        """Extract and process bundled worlds and packs in a temporary directory.

        Clean the temporary directory on success and failure.
        """
        self.logger.debug(
            "Server '%s': Processing .mcaddon '%s'.",
            self.server.server_name,
            os.path.basename(mcaddon_file_path),
        )
        async with temporary_directory() as temporary:
            temp_dir = str(temporary)
            try:
                self.logger.debug(
                    "Extracting '%s' to temp dir...",
                    os.path.basename(mcaddon_file_path),
                )

                io_workers = get_io_workers(self.server.settings)

                def _extract(cancellation_event: threading.Event | None = None):
                    with zipfile.ZipFile(mcaddon_file_path, "r") as zip_ref:
                        extract_archive(
                            zip_ref,
                            temp_dir,
                            cancellation_event=cancellation_event,
                            max_workers=io_workers,
                        )

                await run_in_thread(_extract)
                self.logger.debug(
                    "Successfully extracted '%s'.", os.path.basename(mcaddon_file_path)
                )
            except zipfile.BadZipFile as e:
                raise ExtractError(
                    f"Invalid .mcaddon (not a zip file): {os.path.basename(mcaddon_file_path)}"
                ) from e
            except OSError as e:
                raise FileOperationError(
                    f"OS error extracting '{os.path.basename(mcaddon_file_path)}': {e}"
                ) from e
            await self._process_extracted_mcaddon_contents(temp_dir)

    async def _process_extracted_mcaddon_contents(
        self, temp_dir_with_extracted_files: str
    ) -> None:
        """Install world templates and packs from an extracted addon bundle."""
        self.logger.debug(
            "Server '%s': Processing extracted .mcaddon contents in '%s'.",
            self.server.server_name,
            temp_dir_with_extracted_files,
        )
        mcworld_files_found = await run_in_thread(
            glob.glob, os.path.join(temp_dir_with_extracted_files, "*.mcworld")
        )
        if mcworld_files_found:
            self.logger.debug(
                "Found %s .mcworld file(s) in .mcaddon.", len(mcworld_files_found)
            )
            active_world_name = await self.server.get_world_name()
            for world_file_path in mcworld_files_found:
                world_filename_basename = os.path.basename(world_file_path)
                self.logger.debug(
                    "Processing extracted world file: '%s' into active world '%s'.",
                    world_filename_basename,
                    active_world_name,
                )
                try:
                    await self.server.worlds.extract_mcworld(
                        world_file_path, active_world_name
                    )
                    self.logger.debug(
                        "Successfully processed '%s' into world '%s'.",
                        world_filename_basename,
                        active_world_name,
                    )
                except Exception as e:
                    raise FileOperationError(
                        f"Failed processing world '{world_filename_basename}' from .mcaddon for server '{self.server.server_name}': {e}"
                    ) from e
        mcpack_files_found = await run_in_thread(
            glob.glob, os.path.join(temp_dir_with_extracted_files, "*.mcpack")
        )
        if mcpack_files_found:
            self.logger.debug(
                "Found %s .mcpack file(s) in .mcaddon.", len(mcpack_files_found)
            )
            for pack_file_path in mcpack_files_found:
                pack_filename_basename = os.path.basename(pack_file_path)
                self.logger.debug(
                    "Processing extracted pack file: '%s'.", pack_filename_basename
                )
                try:
                    await self._process_mcpack_archive(pack_file_path)
                except Exception as e:
                    raise FileOperationError(
                        f"Failed processing pack '{pack_filename_basename}' from .mcaddon for server '{self.server.server_name}': {e}"
                    ) from e
        found_pack_folders = []
        for item in await run_in_thread(os.listdir, temp_dir_with_extracted_files):
            item_path = os.path.join(temp_dir_with_extracted_files, item)
            if await aiofiles.ospath.isdir(item_path) and await aiofiles.ospath.isfile(
                os.path.join(item_path, "manifest.json")
            ):
                found_pack_folders.append(item_path)
        if found_pack_folders:
            self.logger.debug(
                "Found %s pack folder(s) in .mcaddon.", len(found_pack_folders)
            )
            for pack_folder_path in found_pack_folders:
                folder_name = os.path.basename(pack_folder_path)
                self.logger.debug(
                    "Processing extracted pack folder: '%s'.", folder_name
                )
                try:
                    await self._install_pack_from_extracted_data(
                        pack_folder_path, pack_folder_path
                    )
                except Exception as e:
                    raise FileOperationError(
                        f"Failed processing pack folder '{folder_name}' from .mcaddon for server '{self.server.server_name}': {e}"
                    ) from e
        if (
            not mcworld_files_found
            and (not mcpack_files_found)
            and (not found_pack_folders)
        ):
            self.logger.warning(
                "No .mcworld, .mcpack files, or pack folders found in extracted .mcaddon at '%s'.",
                temp_dir_with_extracted_files,
            )

    async def _process_mcpack_archive(self, mcpack_file_path: str) -> None:
        """Extract and install a pack, then clean its temporary directory."""
        mcpack_filename = os.path.basename(mcpack_file_path)
        self.logger.debug(
            "Server '%s': Processing .mcpack '%s'.",
            self.server.server_name,
            mcpack_filename,
        )
        async with temporary_directory() as temporary:
            temp_dir = str(temporary)
            try:
                self.logger.debug("Extracting '%s' to temp dir...", mcpack_filename)

                io_workers = get_io_workers(self.server.settings)

                def _extract(cancellation_event: threading.Event | None = None) -> str:
                    with zipfile.ZipFile(mcpack_file_path, "r") as zip_ref:
                        extract_archive(
                            zip_ref,
                            temp_dir,
                            cancellation_event=cancellation_event,
                            max_workers=io_workers,
                        )
                    source_dir = temp_dir
                    if not os.path.isfile(os.path.join(temp_dir, "manifest.json")):
                        entries = os.listdir(temp_dir)
                        if len(entries) == 1 and os.path.isdir(
                            os.path.join(temp_dir, entries[0])
                        ):
                            potential_nested_dir = os.path.join(temp_dir, entries[0])
                            if os.path.isfile(
                                os.path.join(potential_nested_dir, "manifest.json")
                            ):
                                self.logger.debug(
                                    "Detected nested pack directory: '%s'. Adjusting source.",
                                    entries[0],
                                )
                                source_dir = potential_nested_dir
                    return source_dir

                install_source_dir = await run_in_thread(_extract)
                self.logger.debug("Successfully extracted '%s'.", mcpack_filename)
            except zipfile.BadZipFile as e:
                raise ExtractError(
                    f"Invalid .mcpack (not a zip file): {mcpack_filename}"
                ) from e
            except OSError as e:
                raise FileOperationError(
                    f"Error extracting '{mcpack_filename}': {e}"
                ) from e
            await self._install_pack_from_extracted_data(
                install_source_dir, mcpack_file_path
            )

    async def _install_pack_from_extracted_data(
        self, extracted_pack_dir: str, original_mcpack_path: str
    ) -> None:
        """Validate a pack manifest, replace that installed version and activate it."""
        original_mcpack_filename = os.path.basename(original_mcpack_path)
        self.logger.debug(
            "Server '%s': Processing manifest for pack from '%s' in '%s'.",
            self.server.server_name,
            original_mcpack_filename,
            extracted_pack_dir,
        )
        try:
            manifest = await self._extract_manifest_info(extracted_pack_dir)
            pack_type = manifest.pack_type
            uuid = manifest.header.uuid
            version_list = manifest.header.version
            addon_name = manifest.header.name
            self.logger.debug(
                "Manifest for '%s': Type='%s', UUID='%s', Version='%s', Name='%s'",
                original_mcpack_filename,
                pack_type,
                uuid,
                version_list,
                addon_name,
            )
            active_world_name = await self.server.get_world_name()
            active_world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    active_world_name,
                    single_segment=True,
                )
            )
            behavior_packs_target_base = os.path.join(
                active_world_dir, "behavior_packs"
            )
            resource_packs_target_base = os.path.join(
                active_world_dir, "resource_packs"
            )
            world_behavior_packs_json = os.path.join(
                active_world_dir, "world_behavior_packs.json"
            )
            world_resource_packs_json = os.path.join(
                active_world_dir, "world_resource_packs.json"
            )
            await run_in_thread(os.makedirs, behavior_packs_target_base, exist_ok=True)
            await run_in_thread(os.makedirs, resource_packs_target_base, exist_ok=True)
            version_str = ".".join(map(str, version_list))
            actual_folder_name = addon_name
            if actual_folder_name == "pack.name" and original_mcpack_filename:
                actual_folder_name = os.path.splitext(original_mcpack_filename)[0]
            safe_addon_folder_name = (
                re.sub('[<>:"/\\\\|?*]', "_", actual_folder_name) + f"_{version_str}"
            )
            target_install_path: str
            target_world_json_file: str
            pack_type_friendly_name: str
            if pack_type in ("data", "script"):
                target_install_path = os.path.join(
                    behavior_packs_target_base, safe_addon_folder_name
                )
                target_world_json_file = world_behavior_packs_json
                pack_type_friendly_name = "behavior"
                pack_folder_name = "behavior_packs"
            elif pack_type == "resources":
                target_install_path = os.path.join(
                    resource_packs_target_base, safe_addon_folder_name
                )
                target_world_json_file = world_resource_packs_json
                pack_type_friendly_name = "resource"
                pack_folder_name = "resource_packs"
            else:
                raise UserInputError(
                    f"Cannot install unknown pack type: '{pack_type}' for '{original_mcpack_filename}'"
                )
            self.logger.debug(
                "Installing %s pack '%s' v%s into: %s",
                pack_type_friendly_name,
                addon_name,
                version_str,
                target_install_path,
            )
            existing_physical_packs = await self._scan_physical_packs(
                active_world_dir, pack_folder_name
            )
            io_workers = get_io_workers(self.server.settings)
            async with temporary_directory(active_world_dir) as staging:
                staged_pack = staging / "pack"
                await run_in_thread(
                    copy_tree_concurrent,
                    extracted_pack_dir,
                    staged_pack,
                    max_workers=io_workers,
                )
                async with file_transaction(active_world_dir) as transaction:
                    for existing_pack in existing_physical_packs:
                        if (
                            existing_pack["uuid"] == uuid
                            and existing_pack["path"] != target_install_path
                        ):
                            await run_in_thread(
                                transaction.retire, Path(existing_pack["path"])
                            )
                    await run_in_thread(
                        transaction.replace, staged_pack, Path(target_install_path)
                    )
                    await run_in_thread(transaction.watch, Path(target_world_json_file))
                    await self._update_world_pack_json_file(
                        target_world_json_file, uuid, version_list
                    )
            self.logger.info(
                "Successfully installed and activated %s pack '%s' v%s for server '%s'.",
                pack_type_friendly_name,
                addon_name,
                version_str,
                self.server.server_name,
            )
        except (AppFileNotFoundError, ConfigParseError) as e_manifest:
            log_operation_error(
                self.logger,
                "Failed to process manifest for '%s': %s",
                original_mcpack_filename,
                e_manifest,
                error=e_manifest,
            )
            raise
        except (FileOperationError, UserInputError, AppFileNotFoundError) as e_install:
            log_operation_error(
                self.logger,
                "Failed to install pack from '%s': %s",
                original_mcpack_filename,
                e_install,
                error=e_install,
            )
            raise
        except Exception as e_unexp:
            log_operation_error(
                self.logger,
                "Unexpected error installing pack '%s': %s",
                original_mcpack_filename,
                e_unexp,
                error=e_unexp,
            )
            raise FileOperationError(
                f"Unexpected error processing pack '{original_mcpack_filename}' for server '{self.server.server_name}': {e_unexp}"
            ) from e_unexp

    async def _extract_manifest_info(self, extracted_pack_dir: str) -> PackManifest:
        """Read and validate normalized metadata from a pack manifest."""
        manifest_file = os.path.join(extracted_pack_dir, "manifest.json")
        if not await aiofiles.ospath.isfile(manifest_file):
            raise AppFileNotFoundError(manifest_file, "Manifest file")
        try:
            async with aiofiles.open(manifest_file, "r", encoding="utf-8") as source:
                return PackManifest.model_validate_json(await source.read())
        except ValueError as error:
            raise ConfigParseError(
                f"Invalid manifest '{manifest_file}': {error}"
            ) from error
        except OSError as error:
            raise FileOperationError(
                f"Cannot read manifest '{manifest_file}': {error}"
            ) from error
