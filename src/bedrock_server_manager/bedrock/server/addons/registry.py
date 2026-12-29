"""World pack JSON activation and physical pack scanning helpers."""

from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING, Any, Dict, List

import aiofiles
import aiofiles.ospath

from ....error import AppFileNotFoundError, ConfigParseError, FileOperationError
from ....foundation.concurrency import run_in_thread
from ....foundation.io import load_json, save_json
from ....logging import log_operation_error

if TYPE_CHECKING:
    from ...manifests import PackManifest
    from ...server_instance import BedrockServer


class _AddonRegistryMixin:
    """World pack JSON registry and physical pack scanning for ServerAddons."""

    server: BedrockServer
    logger: logging.Logger | logging.LoggerAdapter[logging.Logger]

    if TYPE_CHECKING:

        async def _extract_manifest_info(self, manifest_path: str) -> PackManifest: ...

    async def _update_world_pack_json_file(
        self, world_json_file_path: str, pack_uuid: str, pack_version_list: List[int]
    ) -> None:
        """Add or update an activation entry without downgrading a valid pack version."""
        json_filename_basename = os.path.basename(world_json_file_path)
        self.logger.debug(
            "Updating world pack JSON '%s' for UUID: %s, Version: %s",
            json_filename_basename,
            pack_uuid,
            pack_version_list,
        )
        lock = self.server.get_file_lock(world_json_file_path)
        async with lock:
            packs_list = []
            try:
                if await aiofiles.ospath.exists(world_json_file_path):
                    async with aiofiles.open(
                        world_json_file_path, "r", encoding="utf-8"
                    ) as f:
                        content = await f.read()
                        if content.strip():
                            loaded_packs = json.loads(content)
                            if isinstance(loaded_packs, list):
                                packs_list = loaded_packs
                            else:
                                self.logger.warning(
                                    "'%s' content not a list. Will overwrite.",
                                    json_filename_basename,
                                )
            except ValueError as e:
                self.logger.warning(
                    "Invalid JSON in '%s'. Will overwrite. Error: %s",
                    json_filename_basename,
                    e,
                )
            except OSError as e:
                raise FileOperationError(
                    f"Failed to read world pack JSON '{json_filename_basename}': {e}"
                ) from e
            pack_entry_found = False
            input_version_tuple = tuple(pack_version_list)
            for i, existing_pack_entry in enumerate(packs_list):
                if (
                    isinstance(existing_pack_entry, dict)
                    and existing_pack_entry.get("pack_id") == pack_uuid
                ):
                    pack_entry_found = True
                    existing_version_list = existing_pack_entry.get("version")
                    if (
                        isinstance(existing_version_list, list)
                        and len(existing_version_list) == 3
                    ):
                        existing_version_tuple = tuple(existing_version_list)
                        if input_version_tuple != existing_version_tuple:
                            if input_version_tuple > existing_version_tuple:
                                self.logger.debug(
                                    "Updating pack '%s' in '%s' from v%s to v%s.",
                                    pack_uuid,
                                    json_filename_basename,
                                    existing_version_list,
                                    pack_version_list,
                                )
                            elif input_version_tuple < existing_version_tuple:
                                self.logger.warning(
                                    "Downgrading pack '%s' in '%s' from v%s to v%s.",
                                    pack_uuid,
                                    json_filename_basename,
                                    existing_version_list,
                                    pack_version_list,
                                )
                                self.logger.warning(
                                    "Downgrading packs can cause compatibility issues or data loss."
                                )
                            packs_list[i] = {
                                "pack_id": pack_uuid,
                                "version": pack_version_list,
                            }
                    else:
                        self.logger.warning(
                            "Pack '%s' in '%s' has invalid version. Overwriting with v%s.",
                            pack_uuid,
                            json_filename_basename,
                            pack_version_list,
                        )
                        packs_list[i] = {
                            "pack_id": pack_uuid,
                            "version": pack_version_list,
                        }
                    break
            if not pack_entry_found:
                self.logger.debug(
                    "Adding new pack '%s' v%s to '%s'.",
                    pack_uuid,
                    pack_version_list,
                    json_filename_basename,
                )
                packs_list.append({"pack_id": pack_uuid, "version": pack_version_list})
            try:
                await run_in_thread(
                    os.makedirs, os.path.dirname(world_json_file_path), exist_ok=True
                )
                await save_json(packs_list, world_json_file_path, indent=2)
                self.logger.debug(
                    "Successfully wrote updated packs to '%s'.", json_filename_basename
                )
            except OSError as e:
                raise FileOperationError(
                    f"Failed to write world pack JSON '{json_filename_basename}': {e}"
                ) from e

    async def _scan_physical_packs(
        self, world_dir: str, pack_folder_name: str
    ) -> List[Dict[str, Any]]:
        """Return manifest records with name, UUID, version and filesystem path.

        Skip invalid manifests; missing folders produce an empty list.
        """
        pack_base_dir = os.path.join(world_dir, pack_folder_name)
        if not await aiofiles.ospath.isdir(pack_base_dir):
            return []
        installed_packs = []
        for pack_dir_name in await run_in_thread(os.listdir, pack_base_dir):
            pack_full_path = os.path.join(pack_base_dir, pack_dir_name)
            if await aiofiles.ospath.isdir(pack_full_path):
                try:
                    manifest = await self._extract_manifest_info(pack_full_path)
                    uuid = manifest.header.uuid
                    version = manifest.header.version
                    name = manifest.header.name
                    # Keep Minecraft extension fields out of the public listing.
                    subpacks = [
                        item.model_dump(
                            mode="json",
                            exclude_unset=True,
                            include={"folder_name", "name", "memory_tier"},
                        )
                        for item in manifest.subpacks
                    ]
                    if name == "pack.name":
                        version_str = f"_{'.'.join(map(str, version))}"
                        if pack_dir_name.endswith(version_str):
                            name = pack_dir_name[: -len(version_str)]
                        else:
                            name = pack_dir_name
                    installed_packs.append(
                        {
                            "name": name,
                            "uuid": uuid,
                            "version": version,
                            "path": pack_full_path,
                            "subpacks": subpacks,
                        }
                    )
                except (AppFileNotFoundError, ConfigParseError) as e:
                    self.logger.warning(
                        "Could not read manifest for pack in '%s'. Skipping. Reason: %s",
                        pack_full_path,
                        e,
                    )
        return installed_packs

    async def _read_world_activation_json(
        self, world_json_file_path: str
    ) -> List[Dict[str, Any]]:
        """Read world activation entries, returning an empty list for missing or invalid
        data.
        """
        if not await aiofiles.ospath.exists(world_json_file_path):
            return []
        try:
            data = await load_json(world_json_file_path)
            if data is None:
                return []
            if isinstance(data, list):
                return data
            else:
                self.logger.warning(
                    "File '%s' does not contain a JSON list. Treating as empty.",
                    world_json_file_path,
                )
                return []
        except (ValueError, OSError) as e:
            log_operation_error(
                self.logger,
                "Failed to read or parse '%s': %s",
                world_json_file_path,
                e,
                error=e,
            )
            return []

    async def _compare_physical_and_activated(
        self, physical: List[Dict[str, Any]], activated: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Reconcile physical and activated packs into sorted status records.

        Physical-only packs are ``INACTIVE``; activation-only packs are ``ORPHANED``.
        """
        results = []
        valid_activated = [entry for entry in activated if isinstance(entry, dict)]
        activated_uuids = {
            entry["pack_id"] for entry in valid_activated if "pack_id" in entry
        }
        for p_pack in physical:
            status = "ACTIVE" if p_pack["uuid"] in activated_uuids else "INACTIVE"
            pack_info = {
                "name": p_pack["name"],
                "uuid": p_pack["uuid"],
                "version": p_pack["version"],
                "status": status,
                "subpacks": p_pack.get("subpacks", []),
                "path": p_pack.get("path"),
            }
            if status == "ACTIVE":
                entry = next(
                    (a for a in valid_activated if a.get("pack_id") == p_pack["uuid"]),
                    None,
                )
                if entry and "subpack" in entry:
                    pack_info["active_subpack"] = entry["subpack"]
            results.append(pack_info)
        physical_uuids = {p["uuid"] for p in physical}
        orphaned_uuids = activated_uuids - physical_uuids
        for orphan_uuid in orphaned_uuids:
            orphan_entry = next(
                (a for a in valid_activated if a.get("pack_id") == orphan_uuid), None
            )
            orphan_version = (
                orphan_entry.get("version", [0, 0, 0]) if orphan_entry else [0, 0, 0]
            )
            results.append(
                {
                    "name": "Unknown (Orphaned)",
                    "uuid": orphan_uuid,
                    "version": orphan_version,
                    "status": "ORPHANED",
                }
            )
        activated_order = list(
            dict.fromkeys(
                entry["pack_id"] for entry in valid_activated if "pack_id" in entry
            )
        )
        active_packs = []
        for uuid in activated_order:
            found = next(
                (r for r in results if r["uuid"] == uuid and r["status"] == "ACTIVE"),
                None,
            )
            if found:
                active_packs.append(found)
        inactive_packs = [r for r in results if r["status"] != "ACTIVE"]
        inactive_packs_sorted = sorted(inactive_packs, key=lambda x: x["name"])
        return active_packs + inactive_packs_sorted

    async def _remove_pack_from_world_json(
        self, world_json_file_path: str, pack_uuid: str
    ) -> None:
        """Remove a UUID from the world activation file if present."""
        json_filename = os.path.basename(world_json_file_path)
        lock = self.server.get_file_lock(world_json_file_path)
        async with lock:
            if not await aiofiles.ospath.exists(world_json_file_path):
                self.logger.debug(
                    "Activation file '%s' not found. Nothing to remove.", json_filename
                )
                return
            original_packs_list = await self._read_world_activation_json(
                world_json_file_path
            )
            if not original_packs_list:
                return
            updated_packs_list = [
                p
                for p in original_packs_list
                if not (isinstance(p, dict) and p.get("pack_id") == pack_uuid)
            ]
            if len(original_packs_list) == len(updated_packs_list):
                self.logger.debug(
                    "Pack UUID '%s' not found in '%s'. No changes made.",
                    pack_uuid,
                    json_filename,
                )
                return
            try:
                await save_json(updated_packs_list, world_json_file_path, indent=2)
                self.logger.debug(
                    "Removed pack '%s' from activation file '%s'.",
                    pack_uuid,
                    json_filename,
                )
            except OSError as e:
                raise FileOperationError(
                    f"Failed to write updated activation file '{json_filename}': {e}"
                ) from e
