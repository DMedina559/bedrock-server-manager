"""Public addon lifecycle and batch operations for one Bedrock server."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import zipfile
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

import aiofiles.ospath

from ....error import (
    AppFileNotFoundError,
    ConfigParseError,
    ExtractError,
    FileOperationError,
    MissingArgumentError,
    UserInputError,
)
from ....failures import classify_failure
from ....filesystem.operations import resolve_contained_path
from ....foundation.concurrency import run_in_thread
from ....foundation.io import save_json
from ....models.common import FailureInfo
from .archives import _AddonArchiveMixin
from .registry import _AddonRegistryMixin

if TYPE_CHECKING:
    from ...server_instance import BedrockServer


class ServerAddons(_AddonArchiveMixin, _AddonRegistryMixin):
    """Addon operations for one Bedrock server."""

    def __init__(self, server: "BedrockServer") -> None:
        self.server = server
        self.logger = logging.LoggerAdapter(
            logging.getLogger(__name__), {"server_name": server.server_name}
        )

    async def process_addon_files_batch(
        self, addon_file_paths: List[str]
    ) -> Tuple[List[str], List[str], Dict[str, FailureInfo]]:
        """Validate and install a batch of ``.mcaddon`` / ``.mcpack`` archives.

        Returns ``(applied, skipped, failed)`` keyed by file basename (or full path
        if basenames collide).
        """
        async with self.server.operation_lock:
            applied: List[str] = []
            skipped: List[str] = []
            failed: Dict[str, FailureInfo] = {}
            basenames = [os.path.basename(p) for p in addon_file_paths]
            use_full_path = len(set(basenames)) != len(basenames)
            for addon_file_path in addon_file_paths:
                key = (
                    addon_file_path
                    if use_full_path
                    else os.path.basename(addon_file_path)
                )
                try:
                    await self.process_addon_file(addon_file_path)
                    applied.append(key)
                except (
                    MissingArgumentError,
                    AppFileNotFoundError,
                    UserInputError,
                    ExtractError,
                    ConfigParseError,
                    FileOperationError,
                ) as exc:
                    self.logger.warning(
                        "Server '%s': Failed to install addon '%s': %s",
                        self.server.server_name,
                        key,
                        exc,
                    )
                    failed[key] = classify_failure(exc).error
            return applied, skipped, failed

    async def enable_addons_batch(
        self,
        addons: List[Tuple[str, str]],
        world_name: Optional[str] = None,
    ) -> Tuple[List[str], List[str], Dict[str, FailureInfo]]:
        """Enable a batch of physically installed addons with one JSON write per pack type."""
        async with self.server.operation_lock:
            if world_name is None:
                world_name = await self.server.get_world_name()
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            grouped: Dict[str, List[str]] = {}
            for pack_uuid, pack_type in dict.fromkeys(addons):
                if not pack_uuid or not pack_type:
                    raise MissingArgumentError("Pack UUID and pack type are required.")
                if pack_type not in ("behavior", "resource"):
                    raise UserInputError("Pack type must be 'behavior' or 'resource'.")
                grouped.setdefault(pack_type, []).append(pack_uuid)

            applied: List[str] = []
            skipped: List[str] = []
            failed: Dict[str, FailureInfo] = {}

            for pack_type, uuids in grouped.items():
                pack_folder_name = f"{pack_type}_packs"
                physical_packs = await self._scan_physical_packs(
                    world_dir, pack_folder_name
                )
                physical_by_uuid = {p["uuid"]: p for p in physical_packs}
                world_json_path = os.path.join(
                    world_dir, f"world_{pack_folder_name}.json"
                )
                json_basename = os.path.basename(world_json_path)
                lock = self.server.get_file_lock(world_json_path)
                async with lock:
                    packs_list = await self._read_world_activation_json(world_json_path)
                    staged_applied: List[str] = []
                    for pack_uuid in uuids:
                        target_pack = physical_by_uuid.get(pack_uuid)
                        if not target_pack:
                            failed[pack_uuid] = FailureInfo(
                                code="not_found",
                                message=(
                                    f"Pack '{pack_uuid}' not found in {pack_folder_name} "
                                    f"for world '{world_name}'."
                                ),
                            )
                            continue
                        pack_version = target_pack["version"]
                        input_version_tuple = tuple(pack_version)
                        entry_index = next(
                            (
                                i
                                for i, entry in enumerate(packs_list)
                                if isinstance(entry, dict)
                                and entry.get("pack_id") == pack_uuid
                            ),
                            None,
                        )
                        if entry_index is not None:
                            existing_version = packs_list[entry_index].get("version")
                            if (
                                isinstance(existing_version, list)
                                and len(existing_version) == 3
                                and tuple(existing_version) == input_version_tuple
                            ):
                                skipped.append(pack_uuid)
                                continue
                            packs_list[entry_index] = {
                                "pack_id": pack_uuid,
                                "version": pack_version,
                            }
                            staged_applied.append(pack_uuid)
                        else:
                            packs_list.append(
                                {"pack_id": pack_uuid, "version": pack_version}
                            )
                            staged_applied.append(pack_uuid)
                    if staged_applied:
                        try:
                            await run_in_thread(
                                os.makedirs,
                                os.path.dirname(world_json_path),
                                exist_ok=True,
                            )
                            await save_json(packs_list, world_json_path, indent=2)
                        except OSError as exc:
                            err_info = FailureInfo(
                                code="file_error",
                                message=(
                                    f"Failed to write world pack JSON '{json_basename}': {exc}"
                                ),
                            )
                            for pack_uuid in staged_applied:
                                failed[pack_uuid] = err_info
                        else:
                            applied.extend(staged_applied)
            return applied, skipped, failed

    async def disable_addons_batch(
        self,
        addons: List[Tuple[str, str]],
        world_name: Optional[str] = None,
    ) -> Tuple[List[str], List[str], Dict[str, FailureInfo]]:
        """Disable a batch of addons with one JSON write per pack type."""
        async with self.server.operation_lock:
            if world_name is None:
                world_name = await self.server.get_world_name()
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            grouped: Dict[str, List[str]] = {}
            for pack_uuid, pack_type in dict.fromkeys(addons):
                if not pack_uuid or not pack_type:
                    raise MissingArgumentError("Pack UUID and pack type are required.")
                if pack_type not in ("behavior", "resource"):
                    raise UserInputError("Pack type must be 'behavior' or 'resource'.")
                grouped.setdefault(pack_type, []).append(pack_uuid)

            applied: List[str] = []
            skipped: List[str] = []
            failed: Dict[str, FailureInfo] = {}

            for pack_type, uuids in grouped.items():
                pack_folder_name = f"{pack_type}_packs"
                world_json_path = os.path.join(
                    world_dir, f"world_{pack_folder_name}.json"
                )
                json_basename = os.path.basename(world_json_path)
                lock = self.server.get_file_lock(world_json_path)
                async with lock:
                    if not await aiofiles.ospath.exists(world_json_path):
                        skipped.extend(uuids)
                        continue
                    original_packs_list = await self._read_world_activation_json(
                        world_json_path
                    )
                    active_ids = {
                        p.get("pack_id")
                        for p in original_packs_list
                        if isinstance(p, dict) and p.get("pack_id")
                    }
                    to_remove: set[str] = set()
                    staged_applied: List[str] = []
                    for pack_uuid in uuids:
                        if pack_uuid in active_ids and pack_uuid not in to_remove:
                            to_remove.add(pack_uuid)
                            staged_applied.append(pack_uuid)
                        else:
                            skipped.append(pack_uuid)
                    if to_remove:
                        updated_packs_list = [
                            p
                            for p in original_packs_list
                            if not (
                                isinstance(p, dict) and p.get("pack_id") in to_remove
                            )
                        ]
                        try:
                            await save_json(
                                updated_packs_list, world_json_path, indent=2
                            )
                        except OSError as exc:
                            err_info = FailureInfo(
                                code="file_error",
                                message=(
                                    f"Failed to write updated activation file '{json_basename}': {exc}"
                                ),
                            )
                            for pack_uuid in staged_applied:
                                failed[pack_uuid] = err_info
                        else:
                            applied.extend(staged_applied)
            return applied, skipped, failed

    async def remove_addons_batch(
        self,
        addons: List[Tuple[str, str]],
        world_name: Optional[str] = None,
    ) -> Tuple[List[str], List[str], Dict[str, FailureInfo]]:
        """Permanently remove a batch of addons with one JSON write per pack type."""
        async with self.server.operation_lock:
            if world_name is None:
                world_name = await self.server.get_world_name()
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            grouped: Dict[str, List[str]] = {}
            for pack_uuid, pack_type in dict.fromkeys(addons):
                if not pack_uuid or not pack_type:
                    raise MissingArgumentError("Pack UUID and pack type are required.")
                if pack_type not in ("behavior", "resource"):
                    raise UserInputError("Pack type must be 'behavior' or 'resource'.")
                grouped.setdefault(pack_type, []).append(pack_uuid)

            applied: List[str] = []
            skipped: List[str] = []
            failed: Dict[str, FailureInfo] = {}

            for pack_type, uuids in grouped.items():
                pack_folder_name = f"{pack_type}_packs"
                physical_packs = await self._scan_physical_packs(
                    world_dir, pack_folder_name
                )
                physical_by_uuid = {p["uuid"]: p for p in physical_packs}
                world_json_path = os.path.join(
                    world_dir, f"world_{pack_folder_name}.json"
                )
                json_basename = os.path.basename(world_json_path)
                lock = self.server.get_file_lock(world_json_path)
                async with lock:
                    json_exists = await aiofiles.ospath.exists(world_json_path)
                    original_packs_list = (
                        await self._read_world_activation_json(world_json_path)
                        if json_exists
                        else []
                    )
                    active_ids = {
                        p.get("pack_id")
                        for p in original_packs_list
                        if isinstance(p, dict) and p.get("pack_id")
                    }
                    to_remove_from_json: set[str] = set()
                    candidates: List[tuple[str, Optional[Dict[str, Any]], bool]] = []
                    for pack_uuid in uuids:
                        target_pack = physical_by_uuid.get(pack_uuid)
                        in_json = pack_uuid in active_ids
                        if target_pack is None and not in_json:
                            skipped.append(pack_uuid)
                            continue
                        if in_json:
                            to_remove_from_json.add(pack_uuid)
                        candidates.append((pack_uuid, target_pack, in_json))
                    json_write_failed = False
                    if to_remove_from_json:
                        updated_packs_list = [
                            p
                            for p in original_packs_list
                            if not (
                                isinstance(p, dict)
                                and p.get("pack_id") in to_remove_from_json
                            )
                        ]
                        try:
                            await save_json(
                                updated_packs_list, world_json_path, indent=2
                            )
                        except OSError as exc:
                            json_write_failed = True
                            err_info = FailureInfo(
                                code="file_error",
                                message=(
                                    f"Failed to write updated activation file '{json_basename}': {exc}"
                                ),
                            )
                            for pack_uuid, _target_pack, in_json in candidates:
                                if in_json:
                                    failed[pack_uuid] = err_info
                    for pack_uuid, target_pack, in_json in candidates:
                        if in_json and json_write_failed:
                            continue
                        if target_pack is not None:
                            pack_name = target_pack["name"]
                            pack_source_path = target_pack["path"]
                            try:
                                self.logger.debug(
                                    "Deleting pack folder: %s", pack_source_path
                                )
                                await run_in_thread(shutil.rmtree, pack_source_path)
                            except OSError as exc:
                                failed[pack_uuid] = FailureInfo(
                                    code="file_error",
                                    message=(
                                        f"Failed to delete addon folder for '{pack_name}': {exc}"
                                    ),
                                )
                                continue
                        applied.append(pack_uuid)
            return applied, skipped, failed

    async def process_addon_file(self, addon_file_path: str) -> None:
        """Validate and install a ``.mcaddon`` or ``.mcpack`` archive."""
        async with self.server.operation_lock:
            if not addon_file_path:
                raise MissingArgumentError("Addon file path cannot be empty.")
            self.logger.debug(
                "Server '%s': Processing addon file '%s'.",
                self.server.server_name,
                os.path.basename(addon_file_path),
            )
            if not await aiofiles.ospath.isfile(addon_file_path):
                raise AppFileNotFoundError(addon_file_path, "Addon file")
            addon_file_lower = addon_file_path.lower()
            if addon_file_lower.endswith(".mcaddon"):
                self.logger.debug("Detected .mcaddon file type. Delegating.")
                await self._process_mcaddon_archive(addon_file_path)
            elif addon_file_lower.endswith(".mcpack"):
                self.logger.debug("Detected .mcpack file type. Delegating.")
                await self._process_mcpack_archive(addon_file_path)
            else:
                raise UserInputError(
                    f"Unsupported addon file type: '{os.path.basename(addon_file_path)}'. Only .mcaddon and .mcpack are supported."
                )

    async def list_installed_addons(
        self, world_name: Optional[str] = None
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Return behavior and resource pack inventories for the selected world.

        Records contain name, UUID, version and ``ACTIVE``, ``INACTIVE`` or
        ``ORPHANED`` status, sorted by name. An omitted world selects the active
        world.
        """
        if world_name is None:
            world_name = await self.server.get_world_name()
        self.logger.debug(
            "Listing addons for world '%s' in server '%s'.",
            world_name,
            self.server.server_name,
        )
        world_dir = str(
            resolve_contained_path(
                os.path.join(self.server.paths.server_dir, "worlds"),
                world_name,
                single_segment=True,
            )
        )
        if not await aiofiles.ospath.isdir(world_dir):
            raise AppFileNotFoundError(world_dir, f"World directory for '{world_name}'")
        physical_bps = await self._scan_physical_packs(world_dir, "behavior_packs")
        activated_bps_list = await self._read_world_activation_json(
            os.path.join(world_dir, "world_behavior_packs.json")
        )
        physical_rps = await self._scan_physical_packs(world_dir, "resource_packs")
        activated_rps_list = await self._read_world_activation_json(
            os.path.join(world_dir, "world_resource_packs.json")
        )
        behavior_pack_results = await self._compare_physical_and_activated(
            physical_bps, activated_bps_list
        )
        resource_pack_results = await self._compare_physical_and_activated(
            physical_rps, activated_rps_list
        )
        from pathlib import Path

        from ....filesystem.storage import dir_size_bytes

        def _populate_pack_sizes(packs: List[Dict[str, Any]]) -> None:
            for pack in packs:
                raw_path = pack.get("path")
                if isinstance(raw_path, str) and raw_path:
                    pack["size_bytes"] = dir_size_bytes(Path(raw_path))

        for pack in behavior_pack_results:
            if "path" in pack:
                icon_path = os.path.join(pack["path"], "pack_icon.png")
                if await aiofiles.ospath.exists(icon_path):
                    pack["icon"] = icon_path
        for pack in resource_pack_results:
            if "path" in pack:
                icon_path = os.path.join(pack["path"], "pack_icon.png")
                if await aiofiles.ospath.exists(icon_path):
                    pack["icon"] = icon_path
        await run_in_thread(
            _populate_pack_sizes, [*behavior_pack_results, *resource_pack_results]
        )
        return {
            "behavior_packs": behavior_pack_results,
            "resource_packs": resource_pack_results,
        }

    async def enable_addon(
        self, pack_uuid: str, pack_type: str, world_name: Optional[str] = None
    ) -> None:
        """Enables a physically installed addon in a world asynchronously.

        :param pack_uuid: The UUID of the pack to enable.
        :param pack_type: The type of pack; must be either ``"behavior"`` or ``"resource"``.
        :param world_name: The name of the world.
        """
        async with self.server.operation_lock:
            if not pack_uuid or not pack_type:
                raise MissingArgumentError("Pack UUID and pack type are required.")
            if pack_type not in ("behavior", "resource"):
                raise UserInputError("Pack type must be 'behavior' or 'resource'.")
            if world_name is None:
                world_name = await self.server.get_world_name()
            self.logger.info(
                "Enabling %s pack '%s' in world '%s'.", pack_type, pack_uuid, world_name
            )
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            pack_folder_name = f"{pack_type}_packs"
            physical_packs = await self._scan_physical_packs(
                world_dir, pack_folder_name
            )
            target_pack = next(
                (p for p in physical_packs if p["uuid"] == pack_uuid), None
            )
            if not target_pack:
                raise AppFileNotFoundError(
                    f"pack with UUID {pack_uuid}",
                    f"{pack_folder_name} in world '{world_name}'",
                )
            world_json_path = os.path.join(world_dir, f"world_{pack_folder_name}.json")
            await self._update_world_pack_json_file(
                world_json_path, pack_uuid, target_pack["version"]
            )

    async def update_subpack(
        self,
        pack_uuid: str,
        pack_type: str,
        subpack_name: str,
        world_name: Optional[str] = None,
    ) -> None:
        """Updates the active subpack for an already enabled addon asynchronously.

        :param pack_uuid: The UUID of the active pack.
        :param pack_type: The type of pack; must be either ``"behavior"`` or ``"resource"``.
        :param subpack_name: The new subpack folder name to set.
        :param world_name: The name of the world.
        """
        async with self.server.operation_lock:
            if not pack_uuid or not pack_type or (not subpack_name):
                raise MissingArgumentError(
                    "Pack UUID, pack type, and subpack name are required."
                )
            if pack_type not in ("behavior", "resource"):
                raise UserInputError("Pack type must be 'behavior' or 'resource'.")
            if world_name is None:
                world_name = await self.server.get_world_name()
            self.logger.info(
                "Updating subpack to '%s' for %s pack '%s' in world '%s'.",
                subpack_name,
                pack_type,
                pack_uuid,
                world_name,
            )
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            pack_folder_name = f"{pack_type}_packs"
            world_json_path = os.path.join(world_dir, f"world_{pack_folder_name}.json")
            json_filename_basename = os.path.basename(world_json_path)
            lock = self.server.get_file_lock(world_json_path)
            async with lock:
                if not await aiofiles.ospath.exists(world_json_path):
                    raise AppFileNotFoundError(
                        world_json_path,
                        f"Activation file '{json_filename_basename}' not found.",
                    )
                packs_list = await self._read_world_activation_json(world_json_path)
                if not packs_list:
                    raise UserInputError(
                        f"No {pack_type} packs are currently enabled for world '{world_name}'."
                    )
                found = False
                for i, existing_pack_entry in enumerate(packs_list):
                    if (
                        isinstance(existing_pack_entry, dict)
                        and existing_pack_entry.get("pack_id") == pack_uuid
                    ):
                        packs_list[i]["subpack"] = subpack_name
                        found = True
                        break
                if not found:
                    raise UserInputError(
                        f"Pack '{pack_uuid}' is not currently active. You must enable it first."
                    )
                try:
                    await save_json(packs_list, world_json_path, indent=2)
                    self.logger.debug(
                        "Successfully wrote updated subpack '%s' to '%s'.",
                        subpack_name,
                        json_filename_basename,
                    )
                except OSError as e:
                    raise FileOperationError(
                        f"Failed to write world pack JSON '{json_filename_basename}': {e}"
                    ) from e

    async def disable_addon(
        self, pack_uuid: str, pack_type: str, world_name: Optional[str] = None
    ) -> None:
        """Disables an addon by removing it from the world's activation list asynchronously, preserving files.

        :param pack_uuid: The UUID of the pack to disable.
        :param pack_type: The type of pack; must be either ``"behavior"`` or ``"resource"``.
        :param world_name: The name of the world.
        """
        async with self.server.operation_lock:
            if not pack_uuid or not pack_type:
                raise MissingArgumentError("Pack UUID and pack type are required.")
            if pack_type not in ("behavior", "resource"):
                raise UserInputError("Pack type must be 'behavior' or 'resource'.")
            if world_name is None:
                world_name = await self.server.get_world_name()
            self.logger.info(
                "Disabling %s pack '%s' in world '%s'.",
                pack_type,
                pack_uuid,
                world_name,
            )
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            pack_folder_name = f"{pack_type}_packs"
            world_json_path = os.path.join(world_dir, f"world_{pack_folder_name}.json")
            await self._remove_pack_from_world_json(world_json_path, pack_uuid)

    async def reorder_addons(
        self, uuids: List[str], pack_type: str, world_name: Optional[str] = None
    ) -> None:
        """Reorder active packs using exactly the existing UUID set.

        Select ``behavior`` or ``resource`` packs; an omitted world selects the active
        world.
        """
        async with self.server.operation_lock:
            if not uuids or not pack_type:
                raise MissingArgumentError("UUID list and pack type are required.")
            if pack_type not in ("behavior", "resource"):
                raise UserInputError("Pack type must be 'behavior' or 'resource'.")
            if world_name is None:
                world_name = await self.server.get_world_name()
            self.logger.info(
                "Reordering %s packs in world '%s'.", pack_type, world_name
            )
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            pack_folder_name = f"{pack_type}_packs"
            world_json_path = os.path.join(world_dir, f"world_{pack_folder_name}.json")
            lock = self.server.get_file_lock(world_json_path)
            async with lock:
                original_packs_list = await self._read_world_activation_json(
                    world_json_path
                )
                original_uuids = [
                    p.get("pack_id") for p in original_packs_list if p.get("pack_id")
                ]
                if set(uuids) != set(original_uuids):
                    raise UserInputError(
                        "The provided UUID list does not contain the exact same set of active UUIDs. Disabling/Enabling must be done via their respective endpoints."
                    )
                if len(uuids) != len(original_uuids):
                    raise UserInputError("The provided UUID list contains duplicates.")
                pack_map = {
                    p.get("pack_id"): p for p in original_packs_list if p.get("pack_id")
                }
                new_packs_list = [pack_map[uuid] for uuid in uuids]
                try:
                    await save_json(new_packs_list, world_json_path, indent=2)
                    self.logger.info(
                        "Successfully reordered %s packs in world '%s'.",
                        pack_type,
                        world_name,
                    )
                except OSError as e:
                    raise FileOperationError(
                        f"Failed to write reordered activation file: {e}"
                    ) from e

    async def export_addon(
        self,
        pack_uuid: str,
        pack_type: str,
        export_dir: str,
        world_name: Optional[str] = None,
    ) -> str:
        """Export a pack selected by UUID and type, returning its ``.mcpack`` path.

        Create the export directory if needed; an omitted world selects the active
        world.
        """
        async with self.server.operation_lock:
            if not pack_uuid or not pack_type or (not export_dir):
                raise MissingArgumentError(
                    "Pack UUID, pack type, and export directory are required."
                )
            if pack_type not in ("behavior", "resource"):
                raise UserInputError("Pack type must be 'behavior' or 'resource'.")
            if world_name is None:
                world_name = await self.server.get_world_name()
            self.logger.info(
                "Exporting %s pack '%s' from world '%s'.",
                pack_type,
                pack_uuid,
                world_name,
            )
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            pack_folder_name = f"{pack_type}_packs"
            physical_packs = await self._scan_physical_packs(
                world_dir, pack_folder_name
            )
            target_pack = next(
                (p for p in physical_packs if p["uuid"] == pack_uuid), None
            )
            if not target_pack:
                raise AppFileNotFoundError(
                    f"pack with UUID {pack_uuid}",
                    f"{pack_folder_name} in world '{world_name}'",
                )
            pack_name = target_pack["name"]
            pack_version = ".".join(map(str, target_pack["version"]))
            pack_source_path = target_pack["path"]
            safe_pack_name = re.sub('[<>:"/\\\\|?* ]', "_", pack_name)
            export_filename = f"{safe_pack_name}_{pack_version}.mcpack"
            export_file_path = os.path.join(export_dir, export_filename)
            await run_in_thread(os.makedirs, export_dir, exist_ok=True)
            try:
                self.logger.debug(
                    "Zipping '%s' to '%s'", pack_source_path, export_file_path
                )

                def _do_export():
                    import tempfile

                    from ....foundation.io import replace_file

                    fd, tmp_path = tempfile.mkstemp(
                        prefix=".bsm-addon-export-", suffix=".tmp", dir=export_dir
                    )
                    os.close(fd)
                    try:
                        with zipfile.ZipFile(
                            tmp_path, "w", zipfile.ZIP_DEFLATED
                        ) as zipf:
                            for root, dirs, files in os.walk(
                                pack_source_path, followlinks=False
                            ):
                                dirs[:] = [
                                    d
                                    for d in dirs
                                    if not os.path.islink(os.path.join(root, d))
                                ]
                                for file in files:
                                    file_path = os.path.join(root, file)
                                    if os.path.islink(file_path):
                                        continue
                                    archive_name = os.path.relpath(
                                        file_path, pack_source_path
                                    )
                                    zipf.write(file_path, archive_name)
                        with open(tmp_path, "r+b") as handle:
                            os.fsync(handle.fileno())
                        replace_file(tmp_path, export_file_path)
                    except BaseException:
                        with contextlib.suppress(OSError):
                            os.unlink(tmp_path)
                        raise

                await run_in_thread(_do_export)
                self.logger.info(
                    "Successfully exported addon '%s' to '%s'.",
                    pack_name,
                    export_file_path,
                )
                return export_file_path
            except (OSError, zipfile.BadZipFile) as e:
                raise FileOperationError(
                    f"Could not create addon archive for '{pack_name}': {e}"
                ) from e

    async def remove_addon(
        self, pack_uuid: str, pack_type: str, world_name: Optional[str] = None
    ) -> None:
        """Permanently remove pack files and their world activation entry.

        Remove the activation entry even if the physical pack is already absent.
        """
        async with self.server.operation_lock:
            if not pack_uuid or not pack_type:
                raise MissingArgumentError("Pack UUID and pack type are required.")
            if pack_type not in ("behavior", "resource"):
                raise UserInputError("Pack type must be 'behavior' or 'resource'.")
            if world_name is None:
                world_name = await self.server.get_world_name()
            self.logger.info(
                "Removing %s pack '%s' from world '%s'.",
                pack_type,
                pack_uuid,
                world_name,
            )
            world_dir = str(
                resolve_contained_path(
                    os.path.join(self.server.paths.server_dir, "worlds"),
                    world_name,
                    single_segment=True,
                )
            )
            pack_folder_name = f"{pack_type}_packs"
            physical_packs = await self._scan_physical_packs(
                world_dir, pack_folder_name
            )
            target_pack = next(
                (p for p in physical_packs if p["uuid"] == pack_uuid), None
            )
            world_json_path = os.path.join(world_dir, f"world_{pack_folder_name}.json")
            await self._remove_pack_from_world_json(world_json_path, pack_uuid)
            if not target_pack:
                self.logger.warning(
                    "Pack files for UUID '%s' not found. Cleaned activation JSON.",
                    pack_uuid,
                )
            else:
                pack_name = target_pack["name"]
                pack_source_path = target_pack["path"]
                try:
                    self.logger.debug("Deleting pack folder: %s", pack_source_path)
                    await run_in_thread(shutil.rmtree, pack_source_path)
                    self.logger.info(
                        "Successfully deleted files for pack '%s'.", pack_name
                    )
                except OSError as e:
                    raise FileOperationError(
                        f"Failed to delete addon folder for '{pack_name}': {e}"
                    ) from e
