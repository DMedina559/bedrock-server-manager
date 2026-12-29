"""Bedrock permissions component."""

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

import aiofiles.ospath

from ...error import (
    AppFileNotFoundError,
    ConfigParseError,
    FileOperationError,
    MissingArgumentError,
    UserInputError,
)
from ...foundation.io import load_json, save_json
from ...logging import log_operation_error
from ..data import PERMISSIONS

if TYPE_CHECKING:
    from ..server_instance import BedrockServer


class ServerPermissions:
    """Permissions operations for one Bedrock server."""

    def __init__(self, server: "BedrockServer") -> None:
        self.server = server
        self.logger = logging.LoggerAdapter(
            logging.getLogger(__name__), {"server_name": server.server_name}
        )

    async def set_player_permissions_batch(
        self, players: List[Dict[str, Any]]
    ) -> Tuple[List[str], List[str]]:
        """Set permission levels for a batch of players and return ``(applied_xuids, skipped_xuids)``."""
        async with self.server.get_file_lock(self.server.paths.permissions_json_path):
            if not await aiofiles.ospath.isdir(self.server.paths.server_dir):
                raise AppFileNotFoundError(
                    self.server.paths.server_dir, "Server directory"
                )
            valid_perms = ("operator", "member", "visitor")
            deduped: Dict[str, Tuple[str, Optional[str]]] = {}
            for item in players:
                xuid = item.get("xuid")
                permission_level = item.get("permission")
                player_name = item.get("name")
                if not xuid:
                    raise MissingArgumentError("Player XUID cannot be empty.")
                if not permission_level:
                    raise MissingArgumentError("Permission level cannot be empty.")
                perm_level_lower = str(permission_level).lower()
                if perm_level_lower not in valid_perms:
                    raise UserInputError(
                        f"Invalid permission '{perm_level_lower}'. Must be one of: {valid_perms}"
                    )
                xuid_str = str(xuid)
                prev_name = deduped[xuid_str][1] if xuid_str in deduped else None
                deduped[xuid_str] = (
                    perm_level_lower,
                    player_name if player_name is not None else prev_name,
                )

            permissions_list: List[Dict[str, Any]] = []
            if await aiofiles.ospath.isfile(self.server.paths.permissions_json_path):
                try:
                    loaded_data = await load_json(
                        self.server.paths.permissions_json_path
                    )
                    permissions_list = [
                        entry.model_dump(mode="json", exclude_unset=True)
                        for entry in PERMISSIONS.validate_python(loaded_data)
                    ]
                except ValueError as error:
                    raise ConfigParseError(
                        "Invalid permissions configuration."
                    ) from error
                except OSError as e:
                    raise FileOperationError(
                        f"Failed to read permissions '{self.server.paths.permissions_json_path}': {e}"
                    ) from e

            entries_by_xuid: Dict[str, Dict[str, Any]] = {
                str(entry["xuid"]): entry
                for entry in permissions_list
                if isinstance(entry, dict) and entry.get("xuid") is not None
            }
            applied: List[str] = []
            skipped: List[str] = []
            any_modified = False
            for xuid, (perm_level_lower, player_name) in deduped.items():
                modified = False
                entry = entries_by_xuid.get(xuid)
                if entry is not None:
                    if entry.get("permission") != perm_level_lower:
                        entry["permission"] = perm_level_lower
                        modified = True
                    if player_name and entry.get("name") != player_name:
                        entry["name"] = player_name
                        modified = True
                else:
                    effective_name = player_name if player_name else xuid
                    new_entry = {
                        "permission": perm_level_lower,
                        "xuid": xuid,
                        "name": effective_name,
                    }
                    permissions_list.append(new_entry)
                    entries_by_xuid[xuid] = new_entry
                    modified = True
                if modified:
                    applied.append(xuid)
                    any_modified = True
                else:
                    skipped.append(xuid)

            if any_modified:
                try:
                    await save_json(
                        permissions_list,
                        self.server.paths.permissions_json_path,
                        indent=4,
                    )
                    self.logger.debug(
                        "Successfully updated permissions for %s player(s) for '%s'.",
                        len(applied),
                        self.server.server_name,
                    )
                except OSError as e:
                    raise FileOperationError(
                        f"Failed to write permissions '{self.server.paths.permissions_json_path}': {e}"
                    ) from e
            return applied, skipped

    async def set_player_permission(
        self, xuid: str, permission_level: str, player_name: Optional[str] = None
    ) -> None:
        """Set the permission level for a player asynchronously."""
        await self.set_player_permissions_batch(
            [{"xuid": xuid, "permission": permission_level, "name": player_name}]
        )

    async def remove_player_permissions_batch(
        self, xuids: List[str]
    ) -> Tuple[List[str], List[str]]:
        """Remove permission entries for a batch of XUIDs and return ``(applied, skipped)``."""
        async with self.server.get_file_lock(self.server.paths.permissions_json_path):
            if not await aiofiles.ospath.isdir(self.server.paths.server_dir):
                raise AppFileNotFoundError(
                    self.server.paths.server_dir, "Server directory"
                )
            normalized = [str(xuid).strip() for xuid in xuids]
            if not await aiofiles.ospath.isfile(
                self.server.paths.permissions_json_path
            ):
                return [], normalized

            try:
                loaded_data = await load_json(self.server.paths.permissions_json_path)
                permissions_list = [
                    entry.model_dump(mode="json", exclude_unset=True)
                    for entry in PERMISSIONS.validate_python(loaded_data)
                ]
            except ValueError as error:
                raise ConfigParseError("Invalid permissions configuration.") from error
            except OSError as e:
                raise FileOperationError(
                    f"Failed to read permissions '{self.server.paths.permissions_json_path}': {e}"
                ) from e

            existing_xuids = {
                str(entry["xuid"])
                for entry in permissions_list
                if isinstance(entry, dict) and entry.get("xuid") is not None
            }
            to_remove = set(normalized)
            applied = [xuid for xuid in normalized if xuid in existing_xuids]
            skipped = [xuid for xuid in normalized if xuid not in existing_xuids]

            if applied:
                updated_list = [
                    entry
                    for entry in permissions_list
                    if not (
                        isinstance(entry, dict)
                        and entry.get("xuid") is not None
                        and str(entry["xuid"]) in to_remove
                    )
                ]
                try:
                    await save_json(
                        updated_list,
                        self.server.paths.permissions_json_path,
                        indent=4,
                    )
                    self.logger.debug(
                        "Successfully removed permissions for %s player(s) for '%s'.",
                        len(applied),
                        self.server.server_name,
                    )
                except OSError as e:
                    raise FileOperationError(
                        f"Failed to write permissions '{self.server.paths.permissions_json_path}': {e}"
                    ) from e

            return applied, skipped

    async def get_formatted_permissions(self, storage: Any) -> List[Dict[str, Any]]:
        """Return permissions and maps XUIDs to known player names asynchronously."""
        if not await aiofiles.ospath.isdir(self.server.paths.server_dir):
            raise AppFileNotFoundError(self.server.paths.server_dir, "Server directory")
        if not await aiofiles.ospath.isfile(self.server.paths.permissions_json_path):
            raise AppFileNotFoundError(
                self.server.paths.permissions_json_path, "Permissions file"
            )
        self.logger.debug(
            "Server '%s': Reading and processing permissions from %s",
            self.server.server_name,
            self.server.paths.permissions_json_path,
        )
        raw_permissions: List[Dict[str, Any]] = []
        try:
            loaded_data = await load_json(self.server.paths.permissions_json_path)
            raw_permissions = [
                entry.model_dump(mode="json", exclude_unset=True)
                for entry in PERMISSIONS.validate_python(loaded_data)
            ]
        except ValueError as e:
            raise ConfigParseError(f"Invalid JSON in permissions file: {e}") from e
        except OSError as e:
            raise FileOperationError(
                f"OSError reading permissions file '{self.server.paths.permissions_json_path}': {e}"
            ) from e
        try:
            known_players = list(await storage.get_all_players())
            player_map = {
                str(p["xuid"]): str(p["name"])
                for p in known_players
                if p.get("xuid") and p.get("name")
            }
        except Exception as e:
            log_operation_error(
                self.logger,
                "Error retrieving known players from database: %s. Will use XUIDs as names where needed.",
                e,
                error=e,
            )
            player_map = {}
        processed_list: List[Dict[str, Any]] = []
        for entry in raw_permissions:
            if isinstance(entry, dict) and "xuid" in entry and ("permission" in entry):
                xuid = str(entry["xuid"])
                name = player_map.get(
                    xuid, entry.get("name", f"Unknown (XUID: {xuid})")
                )
                processed_list.append(
                    {
                        "xuid": xuid,
                        "name": name,
                        "permission_level": str(entry["permission"]),
                    }
                )
            else:
                self.logger.warning(
                    "Skipping malformed entry in '%s': %s",
                    self.server.paths.permissions_json_path,
                    entry,
                )
        processed_list.sort(key=lambda p: str(p.get("name", "")).lower())
        return processed_list
