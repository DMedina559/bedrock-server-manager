"""FastAPI router for central player database management."""

import logging

from fastapi import APIRouter, Depends, Query, Security

from ...api import player as player_api
from ...context import AppContext
from ...models import (
    AddPlayersManuallyRequest,
    AddPlayersManuallyResponse,
    AddPlayersPayload,
    DeletePlayerCustomValueRequest,
    DeletePlayerCustomValueResponse,
    GetAllKnownPlayersRequest,
    GetAllKnownPlayersResponse,
    GetPlayerCustomValueRequest,
    GetPlayerCustomValueResponse,
    GetPlayerHistoryRequest,
    GetPlayerHistoryResponse,
    GetPlayerRequest,
    GetPlayerResponse,
    LinkPlayerUserPayload,
    LinkPlayerUserRequest,
    LinkPlayerUserResponse,
    PlayerCustomValuePayload,
    RemovePlayersPayload,
    RemovePlayersRequest,
    RemovePlayersResponse,
    ScanAndUpdatePlayerDbRequest,
    ScanAndUpdatePlayerDbResponse,
    SetPlayerCustomValueRequest,
    SetPlayerCustomValueResponse,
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
    """Scans all server logs to discover and update the central player database."""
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
    """Return the list of all known and pending players from the central database."""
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
    """Manually adds or updates player entries in the central player database."""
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
    """Remove one or more players from the central player database by ID."""
    identity = current_user.username
    logger.info(
        "Player removal requested by user '%s' (%s entries).",
        identity,
        len(payload.player_ids),
    )
    return await player_api.remove_players(
        request=RemovePlayersRequest(player_ids=payload.player_ids),
        app_context=app_context,
    )


@router.get(
    "/api/players/{player_id}",
    operation_id="get_player",
    tags=["Player Management"],
    response_model=GetPlayerResponse,
)
async def get_single_player(
    player_id: int,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPlayerResponse:
    """Return a single player record from the central player database by ID."""
    logger.debug(
        "Player inspect requested by user '%s' for player ID %s.",
        current_user.username,
        player_id,
    )
    return await player_api.get_player(
        request=GetPlayerRequest(player_id=player_id), app_context=app_context
    )


@router.get(
    "/api/players/{player_id}/history",
    operation_id="get_player_history",
    tags=["Player Management"],
    response_model=GetPlayerHistoryResponse,
)
async def get_single_player_history(
    player_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPlayerHistoryResponse:
    """Return session history and per-server playtime totals for a player."""
    logger.debug(
        "Player history requested by user '%s' for player ID %s (limit=%s).",
        current_user.username,
        player_id,
        limit,
    )
    return await player_api.get_player_history(
        request=GetPlayerHistoryRequest(player_id=player_id, limit=limit),
        app_context=app_context,
    )


@router.put(
    "/api/players/{player_id}",
    operation_id="update_player",
    tags=["Player Management"],
    response_model=UpdatePlayerResponse,
)
async def put_update_player(
    player_id: int,
    payload: UpdatePlayerPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> UpdatePlayerResponse:
    """Update an existing player's gamertag, XUID, alias, and/or notes by ID."""
    identity = current_user.username
    logger.info(
        "Player update requested by user '%s' for player ID %s.",
        identity,
        player_id,
    )
    request_data = payload.model_dump(exclude_unset=True)
    request_data["player_id"] = player_id
    return await player_api.update_player(
        request=UpdatePlayerRequest.model_validate(request_data),
        app_context=app_context,
    )


@router.put(
    "/api/players/{player_id}/user",
    operation_id="link_player_user",
    tags=["Player Management"],
    response_model=LinkPlayerUserResponse,
)
async def put_link_player_user(
    player_id: int,
    payload: LinkPlayerUserPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.USERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> LinkPlayerUserResponse:
    """Link or unlink a BSM user account on an existing player (admin only)."""
    logger.info(
        "Player user link update requested by '%s' for player ID %s -> user ID %s.",
        current_user.username,
        player_id,
        payload.user_id,
    )
    return await player_api.link_player_user(
        request=LinkPlayerUserRequest(player_id=player_id, user_id=payload.user_id),
        app_context=app_context,
    )


@router.get(
    "/api/players/{player_id}/custom/{key:path}",
    operation_id="get_player_custom_value",
    tags=["Player Management"],
    response_model=GetPlayerCustomValueResponse,
)
async def get_player_custom(
    player_id: int,
    key: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPlayerCustomValueResponse:
    """Read a dot-path key from a player's custom plugin metadata."""
    return await player_api.get_player_custom_value(
        request=GetPlayerCustomValueRequest(player_id=player_id, key=key),
        app_context=app_context,
    )


@router.put(
    "/api/players/{player_id}/custom",
    operation_id="set_player_custom_value",
    tags=["Player Management"],
    response_model=SetPlayerCustomValueResponse,
)
async def put_player_custom(
    player_id: int,
    payload: PlayerCustomValuePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> SetPlayerCustomValueResponse:
    """Write a dot-path key in a player's custom plugin metadata."""
    return await player_api.set_player_custom_value(
        request=SetPlayerCustomValueRequest(
            player_id=player_id, key=payload.key, value=payload.value
        ),
        app_context=app_context,
    )


@router.delete(
    "/api/players/{player_id}/custom/{key:path}",
    operation_id="delete_player_custom_value",
    tags=["Player Management"],
    response_model=DeletePlayerCustomValueResponse,
)
async def delete_player_custom(
    player_id: int,
    key: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> DeletePlayerCustomValueResponse:
    """Delete a dot-path key from a player's custom plugin metadata."""
    return await player_api.delete_player_custom_value(
        request=DeletePlayerCustomValueRequest(player_id=player_id, key=key),
        app_context=app_context,
    )
