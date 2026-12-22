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
from ..plugins.api_bridge import api_method
from ..plugins.scopes import PluginScope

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
    """Adds a list of players to the server's allowlist."""
    server_name = request.server_name
    new_players_data = request.model_dump(mode="python")["new_players_data"]
    logger.info(
        "Adding %s player(s) to allowlist for '%s'.", len(new_players_data), server_name
    )
    server = app_context.get_server(server_name)
    async with server.operation_lock:
        added_count = await server.allowlist.add_to_allowlist(new_players_data)
    return AddToAllowlistResponse.model_validate(
        {
            "status": "success",
            "message": f"Successfully added {added_count} new players to the allowlist.",
            "added_count": added_count,
        }
    )


@api_method("get_allowlist", required_scope=PluginScope.ALLOWLIST_READ)
async def get_allowlist(
    request: GetAllowlistRequest, *, app_context: AppContext
) -> GetAllowlistResponse:
    """Return the current allowlist for a given server."""
    server = app_context.get_server(request.server_name)
    players = await server.allowlist.get_allowlist()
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
    """Remove a list of players from the server's allowlist."""
    server_name = request.server_name
    player_names = request.player_names
    if not player_names:
        return RemoveFromAllowlistResponse.model_validate(
            {
                "status": "success",
                "message": "No players specified for removal.",
                "details": {"removed": [], "not_found": []},
            }
        )
    server = app_context.get_server(server_name)
    removed_players, not_found_players = ([], [])
    async with server.operation_lock:
        for player in player_names:
            if await server.allowlist.remove_from_allowlist(player):
                removed_players.append(player)
            else:
                not_found_players.append(player)
    return RemoveFromAllowlistResponse.model_validate(
        {
            "status": "success",
            "message": "Allowlist update process completed.",
            "details": {"removed": removed_players, "not_found": not_found_players},
        }
    )
