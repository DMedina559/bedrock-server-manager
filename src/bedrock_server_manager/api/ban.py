import logging

from ..context import AppContext
from ..error import BSMError
from ..events import trigger_event
from ..models.ban import (
    AddServerBanRequest,
    AddServerBanResponse,
    GetServerBansRequest,
    GetServerBansResponse,
    RemoveServerBanRequest,
    RemoveServerBanResponse,
)
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope

logger = logging.getLogger(__name__)


@api_method("add_server_ban", required_scope=PluginScope.BANS_MANAGE)
@trigger_event(
    before="before_add_server_ban",
    after="after_add_server_ban",
    identity_keys=("server_name",),
)
async def add_server_ban(
    request: AddServerBanRequest, *, app_context: AppContext
) -> AddServerBanResponse:
    """Adds or updates a batch of players on the server ban list."""
    server_name = request.server_name
    if not getattr(app_context, "_storage", None):
        raise BSMError("Database is not initialized.")
    logger.debug(
        "Adding/updating %s ban(s) on server '%s'.",
        len(request.players),
        server_name,
    )
    applied, skipped = await app_context.server_service.add_server_bans(
        server_name=server_name,
        players=[(p.xuid, p.name, p.reason) for p in request.players],
    )
    return AddServerBanResponse(
        server_name=server_name,
        message=f"Applied {len(applied)} ban(s) ({len(skipped)} skipped).",
        applied=applied,
        skipped=skipped,
    )


@api_method("remove_server_ban", required_scope=PluginScope.BANS_MANAGE)
@trigger_event(
    before="before_remove_server_ban",
    after="after_remove_server_ban",
    identity_keys=("server_name",),
)
async def remove_server_ban(
    request: RemoveServerBanRequest, *, app_context: AppContext
) -> RemoveServerBanResponse:
    """Remove a batch of players from the server ban list by XUID."""
    server_name = request.server_name
    if not getattr(app_context, "_storage", None):
        raise BSMError("Database is not initialized.")
    logger.debug(
        "Removing %s ban(s) on server '%s'.",
        len(request.players),
        server_name,
    )
    applied, skipped = await app_context.server_service.remove_server_bans(
        server_name=server_name,
        xuids=request.players,
    )
    return RemoveServerBanResponse(
        server_name=server_name,
        message=f"Removed {len(applied)} ban(s) ({len(skipped)} skipped).",
        applied=applied,
        skipped=skipped,
    )


@api_method("get_server_bans", required_scope=PluginScope.BANS_READ)
async def get_server_bans(
    request: GetServerBansRequest, *, app_context: AppContext
) -> GetServerBansResponse:
    """Return all bans for a specific server."""
    server_name = request.server_name
    if not getattr(app_context, "_storage", None):
        raise BSMError("Database is not initialized.")
    ban_res = await app_context.server_service.get_server_bans(server_name=server_name)
    bans = [ban.model_dump() for ban in ban_res]
    storage = getattr(app_context, "_storage", None)
    if storage is not None and bans:
        alias_by_xuid, alias_by_name = await storage.get_aliases_for_players(
            xuids=[str(b["xuid"]) for b in bans if b.get("xuid")],
            names=[str(b["player_name"]) for b in bans if b.get("player_name")],
        )
        bans = [
            {
                **entry,
                "alias": alias_by_xuid.get(str(entry.get("xuid") or ""))
                or alias_by_name.get(str(entry.get("player_name") or "").lower()),
            }
            for entry in bans
        ]
    return GetServerBansResponse.model_validate({"status": "success", "bans": bans})
