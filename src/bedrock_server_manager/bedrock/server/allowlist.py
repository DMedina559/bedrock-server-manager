"""Bedrock allowlist component."""

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Tuple

import aiofiles.ospath

from ...error import (
    AppFileNotFoundError,
    ConfigParseError,
    FileOperationError,
    MissingArgumentError,
)
from ...foundation.io import load_json, save_json
from ..data import ALLOWLIST

if TYPE_CHECKING:
    from ..server_instance import BedrockServer


class ServerAllowlist:
    """Allowlist operations for one Bedrock server."""

    def __init__(self, server: "BedrockServer") -> None:
        self.server = server
        self.logger = logging.LoggerAdapter(
            logging.getLogger(__name__), {"server_name": server.server_name}
        )

    async def get_allowlist(self) -> List[Dict[str, Any]]:
        """Reads the ``allowlist.json`` file asynchronously and returns its contents."""
        self.logger.debug(
            "Server '%s': Loading allowlist from %s",
            self.server.server_name,
            self.server.paths.allowlist_json_path,
        )
        if not await aiofiles.ospath.isdir(self.server.paths.server_dir):
            raise AppFileNotFoundError(self.server.paths.server_dir, "Server directory")
        allowlist_entries: List[Dict[str, Any]] = []
        if await aiofiles.ospath.isfile(self.server.paths.allowlist_json_path):
            file_size = await aiofiles.ospath.getsize(
                self.server.paths.allowlist_json_path
            )
            if file_size == 0:
                return []
            try:
                loaded_data = await load_json(self.server.paths.allowlist_json_path)
                allowlist_entries = [
                    entry.model_dump(mode="json", exclude_unset=True)
                    for entry in ALLOWLIST.validate_python(loaded_data)
                ]
            except ValueError as e:
                raise ConfigParseError(
                    f"Invalid JSON in allowlist '{self.server.paths.allowlist_json_path}': {e}"
                ) from e
            except OSError as e:
                raise FileOperationError(
                    f"Failed to read allowlist '{self.server.paths.allowlist_json_path}': {e}"
                ) from e
        else:
            self.logger.debug(
                "Allowlist file '%s' does not exist. Returning empty list.",
                self.server.paths.allowlist_json_path,
            )
        return allowlist_entries

    async def sync_player_rename(self, xuid: str, new_name: str) -> bool:
        """Update matching XUID entry in ``allowlist.json`` to ``new_name``.

        Returns ``True`` if an entry was modified and persisted.
        """
        clean_xuid = xuid.strip()
        clean_name = new_name.strip()
        if not clean_xuid or not clean_name:
            return False
        if not await aiofiles.ospath.isfile(self.server.paths.allowlist_json_path):
            return False
        async with self.server.get_file_lock(self.server.paths.allowlist_json_path):
            entries = await self.get_allowlist()
            changed = False
            for entry in entries:
                if (
                    isinstance(entry, dict)
                    and str(entry.get("xuid") or "").strip() == clean_xuid
                    and entry.get("name") != clean_name
                ):
                    entry["name"] = clean_name
                    changed = True
            if not changed:
                return False
            await save_json(entries, self.server.paths.allowlist_json_path)
            self.logger.info(
                "Server '%s': Synced allowlist gamertag for XUID %s to '%s'.",
                self.server.server_name,
                clean_xuid,
                clean_name,
            )
            return True

    async def add_to_allowlist_batch(
        self, players_to_add: List[Dict[str, Any]]
    ) -> Tuple[List[str], List[str]]:
        """Add players to the allowlist and return ``(applied_names, skipped_names)``."""
        async with self.server.get_file_lock(self.server.paths.allowlist_json_path):
            if not isinstance(players_to_add, list):
                raise TypeError(
                    "Input 'players_to_add' must be a list of dictionaries."
                )
            if not await aiofiles.ospath.isdir(self.server.paths.server_dir):
                raise AppFileNotFoundError(
                    self.server.paths.server_dir, "Server directory"
                )
            self.logger.debug(
                "Server '%s': Adding %s player(s) to allowlist.",
                self.server.server_name,
                len(players_to_add),
            )
            current_allowlist = await self.get_allowlist()
            existing_by_name_lower: Dict[str, Dict[str, Any]] = {
                p["name"].lower(): p
                for p in current_allowlist
                if isinstance(p, dict) and isinstance(p.get("name"), str) and p["name"]
            }
            applied: List[str] = []
            skipped: List[str] = []
            processed_in_batch: set[str] = set()
            for player_entry in players_to_add:
                if (
                    not isinstance(player_entry, dict)
                    or not player_entry.get("name")
                    or (not isinstance(player_entry.get("name"), str))
                ):
                    self.logger.warning(
                        "Skipping invalid player entry for allowlist: %s", player_entry
                    )
                    continue
                player_name = player_entry["name"]
                key = player_name.lower()
                if key in processed_in_batch:
                    skipped.append(player_name)
                    self.logger.debug(
                        "Player '%s' already processed in this batch. Skipping.",
                        player_name,
                    )
                    continue
                processed_in_batch.add(key)

                desired_ignore = bool(player_entry.get("ignoresPlayerLimit", False))
                desired_xuid = player_entry.get("xuid")
                existing = existing_by_name_lower.get(key)
                if existing is None:
                    entry_to_save: Dict[str, Any] = {
                        "name": player_name,
                        "ignoresPlayerLimit": desired_ignore,
                    }
                    if desired_xuid:
                        entry_to_save["xuid"] = desired_xuid
                    current_allowlist.append(entry_to_save)
                    existing_by_name_lower[key] = entry_to_save
                    applied.append(player_name)
                    self.logger.debug(
                        "Player '%s' prepared for allowlist addition.", player_name
                    )
                else:
                    modified = False
                    if existing.get("name") != player_name:
                        existing["name"] = player_name
                        modified = True
                    if (
                        bool(existing.get("ignoresPlayerLimit", False))
                        != desired_ignore
                    ):
                        existing["ignoresPlayerLimit"] = desired_ignore
                        modified = True
                    if desired_xuid and existing.get("xuid") != desired_xuid:
                        existing["xuid"] = desired_xuid
                        modified = True
                    if modified:
                        applied.append(player_name)
                        self.logger.debug(
                            "Player '%s' prepared for allowlist update.", player_name
                        )
                    else:
                        skipped.append(player_name)
                        self.logger.debug(
                            "Player '%s' already in allowlist with matching fields. Skipping.",
                            player_name,
                        )
            if applied:
                try:
                    await save_json(
                        current_allowlist,
                        self.server.paths.allowlist_json_path,
                        indent=4,
                    )
                    self.logger.debug(
                        "Successfully updated allowlist for '%s'. %s player(s) added or updated.",
                        self.server.server_name,
                        len(applied),
                    )
                except OSError as e:
                    raise FileOperationError(
                        f"Failed to write allowlist '{self.server.paths.allowlist_json_path}': {e}"
                    ) from e
            else:
                self.logger.debug(
                    "No allowlist changes for '%s'.",
                    self.server.server_name,
                )
            return applied, skipped

    async def add_to_allowlist(self, players_to_add: List[Dict[str, Any]]) -> int:
        """Adds players to the allowlist asynchronously."""
        applied, _ = await self.add_to_allowlist_batch(players_to_add)
        return len(applied)

    async def remove_from_allowlist_batch(
        self, player_names_to_remove: List[str]
    ) -> Tuple[List[str], List[str]]:
        """Remove players from the allowlist and return ``(applied_names, skipped_names)``."""
        async with self.server.get_file_lock(self.server.paths.allowlist_json_path):
            if not await aiofiles.ospath.isdir(self.server.paths.server_dir):
                raise AppFileNotFoundError(
                    self.server.paths.server_dir, "Server directory"
                )
            current_allowlist = await self.get_allowlist()
            existing_names_lower = {
                p.get("name", "").lower()
                for p in current_allowlist
                if isinstance(p, dict) and p.get("name")
            }
            applied: List[str] = []
            skipped: List[str] = []
            remove_keys: set[str] = set()
            for player_name in player_names_to_remove:
                if not isinstance(player_name, str) or not player_name:
                    raise MissingArgumentError(
                        "Player name to remove cannot be empty and must be a string."
                    )
                key = player_name.lower()
                if key in existing_names_lower and key not in remove_keys:
                    remove_keys.add(key)
                    applied.append(player_name)
                else:
                    skipped.append(player_name)
            if applied:
                updated_allowlist = [
                    p
                    for p in current_allowlist
                    if not (
                        isinstance(p, dict) and p.get("name", "").lower() in remove_keys
                    )
                ]
                try:
                    await save_json(
                        updated_allowlist,
                        self.server.paths.allowlist_json_path,
                        indent=4,
                    )
                    self.logger.debug(
                        "Successfully removed %s player(s) from allowlist for '%s'.",
                        len(applied),
                        self.server.server_name,
                    )
                except OSError as e:
                    raise FileOperationError(
                        f"Failed to write allowlist '{self.server.paths.allowlist_json_path}': {e}"
                    ) from e
            return applied, skipped

    async def remove_from_allowlist(self, player_name_to_remove: str) -> bool:
        """Remove a player from the allowlist asynchronously."""
        if not isinstance(player_name_to_remove, str) or not player_name_to_remove:
            raise MissingArgumentError(
                "Player name to remove cannot be empty and must be a string."
            )
        applied, _ = await self.remove_from_allowlist_batch([player_name_to_remove])
        return bool(applied)
