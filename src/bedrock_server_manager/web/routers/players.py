"""FastAPI router for central player database management."""

import logging

from fastapi import APIRouter, Depends, Security

from ...api import player as player_api
from ...context import AppContext
from ...models import (
    AddPlayersManuallyRequest,
    AddPlayersManuallyResponse,
    AddPlayersPayload,
    GetAllKnownPlayersRequest,
    GetAllKnownPlayersResponse,
    RemovePlayersPayload,
    RemovePlayersRequest,
    RemovePlayersResponse,
    ScanAndUpdatePlayerDbRequest,
    ScanAndUpdatePlayerDbResponse,
    UpdatePlayerPayload,
    UpdatePlayerRequest,
    UpdatePlayerResponse,
)
from ..deps import get_app_context
from ..deps.auth import require_permissions
from ..schemas import UserResponse
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)

router = APIRouter()


@router.put(
    "/api/players/scan",
    operation_id="scan_players",
    tags=["Player Management"],
    response_model=ScanAndUpdatePlayerDbResponse,
)
async def put_scan_players(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ScanAndUpdatePlayerDbResponse:
    """
    Scans all server logs to discover and update the central player database.
    """
    identity = current_user.username
    logger.info("Request to scan logs for players by user '%s'.", identity)
    return await player_api.scan_and_update_player_db(
        request=ScanAndUpdatePlayerDbRequest(), app_context=app_context
    )


@router.get(
    "/api/players/get",
    operation_id="list_players",
    tags=["Player Management"],
    response_model=GetAllKnownPlayersResponse,
)
async def get_all_players(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetAllKnownPlayersResponse:
    """Return the list of all known players from the central player database."""
    identity = current_user.username
    logger.debug("Request to retrieve all players by user '%s'.", identity)
    result = await player_api.get_all_known_players(
        request=GetAllKnownPlayersRequest(), app_context=app_context
    )

    logger.debug(
        "API Get All Players: Successfully retrieved %s players. Message: %s",
        len(result.players),
        result.message,
    )
    return result


@router.post(
    "/api/players/add",
    operation_id="add_players",
    tags=["Player Management"],
    response_model=AddPlayersManuallyResponse,
)
async def post_add_players(
    payload: AddPlayersPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> AddPlayersManuallyResponse:
    """
    Manually adds or updates player entries in the central player database.
    """
    identity = current_user.username
    logger.info(
        "Player registration requested by user '%s' (%s entries).",
        identity,
        len(payload.players),
    )
    return await player_api.add_players_manually(
        request=AddPlayersManuallyRequest(players=payload.players),
        app_context=app_context,
    )


@router.put(
    "/api/players/{xuid}",
    operation_id="update_player",
    tags=["Player Management"],
    response_model=UpdatePlayerResponse,
)
async def put_update_player(
    xuid: str,
    payload: UpdatePlayerPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> UpdatePlayerResponse:
    """Update an existing player's gamertag and/or XUID in the central player database."""
    identity = current_user.username
    logger.info(
        "Player update requested by user '%s' for XUID '%s'.",
        identity,
        xuid,
    )
    return await player_api.update_player(
        request=UpdatePlayerRequest(
            current_xuid=xuid, name=payload.name, xuid=payload.xuid
        ),
        app_context=app_context,
    )


@router.delete(
    "/api/players/remove",
    operation_id="remove_players",
    tags=["Player Management"],
    response_model=RemovePlayersResponse,
)
async def delete_remove_players(
    payload: RemovePlayersPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> RemovePlayersResponse:
    """Remove one or more players from the central player database by XUID."""
    identity = current_user.username
    logger.info(
        "Player removal requested by user '%s' (%s entries).",
        identity,
        len(payload.players),
    )
    return await player_api.remove_players(
        request=RemovePlayersRequest(players=payload.players),
        app_context=app_context,
    )
