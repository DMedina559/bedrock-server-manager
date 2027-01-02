"""FastAPI router for central player database management."""

import logging

from fastapi import APIRouter, Depends, Query, Security

from ...api import player as player_api
from ...context import AppContext
from ...models import (
    AddPlayersManuallyRequest,
    AddPlayersManuallyResponse,
    AddPlayersPayload,
    AddPlayerWarningPayload,
    AddPlayerWarningRequest,
    AddPlayerWarningResponse,
    ApplyPlayerGroupPayload,
    ApplyPlayerGroupRequest,
    ApplyPlayerGroupResponse,
    CreatePlayerGroupPayload,
    CreatePlayerGroupRequest,
    CreatePlayerGroupResponse,
    DeletePlayerCustomValueRequest,
    DeletePlayerCustomValueResponse,
    DeletePlayerGroupRequest,
    DeletePlayerGroupResponse,
    GetAllKnownPlayersRequest,
    GetAllKnownPlayersResponse,
    GetMyPlayerProfileRequest,
    GetMyPlayerProfileResponse,
    GetPlayerAccessRequest,
    GetPlayerAccessResponse,
    GetPlayerActivityRequest,
    GetPlayerActivityResponse,
    GetPlayerCustomValueRequest,
    GetPlayerCustomValueResponse,
    GetPlayerHistoryRequest,
    GetPlayerHistoryResponse,
    GetPlayerLeaderboardRequest,
    GetPlayerLeaderboardResponse,
    GetPlayerModerationRequest,
    GetPlayerModerationResponse,
    GetPlayerRequest,
    GetPlayerResponse,
    KickPlayersPayload,
    KickPlayersRequest,
    KickPlayersResponse,
    LeaderboardMetric,
    LinkPlayerUserPayload,
    LinkPlayerUserRequest,
    LinkPlayerUserResponse,
    ListPlayerGroupsRequest,
    ListPlayerGroupsResponse,
    MergePlayerPayload,
    MergePlayerRequest,
    MergePlayerResponse,
    MessagePlayersPayload,
    MessagePlayersRequest,
    MessagePlayersResponse,
    ModerationAction,
    PlayerCustomValuePayload,
    PlayerSortField,
    PlayerStatusFilter,
    PrunePlayerModerationPayload,
    PrunePlayerModerationRequest,
    PrunePlayerModerationResponse,
    RemovePlayersPayload,
    RemovePlayersRequest,
    RemovePlayersResponse,
    ScanAndUpdatePlayerDbRequest,
    ScanAndUpdatePlayerDbResponse,
    SetPlayerCustomValueRequest,
    SetPlayerCustomValueResponse,
    SetPlayerGroupMembersPayload,
    SetPlayerGroupMembersRequest,
    SetPlayerGroupMembersResponse,
    TransferPlayersPayload,
    TransferPlayersRequest,
    TransferPlayersResponse,
    UpdatePlayerAccessPayload,
    UpdatePlayerAccessRequest,
    UpdatePlayerAccessResponse,
    UpdatePlayerGroupPayload,
    UpdatePlayerGroupRequest,
    UpdatePlayerGroupResponse,
    UpdatePlayerModerationPayload,
    UpdatePlayerModerationRequest,
    UpdatePlayerModerationResponse,
    UpdatePlayerPayload,
    UpdatePlayerRequest,
    UpdatePlayerResponse,
)
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions
from ..schemas import UserResponse
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)

router = APIRouter()


@router.put(
    "/players/scan",
    operation_id="scan_players",
    tags=["Player Management"],
    response_model=ScanAndUpdatePlayerDbResponse,
)
async def put_scan_players(
    include_allowlist: bool = Query(default=True),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ScanAndUpdatePlayerDbResponse:
    """Scans all server logs (and optionally allowlists) to discover and update the central player database."""
    identity = current_user.username
    logger.info("Request to scan logs for players by user '%s'.", identity)
    return await player_api.scan_and_update_player_db(
        request=ScanAndUpdatePlayerDbRequest(include_allowlist=include_allowlist),
        app_context=app_context,
    )


@router.get(
    "/players/me",
    operation_id="get_my_player_profile",
    tags=["Player Management"],
    response_model=GetMyPlayerProfileResponse,
)
async def get_my_player_profile_endpoint(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.ACCOUNT_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetMyPlayerProfileResponse:
    """Return the authenticated user's linked player profile(s), stats, server access, and moderation log."""
    return await player_api.get_my_player_profile(
        request=GetMyPlayerProfileRequest(user_id=current_user.id),
        app_context=app_context,
    )


@router.post(
    "/players/moderation/prune",
    operation_id="prune_player_moderation_events",
    tags=["Player Management"],
    response_model=PrunePlayerModerationResponse,
)
async def post_prune_player_moderation_events(
    payload: PrunePlayerModerationPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BANS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> PrunePlayerModerationResponse:
    """Preview or prune old/voided player moderation log entries."""
    return await player_api.prune_player_moderation_events(
        request=PrunePlayerModerationRequest(
            older_than_days=payload.older_than_days,
            voided_only=payload.voided_only,
            dry_run=payload.dry_run,
        ),
        app_context=app_context,
    )


@router.get(
    "/players/get",
    operation_id="list_players",
    tags=["Player Management"],
    response_model=GetAllKnownPlayersResponse,
)
async def get_all_players(
    q: str | None = Query(default=None),
    status: PlayerStatusFilter | None = Query(default=None),
    group_id: int | None = Query(default=None, ge=1),
    server_name: str | None = Query(default=None),
    linked_only: bool = Query(default=False),
    sort: PlayerSortField | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetAllKnownPlayersResponse:
    """Return known and pending players with optional search, filtering, sorting, and pagination."""
    return await player_api.get_all_known_players(
        request=GetAllKnownPlayersRequest(
            q=q,
            status=status,
            group_id=group_id,
            server_name=server_name,
            linked_only=linked_only,
            sort=sort,
            limit=limit,
            offset=offset,
        ),
        app_context=app_context,
    )


@router.post(
    "/players/{player_id}/merge",
    operation_id="merge_players",
    tags=["Player Management"],
    response_model=MergePlayerResponse,
)
async def post_merge_players(
    player_id: int,
    payload: MergePlayerPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MergePlayerResponse:
    """Atomically merge a duplicate source player into a target player record."""
    return await player_api.merge_players(
        request=MergePlayerRequest(
            source_player_id=player_id,
            target_player_id=payload.target_player_id,
        ),
        app_context=app_context,
    )


@router.post(
    "/players/add",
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
    "/players/remove",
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
    "/players/{player_id}",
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
    "/players/analytics/leaderboard",
    operation_id="get_player_leaderboard",
    tags=["Player Management"],
    response_model=GetPlayerLeaderboardResponse,
)
async def get_players_leaderboard(
    metric: LeaderboardMetric = Query(default="playtime"),
    server_name: str | None = Query(default=None),
    window_days: int | None = Query(default=None, ge=1, le=3650),
    limit: int = Query(default=25, ge=1, le=100),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPlayerLeaderboardResponse:
    """Return top players ranked by playtime or session count."""
    return await player_api.get_player_leaderboard(
        request=GetPlayerLeaderboardRequest(
            metric=metric,
            server_name=server_name,
            window_days=window_days,
            limit=limit,
        ),
        app_context=app_context,
    )


@router.get(
    "/players/analytics/activity",
    operation_id="get_player_activity",
    tags=["Player Management"],
    response_model=GetPlayerActivityResponse,
)
async def get_players_activity(
    server_name: str | None = Query(default=None),
    inactive_days: int = Query(default=30, ge=1, le=3650),
    inactive_limit: int = Query(default=50, ge=1, le=200),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPlayerActivityResponse:
    """Return active unique player counts, peak concurrency, and inactive player candidates."""
    return await player_api.get_player_activity(
        request=GetPlayerActivityRequest(
            server_name=server_name,
            inactive_days=inactive_days,
            inactive_limit=inactive_limit,
        ),
        app_context=app_context,
    )


@router.get(
    "/players/{player_id}/history",
    operation_id="get_player_history",
    tags=["Player Management"],
    response_model=GetPlayerHistoryResponse,
)
async def get_single_player_history(
    player_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    server_name: str | None = Query(default=None),
    since: str | None = Query(default=None),
    until: str | None = Query(default=None),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPlayerHistoryResponse:
    """Return lifetime playtime totals and paginated/filtered session history for a player."""
    logger.debug(
        "Player history requested by user '%s' for player ID %s (limit=%s, offset=%s).",
        current_user.username,
        player_id,
        limit,
        offset,
    )
    return await player_api.get_player_history(
        request=GetPlayerHistoryRequest(
            player_id=player_id,
            limit=limit,
            offset=offset,
            server_name=server_name,
            since=since,
            until=until,
        ),
        app_context=app_context,
    )


@router.put(
    "/players/{player_id}",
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
    "/players/{player_id}/user",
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
    "/players/{player_id}/custom/{key:path}",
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
    "/players/{player_id}/custom",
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
    "/players/{player_id}/custom/{key:path}",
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


@router.get(
    "/players/{player_id}/moderation",
    operation_id="get_player_moderation",
    tags=["Player Management"],
    response_model=GetPlayerModerationResponse,
)
async def get_single_player_moderation(
    player_id: int,
    action: ModerationAction | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BANS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPlayerModerationResponse:
    """Return moderation history (bans, unbans, kicks, warnings) for a player."""
    return await player_api.get_player_moderation(
        request=GetPlayerModerationRequest(
            player_id=player_id, action=action, limit=limit, offset=offset
        ),
        app_context=app_context,
    )


@router.post(
    "/players/{player_id}/warnings",
    operation_id="add_player_warning",
    tags=["Player Management"],
    response_model=AddPlayerWarningResponse,
)
async def post_add_player_warning(
    player_id: int,
    payload: AddPlayerWarningPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BANS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> AddPlayerWarningResponse:
    """Issue an administrative warning/strike to a known player."""
    return await player_api.add_player_warning(
        request=AddPlayerWarningRequest(
            player_id=player_id,
            reason=payload.reason,
            server_name=payload.server_name,
            actor_user_id=current_user.id,
            actor_username=current_user.username,
        ),
        app_context=app_context,
    )


@router.patch(
    "/players/{player_id}/moderation/{event_id}",
    operation_id="update_player_moderation_event",
    tags=["Player Management"],
    response_model=UpdatePlayerModerationResponse,
)
async def patch_update_player_moderation_event(
    player_id: int,
    event_id: int,
    payload: UpdatePlayerModerationPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BANS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> UpdatePlayerModerationResponse:
    """Update the status (active, disputed, voided) of a player moderation event."""
    return await player_api.update_player_moderation_event(
        request=UpdatePlayerModerationRequest(
            player_id=player_id,
            event_id=event_id,
            status=payload.status,
            resolution_note=payload.resolution_note,
            actor_user_id=current_user.id,
            actor_username=current_user.username,
        ),
        app_context=app_context,
    )


@router.post(
    "/server/{server_name}/players/kick",
    operation_id="kick_server_players",
    tags=["Server Access"],
    response_model=KickPlayersResponse,
)
async def post_kick_server_players(
    payload: KickPlayersPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BANS_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> KickPlayersResponse:
    """Kick one or more online players from a running server."""
    return await player_api.kick_players(
        request=KickPlayersRequest(
            server_name=server_name,
            players=payload.players,
            reason=payload.reason,
            actor_user_id=current_user.id,
            actor_username=current_user.username,
        ),
        app_context=app_context,
    )


@router.post(
    "/server/{server_name}/players/message",
    operation_id="message_server_players",
    tags=["Server Access"],
    response_model=MessagePlayersResponse,
)
async def post_message_server_players(
    payload: MessagePlayersPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SERVERS_COMMAND]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> MessagePlayersResponse:
    """Send a whisper, title, or actionbar message to online players."""
    return await player_api.message_players(
        request=MessagePlayersRequest(
            server_name=server_name,
            players=payload.players,
            message=payload.message,
            mode=payload.mode,
        ),
        app_context=app_context,
    )


@router.post(
    "/server/{server_name}/players/transfer",
    operation_id="transfer_server_players",
    tags=["Server Access"],
    response_model=TransferPlayersResponse,
)
async def post_transfer_server_players(
    payload: TransferPlayersPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SERVERS_COMMAND]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> TransferPlayersResponse:
    """Transfer one or more online players to another server or host:port."""
    return await player_api.transfer_players(
        request=TransferPlayersRequest(
            server_name=server_name,
            players=payload.players,
            host=payload.host,
            port=payload.port,
            target_server=payload.target_server,
        ),
        app_context=app_context,
    )


@router.get(
    "/player-groups",
    operation_id="list_player_groups",
    tags=["Player Management"],
    response_model=ListPlayerGroupsResponse,
)
async def get_player_groups(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ListPlayerGroupsResponse:
    """List all managed player groups with their member IDs."""
    del current_user
    return await player_api.list_player_groups(
        request=ListPlayerGroupsRequest(), app_context=app_context
    )


@router.post(
    "/player-groups",
    operation_id="create_player_group",
    tags=["Player Management"],
    response_model=CreatePlayerGroupResponse,
)
async def post_create_player_group(
    payload: CreatePlayerGroupPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> CreatePlayerGroupResponse:
    """Create a managed player group."""
    del current_user
    return await player_api.create_player_group(
        request=CreatePlayerGroupRequest(
            name=payload.name,
            color=payload.color,
            description=payload.description,
            is_public=payload.is_public,
            player_ids=payload.player_ids,
        ),
        app_context=app_context,
    )


@router.put(
    "/player-groups/{group_id}",
    operation_id="update_player_group",
    tags=["Player Management"],
    response_model=UpdatePlayerGroupResponse,
)
async def put_update_player_group(
    group_id: int,
    payload: UpdatePlayerGroupPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> UpdatePlayerGroupResponse:
    """Update a managed player group's metadata."""
    del current_user
    req_data = payload.model_dump(exclude_unset=True)
    req_data["group_id"] = group_id
    return await player_api.update_player_group(
        request=UpdatePlayerGroupRequest.model_validate(req_data),
        app_context=app_context,
    )


@router.delete(
    "/player-groups/{group_id}",
    operation_id="delete_player_group",
    tags=["Player Management"],
    response_model=DeletePlayerGroupResponse,
)
async def delete_single_player_group(
    group_id: int,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> DeletePlayerGroupResponse:
    """Delete a managed player group by ID."""
    del current_user
    return await player_api.delete_player_group(
        request=DeletePlayerGroupRequest(group_id=group_id),
        app_context=app_context,
    )


@router.put(
    "/player-groups/{group_id}/members",
    operation_id="set_player_group_members",
    tags=["Player Management"],
    response_model=SetPlayerGroupMembersResponse,
)
async def put_player_group_members(
    group_id: int,
    payload: SetPlayerGroupMembersPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> SetPlayerGroupMembersResponse:
    """Replace, add, or remove members on a managed player group."""
    del current_user
    return await player_api.set_player_group_members(
        request=SetPlayerGroupMembersRequest(
            group_id=group_id,
            player_ids=payload.player_ids,
            add_player_ids=payload.add_player_ids,
            remove_player_ids=payload.remove_player_ids,
        ),
        app_context=app_context,
    )


@router.post(
    "/player-groups/{group_id}/apply",
    operation_id="apply_player_group",
    tags=["Player Management"],
    response_model=ApplyPlayerGroupResponse,
)
async def post_apply_player_group(
    group_id: int,
    payload: ApplyPlayerGroupPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ApplyPlayerGroupResponse:
    """Bulk-apply a player group to selected servers (allowlist, permissions, or bans)."""
    return await player_api.apply_player_group(
        request=ApplyPlayerGroupRequest(
            group_id=group_id,
            servers=payload.servers,
            action=payload.action,
            ignores_player_limit=payload.ignores_player_limit,
            permission=payload.permission,
            reason=payload.reason,
            duration_seconds=payload.duration_seconds,
            expires_at=payload.expires_at,
            actor_user_id=current_user.id,
            actor_username=current_user.username,
        ),
        app_context=app_context,
    )


@router.get(
    "/players/{player_id}/access",
    operation_id="get_player_access",
    tags=["Player Management"],
    response_model=GetPlayerAccessResponse,
)
async def get_single_player_access(
    player_id: int,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetPlayerAccessResponse:
    """Return a player's allowlist, permission, and ban matrix across all servers."""
    del current_user
    return await player_api.get_player_access(
        request=GetPlayerAccessRequest(player_id=player_id),
        app_context=app_context,
    )


@router.put(
    "/players/{player_id}/access",
    operation_id="update_player_access",
    tags=["Player Management"],
    response_model=UpdatePlayerAccessResponse,
)
async def put_single_player_access(
    player_id: int,
    payload: UpdatePlayerAccessPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLAYERS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> UpdatePlayerAccessResponse:
    """Update a player's allowlist, permission level, or ban status across multiple servers."""
    return await player_api.update_player_access(
        request=UpdatePlayerAccessRequest(
            player_id=player_id,
            servers=payload.servers,
            actor_user_id=current_user.id,
            actor_username=current_user.username,
        ),
        app_context=app_context,
    )
