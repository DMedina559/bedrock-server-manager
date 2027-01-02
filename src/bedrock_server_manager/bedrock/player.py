import logging
import os
from typing import TYPE_CHECKING, Any, Callable, Dict, List

import aiofiles.os
import aiofiles.ospath

if TYPE_CHECKING:
    from ..db.storage import Storage
    from .server_instance import BedrockServer

from ..error import (
    AppFileNotFoundError,
    FileOperationError,
    UserInputError,
)
from ..failures import classify_failure
from ..logging import log_operation_error
from ..models.common import PlayerScanDetails, PlayerScanError

logger = logging.getLogger(__name__)


def parse_player_string(player_string: str) -> List[Dict[str, str]]:
    """Parses a comma-separated string of 'player_name:xuid' pairs."""
    if not player_string or not isinstance(player_string, str):
        return []
    logger.debug("Parsing player argument string: '%s'", player_string)
    player_list: List[Dict[str, str]] = []
    player_pairs = [pair.strip() for pair in player_string.split(",") if pair.strip()]
    for pair in player_pairs:
        player_data = pair.split(":", 1)
        if len(player_data) != 2:
            raise UserInputError(
                f"Invalid player data format: '{pair}'. Expected 'name:xuid'."
            )
        player_name, player_id = player_data[0].strip(), player_data[1].strip()
        if not player_name or not player_id:
            raise UserInputError(f"Name and XUID cannot be empty in '{pair}'.")
        player_list.append({"name": player_name, "xuid": player_id})
    return player_list


async def discover_and_store_players(  # noqa: C901
    base_dir: str,
    *,
    server_provider: Callable[[str], "BedrockServer"],
    storage: "Storage",
    include_allowlist: bool = True,
) -> PlayerScanDetails:
    """Scans all server logs (and optionally allowlists) for player data and updates the central player database."""

    if not base_dir or not await aiofiles.ospath.isdir(base_dir):
        raise AppFileNotFoundError(str(base_dir), "Server base directory")

    all_discovered_from_logs: List[Dict[str, Any]] = []
    scan_errors_details: list[PlayerScanError] = []

    logger.debug(
        "Starting discovery of players from all server logs in '%s'.", base_dir
    )

    for server_name_candidate in await aiofiles.os.listdir(base_dir):
        potential_server_path = os.path.join(base_dir, server_name_candidate)
        if not await aiofiles.ospath.isdir(potential_server_path):
            continue

        logger.debug("Processing potential server '%s'.", server_name_candidate)
        try:
            server_instance = server_provider(server_name_candidate)
            is_installed = await server_instance.is_installed()

            if not is_installed:
                logger.debug(
                    "'%s' is not a valid Bedrock server installation. Skipping log scan.",
                    server_name_candidate,
                )
                continue

            players_in_log = await server_instance.player_tracker.scan_log_for_players()

            if players_in_log:
                for p in players_in_log:
                    all_discovered_from_logs.append(
                        {
                            "name": p["name"],
                            "xuid": p["xuid"],
                            "server_name": server_name_candidate,
                            "backfill_server_only": True,
                        }
                    )
                logger.debug(
                    "Found %s players in log for server '%s'.",
                    len(players_in_log),
                    server_name_candidate,
                )

            if include_allowlist:
                try:
                    allowlist_entries = await server_instance.allowlist.get_allowlist()
                    for entry in allowlist_entries or []:
                        if not isinstance(entry, dict):
                            continue
                        a_name = str(entry.get("name") or "").strip()
                        a_xuid = str(entry.get("xuid") or "").strip() or None
                        if a_name and a_xuid:
                            all_discovered_from_logs.append(
                                {
                                    "name": a_name,
                                    "xuid": a_xuid,
                                    "server_name": server_name_candidate,
                                    "backfill_server_only": True,
                                }
                            )
                except Exception as allow_err:
                    logger.debug(
                        "Skipping allowlist scan for server '%s': %s",
                        server_name_candidate,
                        allow_err,
                    )

        except FileOperationError as e:
            logger.warning(
                "Error scanning log for server '%s': %s", server_name_candidate, e
            )
            scan_errors_details.append(
                PlayerScanError(
                    server=server_name_candidate, error=classify_failure(e).error
                )
            )
        except Exception as e_instantiate:
            log_operation_error(
                logger,
                "Error processing server '%s' for player discovery: %s",
                server_name_candidate,
                e_instantiate,
                error=e_instantiate,
            )
            scan_errors_details.append(
                PlayerScanError(
                    server=server_name_candidate,
                    error=classify_failure(e_instantiate).error,
                )
            )

    saved_count = 0
    unique_players_to_save_map = {}
    if all_discovered_from_logs:
        unique_players_to_save_map = {p["xuid"]: p for p in all_discovered_from_logs}
        unique_players_to_save_list = list(unique_players_to_save_map.values())
        try:
            saved_count = int(await storage.save_players(unique_players_to_save_list))
        except (FileOperationError, Exception) as e_save:
            log_operation_error(
                logger,
                "Critical error saving player data to global DB: %s",
                e_save,
                error=e_save,
            )
            scan_errors_details.append(
                PlayerScanError(
                    server="GLOBAL_PLAYER_DB", error=classify_failure(e_save).error
                )
            )

    return PlayerScanDetails(
        total_entries_in_logs=len(all_discovered_from_logs),
        unique_players_submitted_for_saving=len(unique_players_to_save_map),
        actually_saved_or_updated_in_db=saved_count,
        scan_errors=scan_errors_details,
    )
