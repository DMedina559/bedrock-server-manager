"""Provide API functions for managing per-server and global player bans."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from ..context import AppContext
from ..error import BSMError, ResourceNotFoundError
from ..events import trigger_event
from ..models.ban import (
    AddGlobalBanRequest,
    AddGlobalBanResponse,
    AddServerBanRequest,
    AddServerBanResponse,
    BanPlayerPayload,
    GetGlobalBansRequest,
    GetGlobalBansResponse,
    GetServerBansRequest,
    GetServerBansResponse,
    RemoveGlobalBanRequest,
    RemoveGlobalBanResponse,
    RemoveServerBanRequest,
    RemoveServerBanResponse,
)
from ..models.scheduler import SaveScheduleRequest
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope
from ..state.settings import ScheduledTask

logger = logging.getLogger(__name__)
_SCHEDULE_ID_SAFE = re.compile(r"[^a-zA-Z0-9_.-]+")


def _resolve_expires_at(player: BanPlayerPayload) -> datetime | None:
    if player.expires_at is not None:
        raw = player.expires_at.strip()
        normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    if player.duration_seconds is not None:
        return datetime.now(timezone.utc) + timedelta(
            seconds=int(player.duration_seconds)
        )
    return None


def _build_unban_schedule_id(server_name: str | None, xuid: str) -> str:
    safe_scope = (
        _SCHEDULE_ID_SAFE.sub("_", server_name)[:48] if server_name else "global"
    )
    safe_xuid = _SCHEDULE_ID_SAFE.sub("_", xuid)[:36]
    return f"unban.{safe_scope}.{safe_xuid}"[:100]


def _has_unban_scheduler(app_context: AppContext, task_name: str) -> bool:
    scheduler = getattr(app_context, "_scheduler", None)
    if scheduler is None:
        try:
            scheduler = app_context.scheduler
        except Exception:
            return False
    return bool(scheduler is not None and scheduler.tasks.available(task_name))


async def _schedule_unban(
    app_context: AppContext,
    schedule_id: str,
    *,
    server_name: str | None,
    xuid: str,
    expires_at: datetime,
) -> str | None:
    scheduler = getattr(app_context, "_scheduler", None)
    if scheduler is None:
        try:
            scheduler = app_context.scheduler
        except Exception:
            return None
    if server_name is not None:
        task_name = "player:unban"
        targets: dict[str, Any] = {"servers": [server_name], "players": [xuid]}
    else:
        task_name = "player:global_unban"
        targets = {"players": [xuid]}
    if not scheduler.tasks.available(task_name):
        return None
    try:
        cfg = ScheduledTask(
            enabled=True,
            schedule_kind="once",
            run_at=expires_at.astimezone(timezone.utc).isoformat(),
            task=task_name,
            targets=targets,
            options={"reason": "Temporary ban expired"},
        )
        await scheduler.save(
            SaveScheduleRequest(schedule_id=schedule_id, configuration=cfg)
        )
        return schedule_id
    except Exception as error:
        logger.warning(
            "Could not schedule automatic unban '%s' for XUID '%s': %s",
            schedule_id,
            xuid,
            error,
        )
        return None


async def _delete_unban_schedules(
    app_context: AppContext, schedule_ids: list[str]
) -> None:
    scheduler = getattr(app_context, "_scheduler", None)
    if scheduler is None:
        try:
            scheduler = app_context.scheduler
        except Exception:
            return
    if not schedule_ids:
        return
    for schedule_id in set(schedule_ids):
        if not schedule_id:
            continue
        try:
            await scheduler.delete(schedule_id)
        except (ResourceNotFoundError, KeyError):
            pass
        except Exception as error:
            logger.warning(
                "Could not remove unban schedule '%s': %s", schedule_id, error
            )


async def _enrich_ban_aliases(
    app_context: AppContext, bans: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    storage = getattr(app_context, "_storage", None)
    if storage is None or not bans:
        return bans
    alias_by_xuid, alias_by_name = await storage.get_aliases_for_players(
        xuids=[str(b["xuid"]) for b in bans if b.get("xuid")],
        names=[str(b["player_name"]) for b in bans if b.get("player_name")],
    )
    return [
        {
            **entry,
            "alias": alias_by_xuid.get(str(entry.get("xuid") or ""))
            or alias_by_name.get(str(entry.get("player_name") or "").lower()),
        }
        for entry in bans
    ]


async def _emit_moderation_event(
    app_context: AppContext,
    *,
    event_name: str,
    action: str,
    player_name: str,
    xuid: str | None,
    server_name: str | None,
    reason: str | None,
    expires_at: datetime | None,
    actor_user_id: int | None,
    actor_username: str | None,
) -> None:
    storage = getattr(app_context, "_storage", None)
    recorded: dict[str, Any] | None = None
    if storage is not None:
        try:
            recorded = await storage.record_moderation_event(
                action=action,
                player_name=player_name,
                xuid=xuid,
                server_name=server_name,
                reason=reason,
                expires_at=expires_at,
                actor_user_id=actor_user_id,
                actor_username=actor_username,
            )
        except Exception as error:
            logger.warning(
                "Failed to persist moderation event (%s) for '%s': %s",
                action,
                player_name,
                error,
            )
    events = getattr(app_context, "_events", None)
    if events is not None and events.accepting:
        try:
            await events.emit(
                event_name,
                {
                    "action": action,
                    "player_name": player_name,
                    "xuid": xuid,
                    "player_id": recorded.get("player_id") if recorded else None,
                    "server_name": server_name,
                    "is_global": server_name is None,
                    "reason": reason,
                    "expires_at": (
                        expires_at.astimezone(timezone.utc).isoformat()
                        if expires_at is not None
                        else None
                    ),
                    "actor_username": (
                        recorded.get("actor_username") if recorded else actor_username
                    ),
                },
            )
        except Exception as error:
            logger.warning("Failed to emit '%s' event: %s", event_name, error)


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
    entries: list[tuple[str, str, str | None, datetime | None, str | None]] = []
    meta_by_xuid: dict[str, tuple[str, str | None, datetime | None, str | None]] = {}
    has_scheduler = _has_unban_scheduler(app_context, "player:unban")
    for p in request.players:
        expires_at = _resolve_expires_at(p)
        schedule_id = (
            _build_unban_schedule_id(server_name, p.xuid)
            if expires_at is not None and has_scheduler
            else None
        )
        entries.append((p.xuid, p.name, p.reason, expires_at, schedule_id))
        meta_by_xuid[p.xuid] = (p.name, p.reason, expires_at, schedule_id)

    obsolete_schedules: list[str] = []
    applied, skipped = await app_context.server_service.add_server_bans(
        server_name=server_name,
        players=entries,
        banned_by_user_id=request.actor_user_id,
        removed_schedule_ids_out=obsolete_schedules,
    )
    await _delete_unban_schedules(app_context, obsolete_schedules)
    for xuid in applied:
        name, reason, expires_at, schedule_id = meta_by_xuid[xuid]
        if expires_at is not None and schedule_id is not None:
            await _schedule_unban(
                app_context,
                schedule_id,
                server_name=server_name,
                xuid=xuid,
                expires_at=expires_at,
            )
        await _emit_moderation_event(
            app_context,
            event_name="after_player_banned",
            action="ban",
            player_name=name,
            xuid=xuid,
            server_name=server_name,
            reason=reason,
            expires_at=expires_at,
            actor_user_id=request.actor_user_id,
            actor_username=request.actor_username,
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
    removed_details: list[dict[str, str | None]] = []
    applied, skipped = await app_context.server_service.remove_server_bans(
        server_name=server_name,
        xuids=request.players,
        removed_details_out=removed_details,
    )
    obsolete_schedules = [
        str(item["unban_schedule_id"])
        for item in removed_details
        if item.get("unban_schedule_id")
    ]
    await _delete_unban_schedules(app_context, obsolete_schedules)
    for item in removed_details:
        await _emit_moderation_event(
            app_context,
            event_name="after_player_unbanned",
            action="unban",
            player_name=str(item.get("player_name") or item.get("xuid") or "unknown"),
            xuid=item.get("xuid"),
            server_name=server_name,
            reason=request.reason,
            expires_at=None,
            actor_user_id=request.actor_user_id,
            actor_username=request.actor_username,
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
    """Return all bans for a specific server (optionally including global bans)."""
    server_name = request.server_name
    if not getattr(app_context, "_storage", None):
        raise BSMError("Database is not initialized.")
    ban_res = await app_context.server_service.get_server_bans(
        server_name=server_name,
        include_global=request.include_global,
        include_expired=request.include_expired,
    )
    bans = await _enrich_ban_aliases(app_context, [ban.model_dump() for ban in ban_res])
    return GetServerBansResponse.model_validate({"status": "success", "bans": bans})


@api_method("add_global_ban", required_scope=PluginScope.BANS_MANAGE)
@trigger_event(
    before="before_add_global_ban",
    after="after_add_global_ban",
    identity_keys=(),
)
async def add_global_ban(
    request: AddGlobalBanRequest, *, app_context: AppContext
) -> AddGlobalBanResponse:
    """Adds or updates a batch of players on the global (all-server) ban list."""
    if not getattr(app_context, "_storage", None):
        raise BSMError("Database is not initialized.")
    entries: list[tuple[str, str, str | None, datetime | None, str | None]] = []
    meta_by_xuid: dict[str, tuple[str, str | None, datetime | None, str | None]] = {}
    has_scheduler = _has_unban_scheduler(app_context, "player:global_unban")
    for p in request.players:
        expires_at = _resolve_expires_at(p)
        schedule_id = (
            _build_unban_schedule_id(None, p.xuid)
            if expires_at is not None and has_scheduler
            else None
        )
        entries.append((p.xuid, p.name, p.reason, expires_at, schedule_id))
        meta_by_xuid[p.xuid] = (p.name, p.reason, expires_at, schedule_id)

    obsolete_schedules: list[str] = []
    applied, skipped = await app_context.server_service.add_global_bans(
        players=entries,
        banned_by_user_id=request.actor_user_id,
        removed_schedule_ids_out=obsolete_schedules,
    )
    await _delete_unban_schedules(app_context, obsolete_schedules)
    for xuid in applied:
        name, reason, expires_at, schedule_id = meta_by_xuid[xuid]
        if expires_at is not None and schedule_id is not None:
            await _schedule_unban(
                app_context,
                schedule_id,
                server_name=None,
                xuid=xuid,
                expires_at=expires_at,
            )
        await _emit_moderation_event(
            app_context,
            event_name="after_player_banned",
            action="ban",
            player_name=name,
            xuid=xuid,
            server_name=None,
            reason=reason,
            expires_at=expires_at,
            actor_user_id=request.actor_user_id,
            actor_username=request.actor_username,
        )
    return AddGlobalBanResponse.model_validate(
        {
            "message": f"Applied {len(applied)} global ban(s) ({len(skipped)} skipped).",
            "applied": applied,
            "skipped": skipped,
        }
    )


@api_method("remove_global_ban", required_scope=PluginScope.BANS_MANAGE)
@trigger_event(
    before="before_remove_global_ban",
    after="after_remove_global_ban",
    identity_keys=(),
)
async def remove_global_ban(
    request: RemoveGlobalBanRequest, *, app_context: AppContext
) -> RemoveGlobalBanResponse:
    """Remove a batch of players from the global ban list by XUID."""
    if not getattr(app_context, "_storage", None):
        raise BSMError("Database is not initialized.")
    removed_details: list[dict[str, str | None]] = []
    applied, skipped = await app_context.server_service.remove_global_bans(
        xuids=request.players,
        removed_details_out=removed_details,
    )
    obsolete_schedules = [
        str(item["unban_schedule_id"])
        for item in removed_details
        if item.get("unban_schedule_id")
    ]
    await _delete_unban_schedules(app_context, obsolete_schedules)
    for item in removed_details:
        await _emit_moderation_event(
            app_context,
            event_name="after_player_unbanned",
            action="unban",
            player_name=str(item.get("player_name") or item.get("xuid") or "unknown"),
            xuid=item.get("xuid"),
            server_name=None,
            reason=request.reason,
            expires_at=None,
            actor_user_id=request.actor_user_id,
            actor_username=request.actor_username,
        )
    return RemoveGlobalBanResponse.model_validate(
        {
            "message": f"Removed {len(applied)} global ban(s) ({len(skipped)} skipped).",
            "applied": applied,
            "skipped": skipped,
        }
    )


@api_method("get_global_bans", required_scope=PluginScope.BANS_READ)
async def get_global_bans(
    request: GetGlobalBansRequest, *, app_context: AppContext
) -> GetGlobalBansResponse:
    """Return all global (all-server) bans."""
    if not getattr(app_context, "_storage", None):
        raise BSMError("Database is not initialized.")
    ban_res = await app_context.server_service.get_global_bans(
        include_expired=request.include_expired
    )
    bans = await _enrich_ban_aliases(app_context, [ban.model_dump() for ban in ban_res])
    return GetGlobalBansResponse.model_validate({"status": "success", "bans": bans})
