# bedrock_server_manager/api/player.py
"""Provide API functions for managing the central player database."""

import logging

from ..bedrock.player import discover_and_store_players
from ..context import AppContext
from ..error import BSMError
from ..events import trigger_event
from ..models.common import FailureInfo, PlayerInfo
from ..models.player import (
    AddPlayersManuallyRequest,
    AddPlayersManuallyResponse,
    GetAllKnownPlayersRequest,
    GetAllKnownPlayersResponse,
    RemovePlayersRequest,
    RemovePlayersResponse,
    ScanAndUpdatePlayerDbRequest,
    ScanAndUpdatePlayerDbResponse,
    UpdatePlayerRequest,
    UpdatePlayerResponse,
)
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope

logger = logging.getLogger(__name__)


@api_method("add_players_manually", required_scope=PluginScope.PLAYERS_MANAGE)
@trigger_event(before="before_players_add", after="after_players_add", identity_keys=())
async def add_players_manually(
    request: AddPlayersManuallyRequest, *, app_context: AppContext
) -> AddPlayersManuallyResponse:
    """Adds or updates player data in the database."""
    logger.debug("Registering %s player entries.", len(request.players))
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    players_data = [
        {"name": player.name.strip(), "xuid": player.xuid.strip()}
        for player in request.players
    ]
    applied, skipped, conflicts = await storage.save_players_detailed(players_data)
    failed = {
        xuid: FailureInfo(code="conflict", message=msg)
        for xuid, msg in conflicts.items()
    }
    if failed:
        message = (
            f"Completed with {len(applied)} saved/updated, "
            f"{len(skipped)} unchanged, {len(failed)} failed."
        )
    elif applied and skipped:
        message = f"Saved/updated {len(applied)} player(s); {len(skipped)} unchanged."
    elif applied:
        message = f"Saved/updated {len(applied)} player(s)."
    else:
        message = f"No changes applied ({len(skipped)} unchanged)."
    return AddPlayersManuallyResponse.model_validate(
        {
            "message": message,
            "applied": applied,
            "skipped": skipped,
            "failed": failed,
        }
    )


@api_method("update_player", required_scope=PluginScope.PLAYERS_MANAGE)
@trigger_event(
    before="before_player_update",
    after="after_player_update",
    identity_keys=("current_xuid",),
)
async def update_player(
    request: UpdatePlayerRequest, *, app_context: AppContext
) -> UpdatePlayerResponse:
    """Updates an existing player's gamertag and/or XUID in the database."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    updated = await storage.update_player(
        request.current_xuid.strip(),
        name=request.name.strip(),
        xuid=request.xuid.strip(),
    )
    return UpdatePlayerResponse(
        status="success",
        message=f"Updated player '{updated['name']}' ({updated['xuid']}).",
        player=PlayerInfo(name=updated["name"], xuid=updated["xuid"]),
    )


@api_method("remove_players", required_scope=PluginScope.PLAYERS_MANAGE)
@trigger_event(
    before="before_players_remove", after="after_players_remove", identity_keys=()
)
async def remove_players(
    request: RemovePlayersRequest, *, app_context: AppContext
) -> RemovePlayersResponse:
    """Removes one or more players from the central player database by XUID."""
    xuids = [xuid.strip() for xuid in request.players]
    logger.debug("Removing %s player entries.", len(xuids))
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    applied, skipped = await storage.remove_players(xuids)
    if applied and skipped:
        message = f"Removed {len(applied)} player(s); {len(skipped)} not found."
    elif applied:
        message = f"Removed {len(applied)} player(s)."
    else:
        message = f"No players removed ({len(skipped)} not found)."
    return RemovePlayersResponse.model_validate(
        {
            "message": message,
            "applied": applied,
            "skipped": skipped,
        }
    )


@api_method("get_all_known_players", required_scope=PluginScope.PLAYERS_READ)
async def get_all_known_players(
    request: GetAllKnownPlayersRequest, *, app_context: AppContext
) -> GetAllKnownPlayersResponse:
    """Return all player data from the database."""
    logger.debug("Request to get all known players.")
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    players = list(await storage.get_all_players())
    return GetAllKnownPlayersResponse.model_validate(
        {"status": "success", "players": players}
    )


@api_method("scan_and_update_player_db", required_scope=PluginScope.PLAYERS_MANAGE)
@trigger_event(
    before="before_player_db_scan", after="after_player_db_scan", identity_keys=()
)
async def scan_and_update_player_db(
    request: ScanAndUpdatePlayerDbRequest, *, app_context: AppContext
) -> ScanAndUpdatePlayerDbResponse:
    """Scans all server logs to discover and save player data."""
    logger.debug("Request to scan all server logs and update player DB.")
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    base_dir = app_context.settings.get("paths.servers", "")
    scan_result = await discover_and_store_players(
        base_dir,
        server_provider=app_context.prepare_server,
        storage=app_context.storage,
    )
    return ScanAndUpdatePlayerDbResponse(
        status="partial" if scan_result.scan_errors else "success",
        message=f"Player discovery found {scan_result.unique_players_submitted_for_saving} unique players; {scan_result.actually_saved_or_updated_in_db} saved/updated.",
        details=scan_result,
    )
