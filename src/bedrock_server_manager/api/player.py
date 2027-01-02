# bedrock_server_manager/api/player.py
"""Provide API functions for managing the central player database."""

import logging
from datetime import datetime, timezone
from typing import Any

from ..bedrock.player import discover_and_store_players
from ..bedrock.server.runtime.commands import (
    kick_command,
    tell_command,
    title_command,
    transfer_command,
)
from ..context import AppContext
from ..error import BSMError, ServerNotRunningError, UserInputError
from ..events import trigger_event
from ..models.common import FailureInfo
from ..models.player import (
    AddPlayersManuallyRequest,
    AddPlayersManuallyResponse,
    AddPlayerWarningRequest,
    AddPlayerWarningResponse,
    ApplyPlayerGroupRequest,
    ApplyPlayerGroupResponse,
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
    KickPlayersRequest,
    KickPlayersResponse,
    KnownPlayerInfo,
    LinkPlayerUserRequest,
    LinkPlayerUserResponse,
    ListPlayerGroupsRequest,
    ListPlayerGroupsResponse,
    MergePlayerRequest,
    MergePlayerResponse,
    MessagePlayersRequest,
    MessagePlayersResponse,
    MyPlayerInfo,
    MyPlayerProfile,
    PlayerGroupApplyServerResult,
    PlayerGroupInfo,
    PlayerModerationEventInfo,
    PlayerServerAccessInfo,
    PrunePlayerModerationRequest,
    PrunePlayerModerationResponse,
    RemovePlayersRequest,
    RemovePlayersResponse,
    ScanAndUpdatePlayerDbRequest,
    ScanAndUpdatePlayerDbResponse,
    SetPlayerCustomValueRequest,
    SetPlayerCustomValueResponse,
    SetPlayerGroupMembersRequest,
    SetPlayerGroupMembersResponse,
    TransferPlayersRequest,
    TransferPlayersResponse,
    UpdatePlayerAccessRequest,
    UpdatePlayerAccessResponse,
    UpdatePlayerGroupRequest,
    UpdatePlayerGroupResponse,
    UpdatePlayerModerationRequest,
    UpdatePlayerModerationResponse,
    UpdatePlayerRequest,
    UpdatePlayerResponse,
)
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope
from ..state.updates import UNSET
from .contract import validate_contract

logger = logging.getLogger(__name__)


def _build_online_servers_index(
    app_context: AppContext,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    by_xuid: dict[str, list[str]] = {}
    by_name: dict[str, list[str]] = {}
    state = getattr(app_context, "_state", None)
    if state is None:
        return by_xuid, by_name
    for server_name, runtime in sorted(state.runtime.servers.items()):
        if not runtime.running:
            continue
        for player in runtime.players:
            if player.xuid:
                by_xuid.setdefault(player.xuid, []).append(server_name)
            if player.name:
                by_name.setdefault(player.name.lower(), []).append(server_name)
    return by_xuid, by_name


def _enrich_player(
    record: dict[str, Any],
    by_xuid: dict[str, list[str]],
    by_name: dict[str, list[str]],
    groups_by_player_id: dict[int, list[dict[str, Any]]] | None = None,
    warning_counts_by_player_id: dict[int, int] | None = None,
) -> KnownPlayerInfo:
    xuid = record.get("xuid")
    name = str(record.get("name") or "")
    servers = by_xuid.get(str(xuid), []) if xuid else by_name.get(name.lower(), [])
    unique_servers = sorted(set(servers))
    last_server = record.get("last_server") or (
        unique_servers[0] if unique_servers else None
    )
    pid = record.get("id")
    groups = (
        groups_by_player_id.get(int(pid), [])
        if groups_by_player_id is not None and pid is not None
        else []
    )
    active_warnings = (
        warning_counts_by_player_id.get(int(pid), 0)
        if warning_counts_by_player_id is not None and pid is not None
        else 0
    )
    return KnownPlayerInfo.model_validate(
        {
            **record,
            "is_online": bool(unique_servers),
            "online_servers": unique_servers,
            "last_server": last_server,
            "groups": groups,
            "active_warnings": active_warnings,
        }
    )


def _build_online_xuid_by_name(
    app_context: AppContext,
) -> dict[str, tuple[str, str]]:
    by_name: dict[str, tuple[str, str]] = {}
    state = getattr(app_context, "_state", None)
    if state is None:
        return by_name
    for server_name, runtime in sorted(state.runtime.servers.items()):
        if not runtime.running:
            continue
        for player in runtime.players:
            if player.name and player.xuid:
                by_name.setdefault(player.name.lower(), (player.xuid, server_name))
    return by_name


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
    online_xuid_by_name = _build_online_xuid_by_name(app_context)
    players_data: list[dict[str, Any]] = []
    for player in request.players:
        clean_name = player.name.strip()
        clean_xuid = player.xuid.strip() if player.xuid is not None else None
        inferred_server: str | None = None
        if clean_xuid is None:
            matched_online = online_xuid_by_name.get(clean_name.lower())
            if matched_online is not None:
                clean_xuid, inferred_server = matched_online
        entry: dict[str, Any] = {
            "name": clean_name,
            "xuid": clean_xuid,
        }
        if inferred_server is not None:
            entry["server_name"] = inferred_server
        if "alias" in player.model_fields_set:
            entry["alias"] = player.alias
        if "notes" in player.model_fields_set:
            entry["notes"] = player.notes
        players_data.append(entry)
    applied, skipped, conflicts = await storage.save_players_detailed(players_data)
    failed = {
        key: FailureInfo(code="conflict", message=msg) for key, msg in conflicts.items()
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
    identity_keys=("player_id",),
)
async def update_player(
    request: UpdatePlayerRequest, *, app_context: AppContext
) -> UpdatePlayerResponse:
    """Updates an existing player's gamertag, XUID, alias, and/or notes."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    updated = await storage.update_player(
        request.player_id,
        name=request.name.strip(),
        xuid=request.xuid.strip() if request.xuid is not None else None,
        alias=request.alias if "alias" in request.model_fields_set else UNSET,
        notes=request.notes if "notes" in request.model_fields_set else UNSET,
    )
    by_xuid, by_name = _build_online_servers_index(app_context)
    enriched = _enrich_player(updated, by_xuid, by_name)
    identity_label = (
        f"{enriched.name} ({enriched.xuid})" if enriched.xuid else enriched.name
    )
    return UpdatePlayerResponse(
        status="success",
        message=f"Updated player '{identity_label}'.",
        player=enriched,
    )


@validate_contract
@trigger_event(
    before="before_player_user_link",
    after="after_player_user_link",
    identity_keys=("player_id",),
)
async def link_player_user(
    request: LinkPlayerUserRequest, *, app_context: AppContext
) -> LinkPlayerUserResponse:
    """Link or unlink a BSM user account on an existing player."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    updated = await storage.set_player_user(request.player_id, request.user_id)
    by_xuid, by_name = _build_online_servers_index(app_context)
    enriched = _enrich_player(updated, by_xuid, by_name)
    if enriched.linked_username:
        message = (
            f"Linked player '{enriched.name}' to user '{enriched.linked_username}'."
        )
    else:
        message = f"Unlinked user account from player '{enriched.name}'."
    return LinkPlayerUserResponse(
        status="success",
        message=message,
        player=enriched,
    )


@api_method("remove_players", required_scope=PluginScope.PLAYERS_MANAGE)
@trigger_event(
    before="before_players_remove", after="after_players_remove", identity_keys=()
)
async def remove_players(
    request: RemovePlayersRequest, *, app_context: AppContext
) -> RemovePlayersResponse:
    """Removes one or more players from the central player database by ID."""
    player_ids = list(request.player_ids)
    logger.debug("Removing %s player entries.", len(player_ids))
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    applied, skipped = await storage.remove_players(player_ids)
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


@api_method("get_player", required_scope=PluginScope.PLAYERS_READ)
async def get_player(
    request: GetPlayerRequest, *, app_context: AppContext
) -> GetPlayerResponse:
    """Return a single player record enriched with live online status."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    record = await storage.get_player_by_id(request.player_id)
    by_xuid, by_name = _build_online_servers_index(app_context)
    groups_map = await storage.get_groups_by_player_ids([request.player_id])
    warnings_map = await storage.get_active_warning_counts([request.player_id])
    return GetPlayerResponse(
        status="success",
        player=_enrich_player(record, by_xuid, by_name, groups_map, warnings_map),
    )


def _parse_iso_datetime(value: str | None, field_name: str) -> datetime | None:
    if value is None or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as error:
        raise UserInputError(
            f"Invalid ISO-8601 timestamp for '{field_name}': {value!r}"
        ) from error
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@api_method("get_player_history", required_scope=PluginScope.PLAYERS_READ)
async def get_player_history(
    request: GetPlayerHistoryRequest, *, app_context: AppContext
) -> GetPlayerHistoryResponse:
    """Return lifetime playtime totals and paginated/filtered session history for a player."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    since_dt = _parse_iso_datetime(request.since, "since")
    until_dt = _parse_iso_datetime(request.until, "until")
    history = await storage.get_player_history(
        request.player_id,
        limit=request.limit,
        offset=request.offset,
        server_name=request.server_name,
        since=since_dt,
        until=until_dt,
    )
    return GetPlayerHistoryResponse.model_validate({"status": "success", **history})


@api_method("get_player_leaderboard", required_scope=PluginScope.PLAYERS_READ)
async def get_player_leaderboard(
    request: GetPlayerLeaderboardRequest, *, app_context: AppContext
) -> GetPlayerLeaderboardResponse:
    """Return top players ranked by playtime or session count."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    entries = await storage.get_player_leaderboard(
        metric=request.metric,
        server_name=request.server_name,
        window_days=request.window_days,
        limit=request.limit,
    )
    return GetPlayerLeaderboardResponse.model_validate(
        {
            "status": "success",
            "metric": request.metric,
            "server_name": request.server_name,
            "window_days": request.window_days,
            "entries": entries,
        }
    )


@api_method("get_player_activity", required_scope=PluginScope.PLAYERS_READ)
async def get_player_activity(
    request: GetPlayerActivityRequest, *, app_context: AppContext
) -> GetPlayerActivityResponse:
    """Return active player counts, peak concurrency, and inactive player candidates."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    summary = await storage.get_player_activity_summary(
        server_name=request.server_name,
        inactive_days=request.inactive_days,
        inactive_limit=request.inactive_limit,
    )
    return GetPlayerActivityResponse.model_validate({"status": "success", **summary})


@api_method("get_all_known_players", required_scope=PluginScope.PLAYERS_READ)
async def get_all_known_players(
    request: GetAllKnownPlayersRequest, *, app_context: AppContext
) -> GetAllKnownPlayersResponse:
    """Return player data enriched with live online status, supporting search, filtering, and pagination."""
    logger.debug("Request to get all known players.")
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    raw_players = list(await storage.get_all_players())
    by_xuid, by_name = _build_online_servers_index(app_context)
    groups_map = await storage.get_groups_by_player_ids()
    warnings_map = await storage.get_active_warning_counts()
    players = [
        _enrich_player(record, by_xuid, by_name, groups_map, warnings_map)
        for record in raw_players
    ]

    if request.q and request.q.strip():
        needle = request.q.strip().lower()
        past_match_ids = (
            await storage.player_name_history.find_player_ids_matching_past_name(needle)
        )
        players = [
            p
            for p in players
            if needle in (p.name or "").lower()
            or needle in (p.alias or "").lower()
            or needle in (p.xuid or "").lower()
            or needle in (p.linked_username or "").lower()
            or needle in (p.notes or "").lower()
            or p.id in past_match_ids
        ]

    if request.status == "online":
        players = [p for p in players if p.is_online]
    elif request.status == "offline":
        players = [p for p in players if not p.is_online and p.xuid]
    elif request.status == "pending":
        players = [p for p in players if not p.xuid]

    if request.group_id is not None:
        gid = int(request.group_id)
        players = [p for p in players if any(g.id == gid for g in p.groups)]

    if request.server_name:
        srv = request.server_name
        players = [
            p for p in players if srv in p.online_servers or p.last_server == srv
        ]

    if request.linked_only:
        players = [p for p in players if p.user_id is not None]

    if request.sort == "name":
        players.sort(key=lambda p: (p.name or "").lower())
    elif request.sort == "last_seen":
        players.sort(key=lambda p: p.last_seen_at or "", reverse=True)
    elif request.sort == "first_seen":
        players.sort(key=lambda p: p.first_seen_at or "", reverse=True)
    elif request.sort == "warnings":
        players.sort(key=lambda p: (-p.active_warnings, (p.name or "").lower()))

    total = len(players)
    if request.offset > 0 or request.limit is not None:
        start = max(0, int(request.offset))
        end = start + int(request.limit) if request.limit is not None else None
        players = players[start:end]

    return GetAllKnownPlayersResponse(status="success", players=players, total=total)


@api_method("merge_players", required_scope=PluginScope.PLAYERS_MANAGE)
@trigger_event(
    before="before_players_merge",
    after="after_players_merge",
    identity_keys=("source_player_id", "target_player_id"),
)
async def merge_players(
    request: MergePlayerRequest, *, app_context: AppContext
) -> MergePlayerResponse:
    """Atomically merge a duplicate source player record into a target player record."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    merged_record = await storage.merge_players(
        request.source_player_id, request.target_player_id
    )
    by_xuid, by_name = _build_online_servers_index(app_context)
    groups_map = await storage.get_groups_by_player_ids([request.target_player_id])
    warnings_map = await storage.get_active_warning_counts([request.target_player_id])
    return MergePlayerResponse(
        status="success",
        message=(
            f"Merged player #{request.source_player_id} into "
            f"'{merged_record['name']}' (#{request.target_player_id})."
        ),
        merged_from_id=request.source_player_id,
        player=_enrich_player(
            merged_record, by_xuid, by_name, groups_map, warnings_map
        ),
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
        include_allowlist=request.include_allowlist,
    )
    return ScanAndUpdatePlayerDbResponse(
        status="partial" if scan_result.scan_errors else "success",
        message=f"Player discovery found {scan_result.unique_players_submitted_for_saving} unique players; {scan_result.actually_saved_or_updated_in_db} saved/updated.",
        details=scan_result,
    )


@api_method("get_player_custom_value", required_scope=PluginScope.PLAYERS_READ)
async def get_player_custom_value(
    request: GetPlayerCustomValueRequest, *, app_context: AppContext
) -> GetPlayerCustomValueResponse:
    """Read a dot-path key from a player's plugin custom JSON metadata."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    found, value = await storage.get_player_custom_value(
        request.player_id, request.key.strip()
    )
    return GetPlayerCustomValueResponse(
        status="success",
        player_id=request.player_id,
        key=request.key.strip(),
        found=found,
        value=value,
    )


@api_method("set_player_custom_value", required_scope=PluginScope.PLAYERS_MANAGE)
async def set_player_custom_value(
    request: SetPlayerCustomValueRequest, *, app_context: AppContext
) -> SetPlayerCustomValueResponse:
    """Write a dot-path key in a player's plugin custom JSON metadata."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    key = request.key.strip()
    custom = await storage.set_player_custom_value(
        request.player_id, key, request.value
    )
    return SetPlayerCustomValueResponse(
        status="success",
        message=f"Updated custom key '{key}' for player {request.player_id}.",
        player_id=request.player_id,
        key=key,
        custom=custom,
    )


@api_method("delete_player_custom_value", required_scope=PluginScope.PLAYERS_MANAGE)
async def delete_player_custom_value(
    request: DeletePlayerCustomValueRequest, *, app_context: AppContext
) -> DeletePlayerCustomValueResponse:
    """Delete a dot-path key from a player's plugin custom JSON metadata."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    key = request.key.strip()
    deleted, custom = await storage.delete_player_custom_value(request.player_id, key)
    return DeletePlayerCustomValueResponse(
        status="success",
        message=(
            f"Deleted custom key '{key}' for player {request.player_id}."
            if deleted
            else f"Custom key '{key}' was not present on player {request.player_id}."
        ),
        player_id=request.player_id,
        key=key,
        deleted=deleted,
        custom=custom,
    )


@api_method("add_player_warning", required_scope=PluginScope.BANS_MANAGE)
@trigger_event(
    before="before_player_warning_add",
    after="after_player_warning_add",
    identity_keys=("player_id",),
)
async def add_player_warning(
    request: AddPlayerWarningRequest, *, app_context: AppContext
) -> AddPlayerWarningResponse:
    """Record an administrative warning/strike against a known player."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    player = await storage.get_player_by_id(request.player_id)
    recorded = await storage.record_moderation_event(
        action="warn",
        player_name=str(player["name"]),
        xuid=player.get("xuid"),
        player_id=int(player["id"]),
        server_name=request.server_name,
        reason=request.reason.strip(),
        actor_user_id=request.actor_user_id,
        actor_username=request.actor_username,
    )
    events = getattr(app_context, "_events", None)
    if events is not None and events.accepting:
        try:
            await events.emit(
                "after_player_warned",
                {
                    "action": "warn",
                    "player_name": str(player["name"]),
                    "xuid": player.get("xuid"),
                    "player_id": int(player["id"]),
                    "server_name": request.server_name,
                    "is_global": request.server_name is None,
                    "reason": request.reason.strip(),
                    "expires_at": None,
                    "actor_username": recorded.get("actor_username"),
                },
            )
        except Exception as error:
            logger.warning("Failed to emit 'after_player_warned' event: %s", error)
    return AddPlayerWarningResponse(
        status="success",
        message=f"Recorded warning for player '{player['name']}'.",
        event=PlayerModerationEventInfo.model_validate(recorded),
    )


@api_method("update_player_moderation_event", required_scope=PluginScope.BANS_MANAGE)
@trigger_event(
    before="before_player_moderation_update",
    after="after_player_moderation_update",
    identity_keys=("player_id", "event_id"),
)
async def update_player_moderation_event(
    request: UpdatePlayerModerationRequest, *, app_context: AppContext
) -> UpdatePlayerModerationResponse:
    """Update the resolution status (``active``, ``disputed``, ``voided``) of a player moderation event."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    updated = await storage.update_player_moderation_status(
        request.player_id,
        request.event_id,
        status=request.status,
        resolution_note=request.resolution_note,
        resolved_by=request.actor_username,
        resolved_by_user_id=request.actor_user_id,
    )
    events = getattr(app_context, "_events", None)

    # Voiding a ban event also lifts the active global or per-server ban so the
    # player is no longer banned while preserving the voided event & timeline.
    if (
        str(updated.get("action") or "") == "ban"
        and str(updated.get("status") or "") == "voided"
        and updated.get("xuid")
    ):
        ban_xuid = str(updated["xuid"])
        ban_server = updated.get("server_name")
        removed_details: list[dict[str, str | None]] = []
        try:
            if ban_server is None:
                await app_context.server_service.remove_global_bans(
                    xuids=[ban_xuid],
                    removed_details_out=removed_details,
                )
            else:
                await app_context.server_service.remove_server_bans(
                    server_name=str(ban_server),
                    xuids=[ban_xuid],
                    removed_details_out=removed_details,
                )
            scheduler = getattr(app_context, "_scheduler", None)
            if scheduler is not None:
                for item in removed_details:
                    sid = item.get("unban_schedule_id")
                    if sid:
                        try:
                            await scheduler.delete(str(sid))
                        except Exception as sched_err:
                            logger.debug(
                                "Ignoring schedule cleanup error for '%s': %s",
                                sid,
                                sched_err,
                            )
            if removed_details and events is not None and events.accepting:
                for item in removed_details:
                    try:
                        await events.emit(
                            "after_player_unbanned",
                            {
                                "action": "unban",
                                "player_name": str(
                                    item.get("player_name")
                                    or updated.get("player_name")
                                    or ban_xuid
                                ),
                                "xuid": ban_xuid,
                                "player_id": updated.get("player_id"),
                                "server_name": ban_server,
                                "is_global": ban_server is None,
                                "reason": updated.get("resolution_note")
                                or f"Ban event #{updated['id']} voided",
                                "expires_at": None,
                                "actor_username": updated.get("resolved_by"),
                            },
                        )
                    except Exception as emit_err:
                        logger.warning(
                            "Failed to emit 'after_player_unbanned' on ban void: %s",
                            emit_err,
                        )
        except Exception as lift_err:
            logger.warning(
                "Failed to lift active ban while voiding moderation event #%s: %s",
                updated["id"],
                lift_err,
            )

    if events is not None and events.accepting:
        try:
            await events.emit(
                "after_player_moderation_updated",
                {
                    "event_id": int(updated["id"]),
                    "player_id": updated.get("player_id"),
                    "player_name": str(updated.get("player_name") or ""),
                    "xuid": updated.get("xuid"),
                    "action": str(updated.get("action") or "warn"),
                    "status": str(updated.get("status") or request.status),
                    "resolution_note": updated.get("resolution_note"),
                    "resolved_by": updated.get("resolved_by"),
                },
            )
        except Exception as error:
            logger.warning(
                "Failed to emit 'after_player_moderation_updated' event: %s", error
            )
    return UpdatePlayerModerationResponse(
        status="success",
        message=f"Updated moderation event #{updated['id']} status to '{updated['status']}'.",
        event=PlayerModerationEventInfo.model_validate(updated),
    )


@api_method("get_player_moderation", required_scope=PluginScope.BANS_READ)
async def get_player_moderation(
    request: GetPlayerModerationRequest, *, app_context: AppContext
) -> GetPlayerModerationResponse:
    """Return recorded moderation events (bans, unbans, kicks, warnings) for a player."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    total, raw_events = await storage.get_player_moderation_events(
        request.player_id,
        action=request.action,
        limit=request.limit,
        offset=request.offset,
    )
    return GetPlayerModerationResponse(
        status="success",
        player_id=request.player_id,
        total=total,
        events=[PlayerModerationEventInfo.model_validate(item) for item in raw_events],
    )


def _online_xuid_for_server(
    app_context: AppContext, server_name: str, player_name: str
) -> str | None:
    state = getattr(app_context, "_state", None)
    if state is None:
        return None
    runtime = state.runtime.servers.get(server_name)
    if runtime is None or not runtime.running:
        return None
    needle = player_name.strip().lower()
    for p in runtime.players:
        if p.name and p.name.strip().lower() == needle:
            return p.xuid or None
    return None


@api_method("kick_players", required_scope=PluginScope.BANS_MANAGE)
@trigger_event(
    before="before_players_kick",
    after="after_players_kick",
    identity_keys=("server_name",),
)
async def kick_players(
    request: KickPlayersRequest, *, app_context: AppContext
) -> KickPlayersResponse:
    """Kick one or more online players from a running server and log moderation events."""
    server_name = request.server_name
    server = app_context.get_server(server_name)
    if not await server.is_running():
        raise ServerNotRunningError(f"Server '{server_name}' is not running.")
    reason = (
        request.reason.strip()
        if isinstance(request.reason, str) and request.reason.strip()
        else None
    )
    applied: list[str] = []
    skipped: list[str] = []
    failed: dict[str, FailureInfo] = {}
    storage = getattr(app_context, "_storage", None)
    events = getattr(app_context, "_events", None)

    for raw_name in request.players:
        name = raw_name.strip()
        cmd = kick_command(name, reason or "")
        try:
            await server.send_command(cmd)
        except Exception as error:
            failed[name] = FailureInfo(code="server_error", message=str(error))
            continue
        applied.append(name)
        xuid = _online_xuid_for_server(app_context, server_name, name)
        recorded: dict[str, Any] | None = None
        if storage is not None:
            try:
                recorded = await storage.record_moderation_event(
                    action="kick",
                    player_name=name,
                    xuid=xuid,
                    server_name=server_name,
                    reason=reason,
                    actor_user_id=request.actor_user_id,
                    actor_username=request.actor_username,
                )
            except Exception as error:
                logger.warning("Failed to record kick moderation event: %s", error)
        if events is not None and events.accepting:
            try:
                await events.emit(
                    "after_player_kicked",
                    {
                        "action": "kick",
                        "player_name": name,
                        "xuid": xuid,
                        "player_id": recorded.get("player_id") if recorded else None,
                        "server_name": server_name,
                        "is_global": False,
                        "reason": reason,
                        "expires_at": None,
                        "actor_username": (
                            recorded.get("actor_username")
                            if recorded
                            else request.actor_username
                        ),
                    },
                )
            except Exception as error:
                logger.warning("Failed to emit 'after_player_kicked' event: %s", error)

    return KickPlayersResponse.model_validate(
        {
            "server_name": server_name,
            "message": f"Kicked {len(applied)} player(s)"
            + (f" ({len(failed)} failed)." if failed else "."),
            "applied": applied,
            "skipped": skipped,
            "failed": failed,
        }
    )


@api_method("message_players", required_scope=PluginScope.SERVERS_COMMAND)
@trigger_event(
    before="before_players_message",
    after="after_players_message",
    identity_keys=("server_name",),
)
async def message_players(
    request: MessagePlayersRequest, *, app_context: AppContext
) -> MessagePlayersResponse:
    """Send a private whisper, title, or actionbar message to online players."""
    server_name = request.server_name
    server = app_context.get_server(server_name)
    if not await server.is_running():
        raise ServerNotRunningError(f"Server '{server_name}' is not running.")
    text = request.message.strip()
    applied: list[str] = []
    failed: dict[str, FailureInfo] = {}
    for raw_name in request.players:
        name = raw_name.strip()
        if request.mode == "tell":
            cmd = tell_command(name, text)
        else:
            cmd = title_command(name, text, mode=request.mode)
        try:
            await server.send_command(cmd)
        except Exception as error:
            failed[name] = FailureInfo(code="server_error", message=str(error))
            continue
        applied.append(name)
    return MessagePlayersResponse.model_validate(
        {
            "server_name": server_name,
            "message": f"Messaged {len(applied)} player(s)"
            + (f" ({len(failed)} failed)." if failed else "."),
            "applied": applied,
            "skipped": [],
            "failed": failed,
        }
    )


@api_method("transfer_players", required_scope=PluginScope.SERVERS_COMMAND)
@trigger_event(
    before="before_players_transfer",
    after="after_players_transfer",
    identity_keys=("server_name",),
)
async def transfer_players(
    request: TransferPlayersRequest, *, app_context: AppContext
) -> TransferPlayersResponse:
    """Transfer one or more online players to another Bedrock server or host:port."""
    server_name = request.server_name
    server = app_context.get_server(server_name)
    if not await server.is_running():
        raise ServerNotRunningError(f"Server '{server_name}' is not running.")

    host = request.host.strip() if request.host else None
    port = request.port
    if request.target_server is not None:
        target = app_context.get_server(request.target_server)
        if port is None:
            props = await target.properties.get_server_properties()
            raw_port = props.get("server-port") if isinstance(props, dict) else None
            try:
                port = int(str(raw_port)) if raw_port is not None else 19132
            except ValueError:
                port = 19132
        if not host:
            host = "127.0.0.1"
    resolved_port = int(port) if port is not None else 19132
    assert host is not None

    applied: list[str] = []
    failed: dict[str, FailureInfo] = {}
    for raw_name in request.players:
        name = raw_name.strip()
        cmd = transfer_command(name, host, resolved_port)
        try:
            await server.send_command(cmd)
        except Exception as error:
            failed[name] = FailureInfo(code="server_error", message=str(error))
            continue
        applied.append(name)
    return TransferPlayersResponse.model_validate(
        {
            "server_name": server_name,
            "message": f"Transferred {len(applied)} player(s) to {host}:{resolved_port}"
            + (f" ({len(failed)} failed)." if failed else "."),
            "applied": applied,
            "skipped": [],
            "failed": failed,
        }
    )


async def _emit_group_event(
    app_context: AppContext,
    *,
    action: str,
    group_id: int,
    group_name: str,
    member_ids: list[int],
) -> None:
    events = getattr(app_context, "_events", None)
    if events is not None and events.accepting:
        try:
            await events.emit(
                "after_player_group_changed",
                {
                    "action": action,
                    "group_id": group_id,
                    "group_name": group_name,
                    "member_ids": member_ids,
                },
            )
        except Exception as error:
            logger.warning("Failed to emit 'after_player_group_changed': %s", error)


@api_method("list_player_groups", required_scope=PluginScope.PLAYERS_READ)
async def list_player_groups(
    request: ListPlayerGroupsRequest, *, app_context: AppContext
) -> ListPlayerGroupsResponse:
    """Return all managed player groups with member IDs."""
    del request
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    rows = await storage.list_player_groups()
    return ListPlayerGroupsResponse(
        status="success",
        groups=[PlayerGroupInfo.model_validate(row) for row in rows],
    )


@api_method("create_player_group", required_scope=PluginScope.PLAYERS_MANAGE)
async def create_player_group(
    request: CreatePlayerGroupRequest, *, app_context: AppContext
) -> CreatePlayerGroupResponse:
    """Create a managed player group with optional initial members."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    created = await storage.create_player_group(
        name=request.name,
        color=request.color,
        description=request.description,
        is_public=request.is_public,
        player_ids=list(request.player_ids),
    )
    info = PlayerGroupInfo.model_validate(created)
    await _emit_group_event(
        app_context,
        action="created",
        group_id=info.id,
        group_name=info.name,
        member_ids=list(info.member_ids),
    )
    return CreatePlayerGroupResponse(
        status="success",
        message=f"Created player group '{info.name}'.",
        group=info,
    )


@api_method("update_player_group", required_scope=PluginScope.PLAYERS_MANAGE)
async def update_player_group(
    request: UpdatePlayerGroupRequest, *, app_context: AppContext
) -> UpdatePlayerGroupResponse:
    """Update a managed player group's name, color, or description."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    updated = await storage.update_player_group(
        request.group_id,
        name=(
            request.name
            if "name" in request.model_fields_set and request.name is not None
            else UNSET
        ),
        color=request.color if "color" in request.model_fields_set else UNSET,
        description=(
            request.description if "description" in request.model_fields_set else UNSET
        ),
        is_public=(
            request.is_public
            if "is_public" in request.model_fields_set and request.is_public is not None
            else UNSET
        ),
    )
    info = PlayerGroupInfo.model_validate(updated)
    await _emit_group_event(
        app_context,
        action="updated",
        group_id=info.id,
        group_name=info.name,
        member_ids=list(info.member_ids),
    )
    return UpdatePlayerGroupResponse(
        status="success",
        message=f"Updated player group '{info.name}'.",
        group=info,
    )


@api_method("delete_player_group", required_scope=PluginScope.PLAYERS_MANAGE)
async def delete_player_group(
    request: DeletePlayerGroupRequest, *, app_context: AppContext
) -> DeletePlayerGroupResponse:
    """Delete a managed player group by ID."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    deleted = await storage.delete_player_group(request.group_id)
    await _emit_group_event(
        app_context,
        action="deleted",
        group_id=int(deleted["id"]),
        group_name=str(deleted["name"]),
        member_ids=list(deleted.get("member_ids", [])),
    )
    return DeletePlayerGroupResponse(
        status="success",
        message=f"Deleted player group '{deleted['name']}'.",
        group_id=request.group_id,
    )


@api_method("set_player_group_members", required_scope=PluginScope.PLAYERS_MANAGE)
async def set_player_group_members(
    request: SetPlayerGroupMembersRequest, *, app_context: AppContext
) -> SetPlayerGroupMembersResponse:
    """Replace, add, or remove members on a managed player group."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    updated = await storage.set_player_group_members(
        request.group_id,
        player_ids=request.player_ids,
        add_player_ids=request.add_player_ids,
        remove_player_ids=request.remove_player_ids,
    )
    info = PlayerGroupInfo.model_validate(updated)
    await _emit_group_event(
        app_context,
        action="members_changed",
        group_id=info.id,
        group_name=info.name,
        member_ids=list(info.member_ids),
    )
    return SetPlayerGroupMembersResponse(
        status="success",
        message=f"Updated membership for player group '{info.name}' ({info.member_count} member(s)).",
        group=info,
    )


@api_method("apply_player_group", required_scope=PluginScope.PLAYERS_MANAGE)
async def apply_player_group(
    request: ApplyPlayerGroupRequest, *, app_context: AppContext
) -> ApplyPlayerGroupResponse:
    """Bulk-apply a player group's members to allowlists, permissions, or bans across servers."""
    from ..models.allowlist import (
        AddToAllowlistRequest,
        AllowlistPlayerPayload,
        RemoveFromAllowlistRequest,
    )
    from ..models.ban import (
        AddServerBanRequest,
        BanPlayerPayload,
        RemoveServerBanRequest,
    )
    from ..models.permissions import (
        PlayerPermissionPayload,
        RemovePermissionsRequest,
        SetPermissionsRequest,
    )
    from . import allowlist as allowlist_api
    from . import ban as ban_api
    from . import permissions as permissions_api

    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    group_dict, members = await storage.get_player_group_members_records(
        request.group_id
    )
    results: list[PlayerGroupApplyServerResult] = []
    for srv_name in request.servers:
        if not members:
            results.append(
                PlayerGroupApplyServerResult(
                    server_name=srv_name, status="skipped", applied=[], skipped=[]
                )
            )
            continue
        try:
            if request.action == "allowlist_add":
                res = await allowlist_api.add_to_allowlist(
                    AddToAllowlistRequest(
                        server_name=srv_name,
                        players=[
                            AllowlistPlayerPayload(
                                name=m["name"],
                                xuid=m.get("xuid"),
                                ignoresPlayerLimit=request.ignores_player_limit,
                            )
                            for m in members
                            if m.get("name")
                        ],
                    ),
                    app_context=app_context,
                )
                results.append(
                    PlayerGroupApplyServerResult(
                        server_name=srv_name,
                        status="success",
                        applied=list(res.applied),
                        skipped=list(res.skipped),
                    )
                )
            elif request.action == "allowlist_remove":
                res_rm = await allowlist_api.remove_from_allowlist(
                    RemoveFromAllowlistRequest(
                        server_name=srv_name,
                        players=[m["name"] for m in members if m.get("name")],
                    ),
                    app_context=app_context,
                )
                results.append(
                    PlayerGroupApplyServerResult(
                        server_name=srv_name,
                        status="success",
                        applied=list(res_rm.applied),
                        skipped=list(res_rm.skipped),
                    )
                )
            elif request.action == "permissions_set":
                verified = [m for m in members if m.get("xuid")]
                skipped_names = [m["name"] for m in members if not m.get("xuid")]
                if not verified:
                    results.append(
                        PlayerGroupApplyServerResult(
                            server_name=srv_name,
                            status="skipped",
                            applied=[],
                            skipped=skipped_names,
                        )
                    )
                    continue
                assert request.permission is not None
                res_perm = await permissions_api.set_permissions(
                    SetPermissionsRequest(
                        server_name=srv_name,
                        players=[
                            PlayerPermissionPayload(
                                xuid=m["xuid"],
                                name=m["name"],
                                permission=request.permission,
                            )
                            for m in verified
                        ],
                    ),
                    app_context=app_context,
                )
                results.append(
                    PlayerGroupApplyServerResult(
                        server_name=srv_name,
                        status="partial" if skipped_names else "success",
                        applied=list(res_perm.applied),
                        skipped=list(res_perm.skipped) + skipped_names,
                    )
                )
            elif request.action == "permissions_remove":
                verified_xuids = [m["xuid"] for m in members if m.get("xuid")]
                skipped_names = [m["name"] for m in members if not m.get("xuid")]
                if not verified_xuids:
                    results.append(
                        PlayerGroupApplyServerResult(
                            server_name=srv_name,
                            status="skipped",
                            applied=[],
                            skipped=skipped_names,
                        )
                    )
                    continue
                res_pr = await permissions_api.remove_permissions(
                    RemovePermissionsRequest(
                        server_name=srv_name, players=verified_xuids
                    ),
                    app_context=app_context,
                )
                results.append(
                    PlayerGroupApplyServerResult(
                        server_name=srv_name,
                        status="partial" if skipped_names else "success",
                        applied=list(res_pr.applied),
                        skipped=list(res_pr.skipped) + skipped_names,
                    )
                )
            elif request.action == "ban_add":
                verified = [m for m in members if m.get("xuid")]
                skipped_names = [m["name"] for m in members if not m.get("xuid")]
                if not verified:
                    results.append(
                        PlayerGroupApplyServerResult(
                            server_name=srv_name,
                            status="skipped",
                            applied=[],
                            skipped=skipped_names,
                        )
                    )
                    continue
                res_ban = await ban_api.add_server_ban(
                    AddServerBanRequest(
                        server_name=srv_name,
                        players=[
                            BanPlayerPayload(
                                xuid=m["xuid"],
                                name=m["name"],
                                reason=request.reason,
                                duration_seconds=request.duration_seconds,
                                expires_at=request.expires_at,
                            )
                            for m in verified
                        ],
                        actor_user_id=request.actor_user_id,
                        actor_username=request.actor_username,
                    ),
                    app_context=app_context,
                )
                results.append(
                    PlayerGroupApplyServerResult(
                        server_name=srv_name,
                        status="partial" if skipped_names else "success",
                        applied=list(res_ban.applied),
                        skipped=list(res_ban.skipped) + skipped_names,
                    )
                )
            elif request.action == "ban_remove":
                verified_xuids = [m["xuid"] for m in members if m.get("xuid")]
                skipped_names = [m["name"] for m in members if not m.get("xuid")]
                if not verified_xuids:
                    results.append(
                        PlayerGroupApplyServerResult(
                            server_name=srv_name,
                            status="skipped",
                            applied=[],
                            skipped=skipped_names,
                        )
                    )
                    continue
                res_unban = await ban_api.remove_server_ban(
                    RemoveServerBanRequest(
                        server_name=srv_name,
                        players=verified_xuids,
                        reason=request.reason,
                        actor_user_id=request.actor_user_id,
                        actor_username=request.actor_username,
                    ),
                    app_context=app_context,
                )
                results.append(
                    PlayerGroupApplyServerResult(
                        server_name=srv_name,
                        status="partial" if skipped_names else "success",
                        applied=list(res_unban.applied),
                        skipped=list(res_unban.skipped) + skipped_names,
                    )
                )
        except Exception as error:
            results.append(
                PlayerGroupApplyServerResult(
                    server_name=srv_name,
                    status="error",
                    applied=[],
                    skipped=[],
                    error=str(error),
                )
            )

    await _emit_group_event(
        app_context,
        action="applied",
        group_id=int(group_dict["id"]),
        group_name=str(group_dict["name"]),
        member_ids=list(group_dict.get("member_ids", [])),
    )
    return ApplyPlayerGroupResponse(
        status="success",
        message=f"Applied group '{group_dict['name']}' ({request.action}) across {len(results)} server(s).",
        group_id=request.group_id,
        action=request.action,
        results=results,
    )


async def _collect_player_access_matrix(
    app_context: AppContext, player: dict[str, Any]
) -> tuple[Any, list[PlayerServerAccessInfo]]:
    from ..models.ban import BanInfo

    name_lower = str(player.get("name") or "").strip().lower()
    xuid = str(player["xuid"]).strip() if player.get("xuid") else None

    global_ban: BanInfo | None = None
    if xuid:
        global_bans = await app_context.server_service.get_global_bans(
            include_expired=False
        )
        for gb in global_bans:
            if gb.xuid == xuid:
                global_ban = BanInfo.model_validate(gb.model_dump())
                break

    state = getattr(app_context, "_state", None)
    server_names = sorted(state.servers.servers.keys()) if state is not None else []
    server_rows: list[PlayerServerAccessInfo] = []

    for srv_name in server_names:
        allowlisted = False
        ignores_limit = False
        permission_level: str | None = None
        banned = False
        ban_reason: str | None = None
        ban_expires_at: str | None = None
        ban_schedule_id: str | None = None

        try:
            srv = app_context.prepare_server(srv_name)
            try:
                allowlist = await srv.allowlist.get_allowlist()
                for entry in allowlist:
                    if not isinstance(entry, dict):
                        continue
                    e_xuid = str(entry.get("xuid") or "").strip()
                    e_name = str(entry.get("name") or "").strip().lower()
                    if (xuid and e_xuid == xuid) or (
                        name_lower and e_name == name_lower
                    ):
                        allowlisted = True
                        ignores_limit = bool(entry.get("ignoresPlayerLimit", False))
                        break
            except Exception:
                pass

            if xuid:
                try:
                    perms = await srv.permissions.get_formatted_permissions({})
                    for entry in perms:
                        if str(entry.get("xuid") or "").strip() == xuid:
                            permission_level = str(entry.get("permission_level") or "")
                            break
                except Exception:
                    pass

                try:
                    bans = await app_context.server_service.get_server_bans(
                        server_name=srv_name,
                        include_global=False,
                        include_expired=False,
                    )
                    for b in bans:
                        if b.xuid == xuid:
                            banned = True
                            ban_reason = b.reason
                            ban_expires_at = b.expires_at
                            ban_schedule_id = b.unban_schedule_id
                            break
                except Exception:
                    pass
        except Exception:
            pass

        server_rows.append(
            PlayerServerAccessInfo(
                server_name=srv_name,
                allowlisted=allowlisted,
                ignores_player_limit=ignores_limit,
                permission_level=permission_level or None,
                banned=banned,
                ban_reason=ban_reason,
                ban_expires_at=ban_expires_at,
                ban_unban_schedule_id=ban_schedule_id,
            )
        )

    return global_ban, server_rows


@api_method("get_player_access", required_scope=PluginScope.PLAYERS_READ)
async def get_player_access(
    request: GetPlayerAccessRequest, *, app_context: AppContext
) -> GetPlayerAccessResponse:
    """Return a player's allowlist, permission, and ban status across all servers."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    player = await storage.get_player_by_id(request.player_id)
    global_ban, server_rows = await _collect_player_access_matrix(app_context, player)
    return GetPlayerAccessResponse(
        status="success",
        player_id=int(player["id"]),
        name=str(player["name"]),
        xuid=player.get("xuid"),
        global_ban=global_ban,
        servers=server_rows,
    )


@api_method("update_player_access", required_scope=PluginScope.PLAYERS_MANAGE)
async def update_player_access(
    request: UpdatePlayerAccessRequest, *, app_context: AppContext
) -> UpdatePlayerAccessResponse:
    """Update a player's allowlist, permission level, or ban status across multiple servers."""
    from ..models.allowlist import (
        AddToAllowlistRequest,
        AllowlistPlayerPayload,
        RemoveFromAllowlistRequest,
    )
    from ..models.ban import (
        AddServerBanRequest,
        BanPlayerPayload,
        RemoveServerBanRequest,
    )
    from ..models.permissions import (
        PlayerPermissionPayload,
        RemovePermissionsRequest,
        SetPermissionsRequest,
    )
    from . import allowlist as allowlist_api
    from . import ban as ban_api
    from . import permissions as permissions_api

    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    player = await storage.get_player_by_id(request.player_id)
    player_name = str(player["name"])
    player_xuid = str(player["xuid"]).strip() if player.get("xuid") else None

    updated_servers: list[str] = []
    errors: dict[str, str] = {}

    for item in request.servers:
        srv_name = item.server_name
        try:
            if item.allowlisted is True:
                await allowlist_api.add_to_allowlist(
                    AddToAllowlistRequest(
                        server_name=srv_name,
                        players=[
                            AllowlistPlayerPayload(
                                name=player_name,
                                xuid=player_xuid,
                                ignoresPlayerLimit=bool(item.ignores_player_limit),
                            )
                        ],
                    ),
                    app_context=app_context,
                )
            elif item.allowlisted is False:
                await allowlist_api.remove_from_allowlist(
                    RemoveFromAllowlistRequest(
                        server_name=srv_name, players=[player_name]
                    ),
                    app_context=app_context,
                )

            if item.permission_level is not None:
                if not player_xuid:
                    raise BSMError(
                        "Verified XUID is required to modify server permissions."
                    )
                if item.permission_level == "none":
                    await permissions_api.remove_permissions(
                        RemovePermissionsRequest(
                            server_name=srv_name, players=[player_xuid]
                        ),
                        app_context=app_context,
                    )
                else:
                    await permissions_api.set_permissions(
                        SetPermissionsRequest(
                            server_name=srv_name,
                            players=[
                                PlayerPermissionPayload(
                                    xuid=player_xuid,
                                    name=player_name,
                                    permission=item.permission_level,
                                )
                            ],
                        ),
                        app_context=app_context,
                    )

            if item.banned is True:
                if not player_xuid:
                    raise BSMError("Verified XUID is required to ban a player.")
                await ban_api.add_server_ban(
                    AddServerBanRequest(
                        server_name=srv_name,
                        players=[
                            BanPlayerPayload(
                                xuid=player_xuid,
                                name=player_name,
                                reason=item.ban_reason,
                                duration_seconds=item.ban_duration_seconds,
                                expires_at=item.ban_expires_at,
                            )
                        ],
                        actor_user_id=request.actor_user_id,
                        actor_username=request.actor_username,
                    ),
                    app_context=app_context,
                )
            elif item.banned is False:
                if not player_xuid:
                    raise BSMError("Verified XUID is required to unban a player.")
                await ban_api.remove_server_ban(
                    RemoveServerBanRequest(
                        server_name=srv_name,
                        players=[player_xuid],
                        reason=item.ban_reason,
                        actor_user_id=request.actor_user_id,
                        actor_username=request.actor_username,
                    ),
                    app_context=app_context,
                )

            updated_servers.append(srv_name)
        except Exception as error:
            errors[srv_name] = str(error)

    _, refreshed_rows = await _collect_player_access_matrix(app_context, player)
    return UpdatePlayerAccessResponse(
        status="success",
        message=f"Updated access for '{player_name}' on {len(updated_servers)} server(s)"
        + (f" ({len(errors)} failed)." if errors else "."),
        player_id=int(player["id"]),
        updated_servers=updated_servers,
        errors=errors,
        servers=refreshed_rows,
    )


@api_method("get_my_player_profile", required_scope=PluginScope.PLAYERS_READ)
async def get_my_player_profile(
    request: GetMyPlayerProfileRequest, *, app_context: AppContext
) -> GetMyPlayerProfileResponse:
    """Return read-only linked player profile(s), stats, server access, and moderation summary for a user."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    linked_records = await storage.get_players_by_user_id(request.user_id)
    if not linked_records:
        return GetMyPlayerProfileResponse(status="success", players=[])

    by_xuid, by_name = _build_online_servers_index(app_context)
    player_ids = [int(r["id"]) for r in linked_records if r.get("id") is not None]
    groups_map = await storage.get_groups_by_player_ids(player_ids)
    warnings_map = await storage.get_active_warning_counts(player_ids)

    profiles: list[MyPlayerProfile] = []
    internal_audit_actions = {"dispute", "void", "restore"}
    for record in linked_records:
        pid = int(record["id"])
        enriched = _enrich_player(record, by_xuid, by_name, groups_map, warnings_map)
        safe_player = MyPlayerInfo.model_validate(
            {
                "id": enriched.id,
                "name": enriched.name,
                "xuid": enriched.xuid,
                "user_id": enriched.user_id,
                "linked_username": enriched.linked_username,
                "is_online": enriched.is_online,
                "online_servers": enriched.online_servers,
                "last_server": enriched.last_server,
                "last_seen_at": enriched.last_seen_at,
                "first_seen_at": enriched.first_seen_at,
                "groups": [grp for grp in enriched.groups if grp.is_public],
                "active_warnings": enriched.active_warnings,
            }
        )
        plugin_sections: list[dict[str, Any]] = []
        pm = app_context.plugin_manager
        if pm is not None and hasattr(pm, "collect_player_profile_sections"):
            plugin_sections = await pm.collect_player_profile_sections(safe_player)
        hist = await storage.get_player_history(pid, limit=20)
        global_ban, access_rows = await _collect_player_access_matrix(
            app_context, record
        )
        safe_global_ban = (
            {
                "is_global": global_ban.is_global,
                "server_name": global_ban.server_name,
                "reason": global_ban.reason,
                "banned_at": global_ban.banned_at,
                "expires_at": global_ban.expires_at,
            }
            if global_ban is not None
            else None
        )
        safe_access_rows = [
            {
                "server_name": row.server_name,
                "allowlisted": row.allowlisted,
                "ignores_player_limit": row.ignores_player_limit,
                "permission_level": row.permission_level,
                "banned": row.banned,
                "ban_reason": row.ban_reason,
                "ban_expires_at": row.ban_expires_at,
            }
            for row in access_rows
        ]
        _, mod_events = await storage.get_player_moderation_events(pid, limit=50)
        safe_mod_events = [
            {
                "id": ev["id"],
                "server_name": ev.get("server_name"),
                "action": ev["action"],
                "reason": ev.get("reason"),
                "expires_at": ev.get("expires_at"),
                "status": ev.get("status", "active"),
                "resolved_at": ev.get("resolved_at"),
                "created_at": ev["created_at"],
            }
            for ev in mod_events
            if ev.get("action") not in internal_audit_actions
        ]
        profiles.append(
            MyPlayerProfile.model_validate(
                {
                    "player": safe_player,
                    "total_sessions": hist["total_sessions"],
                    "total_playtime_seconds": hist["total_playtime_seconds"],
                    "per_server": hist["per_server"],
                    "recent_sessions": hist["sessions"],
                    "name_history": hist["name_history"],
                    "global_ban": safe_global_ban,
                    "server_access": safe_access_rows,
                    "moderation_events": safe_mod_events,
                    "plugin_sections": plugin_sections,
                }
            )
        )
    return GetMyPlayerProfileResponse(status="success", players=profiles)


@api_method("prune_player_moderation_events", required_scope=PluginScope.BANS_MANAGE)
async def prune_player_moderation_events(
    request: PrunePlayerModerationRequest, *, app_context: AppContext
) -> PrunePlayerModerationResponse:
    """Count or delete old/voided player moderation log entries."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    count = await storage.prune_moderation_events(
        older_than_days=request.older_than_days,
        voided_only=request.voided_only,
        dry_run=request.dry_run,
    )
    verb = "Would prune" if request.dry_run else "Pruned"
    return PrunePlayerModerationResponse(
        status="success",
        message=f"{verb} {count} moderation event(s).",
        pruned_count=count,
        dry_run=request.dry_run,
    )
