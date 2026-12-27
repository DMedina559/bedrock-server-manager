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
        player.model_dump(mode="python", exclude_none=True)
        for player in request.players
    ]
    logger.info(
        "Adding %s player(s) to allowlist for '%s'.", len(players_data), server_name
    )
    server = app_context.get_server(server_name)
    async with server.operation_lock:
        applied, skipped = await server.allowlist.add_to_allowlist_batch(players_data)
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
