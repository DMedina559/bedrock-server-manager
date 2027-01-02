# bedrock_server_manager/api/player.py
"""Provide API functions for managing the central player database."""

import logging
from typing import Any

from ..bedrock.player import discover_and_store_players
from ..bedrock.server.runtime.commands import (
    kick_command,
    tell_command,
    title_command,
    transfer_command,
)
from ..context import AppContext
from ..error import BSMError, ServerNotRunningError
from ..events import trigger_event
from ..models.common import FailureInfo
from ..models.player import (
    AddPlayersManuallyRequest,
    AddPlayersManuallyResponse,
    AddPlayerWarningRequest,
    AddPlayerWarningResponse,
    DeletePlayerCustomValueRequest,
    DeletePlayerCustomValueResponse,
    GetAllKnownPlayersRequest,
    GetAllKnownPlayersResponse,
    GetPlayerCustomValueRequest,
    GetPlayerCustomValueResponse,
    GetPlayerHistoryRequest,
    GetPlayerHistoryResponse,
    GetPlayerModerationRequest,
    GetPlayerModerationResponse,
    GetPlayerRequest,
    GetPlayerResponse,
    KickPlayersRequest,
    KickPlayersResponse,
    KnownPlayerInfo,
    LinkPlayerUserRequest,
    LinkPlayerUserResponse,
    MessagePlayersRequest,
    MessagePlayersResponse,
    PlayerModerationEventInfo,
    RemovePlayersRequest,
    RemovePlayersResponse,
    ScanAndUpdatePlayerDbRequest,
    ScanAndUpdatePlayerDbResponse,
    SetPlayerCustomValueRequest,
    SetPlayerCustomValueResponse,
    TransferPlayersRequest,
    TransferPlayersResponse,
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
) -> KnownPlayerInfo:
    xuid = record.get("xuid")
    name = str(record.get("name") or "")
    servers = by_xuid.get(str(xuid), []) if xuid else by_name.get(name.lower(), [])
    unique_servers = sorted(set(servers))
    last_server = record.get("last_server") or (
        unique_servers[0] if unique_servers else None
    )
    return KnownPlayerInfo.model_validate(
        {
            **record,
            "is_online": bool(unique_servers),
            "online_servers": unique_servers,
            "last_server": last_server,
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
    return GetPlayerResponse(
        status="success",
        player=_enrich_player(record, by_xuid, by_name),
    )


@api_method("get_player_history", required_scope=PluginScope.PLAYERS_READ)
async def get_player_history(
    request: GetPlayerHistoryRequest, *, app_context: AppContext
) -> GetPlayerHistoryResponse:
    """Return session history and per-server playtime totals for a player."""
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    history = await storage.get_player_history(request.player_id, limit=request.limit)
    return GetPlayerHistoryResponse.model_validate({"status": "success", **history})


@api_method("get_all_known_players", required_scope=PluginScope.PLAYERS_READ)
async def get_all_known_players(
    request: GetAllKnownPlayersRequest, *, app_context: AppContext
) -> GetAllKnownPlayersResponse:
    """Return all player data from the database enriched with live online status."""
    logger.debug("Request to get all known players.")
    storage = app_context.storage
    if storage is None:
        raise BSMError("Storage is not initialized.")
    raw_players = list(await storage.get_all_players())
    by_xuid, by_name = _build_online_servers_index(app_context)
    players = [_enrich_player(record, by_xuid, by_name) for record in raw_players]
    return GetAllKnownPlayersResponse(status="success", players=players)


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
