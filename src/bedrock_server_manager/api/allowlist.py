import logging

from ..context import AppContext
from ..events import trigger_event
from ..models.allowlist import (
    AddToAllowlistRequest,
    AddToAllowlistResponse,
    GetAllowlistRequest,
    GetAllowlistResponse,
    RemoveFromAllowlistRequest,
    RemoveFromAllowlistResponse,
)
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope

logger = logging.getLogger(__name__)


@api_method("add_to_allowlist", required_scope=PluginScope.ALLOWLIST_MANAGE)
@trigger_event(
    before="before_allowlist_change",
    after="after_allowlist_change",
    identity_keys=("server_name",),
)
async def add_to_allowlist(
    request: AddToAllowlistRequest, *, app_context: AppContext
) -> AddToAllowlistResponse:
    """Adds a batch of players to the server's allowlist."""
    server_name = request.server_name
    players_data = [
        player.model_dump(mode="python", exclude_none=True, exclude={"alias"})
        for player in request.players
    ]
    logger.debug(
        "Adding %s player(s) to allowlist for '%s'.", len(players_data), server_name
    )
    server = app_context.get_server(server_name)
    async with server.operation_lock:
        applied, skipped = await server.allowlist.add_to_allowlist_batch(players_data)
    storage = getattr(app_context, "_storage", None)
    if storage is not None:
        for player in request.players:
            if player.alias and player.alias.strip():
                await storage.upsert_player_alias(
                    name=player.name.strip(),
                    xuid=player.xuid.strip() if player.xuid else None,
                    alias=player.alias.strip(),
                )
    return AddToAllowlistResponse(
        server_name=server_name,
        message=f"Added {len(applied)} player(s) to the allowlist ({len(skipped)} skipped).",
        applied=applied,
        skipped=skipped,
    )


@api_method("get_allowlist", required_scope=PluginScope.ALLOWLIST_READ)
async def get_allowlist(
    request: GetAllowlistRequest, *, app_context: AppContext
) -> GetAllowlistResponse:
    """Return the current allowlist for a given server enriched with player aliases."""
    server = app_context.get_server(request.server_name)
    players = list(await server.allowlist.get_allowlist())
    storage = getattr(app_context, "_storage", None)
    if storage is not None and players:
        alias_by_xuid, alias_by_name = await storage.get_aliases_for_players(
            xuids=[str(p["xuid"]) for p in players if p.get("xuid")],
            names=[str(p["name"]) for p in players if p.get("name")],
        )
        enriched = []
        for entry in players:
            xuid = str(entry["xuid"]).strip() if entry.get("xuid") else ""
            name = str(entry["name"]).strip() if entry.get("name") else ""
            alias = (alias_by_xuid.get(xuid) if xuid else None) or (
                alias_by_name.get(name.lower()) if name else None
            )
            enriched.append({**entry, "alias": alias})
        players = enriched
    return GetAllowlistResponse.model_validate(
        {"status": "success", "players": players}
    )


@api_method("remove_from_allowlist", required_scope=PluginScope.ALLOWLIST_MANAGE)
@trigger_event(
    before="before_allowlist_change",
    after="after_allowlist_change",
    identity_keys=("server_name",),
)
async def remove_from_allowlist(
    request: RemoveFromAllowlistRequest, *, app_context: AppContext
) -> RemoveFromAllowlistResponse:
    """Remove a batch of players from the server's allowlist."""
    server_name = request.server_name
    player_names = request.players
    server = app_context.get_server(server_name)
    async with server.operation_lock:
        applied, skipped = await server.allowlist.remove_from_allowlist_batch(
            player_names
        )
    return RemoveFromAllowlistResponse(
        server_name=server_name,
        message=f"Removed {len(applied)} player(s) from the allowlist ({len(skipped)} skipped).",
        applied=applied,
        skipped=skipped,
    )
