"""Repository for recording and querying player moderation history."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...error import ResourceNotFoundError
from ..models import Player, PlayerModerationEvent, User


def _format_utc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def _normalize_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _serialize_event(
    event: PlayerModerationEvent, *, resolved_actor_username: str | None = None
) -> dict[str, Any]:
    return {
        "id": int(event.id),
        "player_id": int(event.player_id) if event.player_id is not None else None,
        "xuid": str(event.xuid) if event.xuid is not None else None,
        "player_name": str(event.player_name or ""),
        "server_name": event.server_name,
        "action": str(event.action),
        "reason": event.reason,
        "expires_at": _format_utc(event.expires_at),
        "actor_user_id": (
            int(event.actor_user_id) if event.actor_user_id is not None else None
        ),
        "actor_username": event.actor_username or resolved_actor_username,
        "created_at": _format_utc(event.created_at)
        or datetime.now(timezone.utc).isoformat(),
    }


class ModerationRepository:
    """Persist and query player moderation events (ban, unban, kick, warn)."""

    async def record_event(
        self,
        session: AsyncSession,
        *,
        action: str,
        player_name: str,
        xuid: str | None = None,
        player_id: int | None = None,
        server_name: str | None = None,
        reason: str | None = None,
        expires_at: datetime | None = None,
        actor_user_id: int | None = None,
        actor_username: str | None = None,
    ) -> dict[str, Any]:
        """Insert a moderation event, auto-resolving ``player_id`` when omitted."""
        clean_xuid = xuid.strip() if isinstance(xuid, str) and xuid.strip() else None
        clean_name = player_name.strip() or (clean_xuid or "unknown")
        resolved_player_id = player_id

        if resolved_player_id is None:
            if clean_xuid is not None:
                res = await session.execute(
                    select(Player.id).where(Player.xuid == clean_xuid)
                )
                row_id = res.scalar_one_or_none()
                if row_id is not None:
                    resolved_player_id = int(row_id)
            if resolved_player_id is None and clean_name:
                res = await session.execute(
                    select(Player.id).where(
                        func.lower(Player.player_name) == clean_name.lower()
                    )
                )
                row_id = res.scalar_one_or_none()
                if row_id is not None:
                    resolved_player_id = int(row_id)

        resolved_actor = (
            actor_username.strip()
            if isinstance(actor_username, str) and actor_username.strip()
            else None
        )
        if resolved_actor is None and actor_user_id is not None:
            user_res = await session.execute(
                select(User.username).where(User.id == actor_user_id)
            )
            uname = user_res.scalar_one_or_none()
            if uname:
                resolved_actor = str(uname)

        event = PlayerModerationEvent(
            player_id=resolved_player_id,
            xuid=clean_xuid,
            player_name=clean_name,
            server_name=server_name,
            action=action,
            reason=(
                reason.strip() if isinstance(reason, str) and reason.strip() else None
            ),
            expires_at=_normalize_utc(expires_at),
            actor_user_id=actor_user_id,
            actor_username=resolved_actor,
            created_at=datetime.now(timezone.utc),
        )
        session.add(event)
        await session.flush()
        return _serialize_event(event, resolved_actor_username=resolved_actor)

    async def get_player_events(
        self,
        session: AsyncSession,
        player_id: int,
        *,
        action: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[dict[str, Any]]]:
        """Return ``(total, events)`` for one player, matching by ``player_id`` or XUID."""
        player_res = await session.execute(
            select(Player.id, Player.xuid).where(Player.id == player_id)
        )
        player_row = player_res.first()
        if player_row is None:
            raise ResourceNotFoundError(f"Player with ID '{player_id}' not found.")

        player_xuid = str(player_row.xuid) if player_row.xuid else None
        if player_xuid:
            identity_cond = or_(
                PlayerModerationEvent.player_id == player_id,
                PlayerModerationEvent.xuid == player_xuid,
            )
        else:
            identity_cond = PlayerModerationEvent.player_id == player_id

        conditions = [identity_cond]
        if action is not None:
            conditions.append(PlayerModerationEvent.action == action)

        total = int(
            (
                await session.scalar(
                    select(func.count())
                    .select_from(PlayerModerationEvent)
                    .where(*conditions)
                )
            )
            or 0
        )

        rows_res = await session.execute(
            select(PlayerModerationEvent, User.username)
            .outerjoin(User, PlayerModerationEvent.actor_user_id == User.id)
            .where(*conditions)
            .order_by(
                PlayerModerationEvent.created_at.desc(),
                PlayerModerationEvent.id.desc(),
            )
            .offset(max(0, int(offset)))
            .limit(max(1, int(limit)))
        )
        events = [
            _serialize_event(event, resolved_actor_username=username)
            for event, username in rows_res.all()
        ]
        return total, events
