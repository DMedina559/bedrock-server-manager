"""Repository for recording and querying player moderation history."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...error import ResourceNotFoundError, UserInputError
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
        "status": str(event.status or "active"),
        "resolution_note": event.resolution_note,
        "resolved_by": event.resolved_by,
        "resolved_at": _format_utc(event.resolved_at),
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
            status="active",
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

    async def update_event_status(
        self,
        session: AsyncSession,
        player_id: int,
        event_id: int,
        *,
        status: str,
        resolution_note: str | None = None,
        resolved_by: str | None = None,
        resolved_by_user_id: int | None = None,
    ) -> dict[str, Any]:
        """Update the resolution status (``active``, ``disputed``, ``voided``) of a moderation event."""
        resolvable_actions = {"warn", "ban", "kick"}
        transition_action = {
            "disputed": "dispute",
            "voided": "void",
            "active": "restore",
        }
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

        res = await session.execute(
            select(PlayerModerationEvent, User.username)
            .outerjoin(User, PlayerModerationEvent.actor_user_id == User.id)
            .where(PlayerModerationEvent.id == event_id, identity_cond)
        )
        row = res.first()
        if row is None:
            raise ResourceNotFoundError(
                f"Moderation event '{event_id}' not found for player '{player_id}'."
            )
        event, actor_username = row
        if str(event.action) not in resolvable_actions:
            raise UserInputError(
                f"Moderation event #{event_id} ('{event.action}') is an audit log entry and cannot be modified."
            )
        current_status = str(event.status or "active")
        if current_status == "voided":
            raise UserInputError(
                f"Moderation event #{event_id} is permanently voided and cannot be restored or modified."
            )
        if current_status == status:
            raise UserInputError(f"Moderation event #{event_id} is already '{status}'.")
        clean_note = (
            resolution_note.strip()
            if isinstance(resolution_note, str) and resolution_note.strip()
            else None
        )
        clean_resolver = (
            resolved_by.strip()
            if isinstance(resolved_by, str) and resolved_by.strip()
            else None
        )
        now = datetime.now(timezone.utc)
        event.status = status
        if status == "active":
            event.resolution_note = clean_note
            event.resolved_by = clean_resolver if clean_note is not None else None
            event.resolved_at = now if clean_note is not None else None
        else:
            event.resolution_note = clean_note
            event.resolved_by = clean_resolver
            event.resolved_at = now

        audit_action = transition_action.get(status)
        if audit_action is not None:
            audit_reason = (
                f"Event #{event.id}: {clean_note}"
                if clean_note
                else f"Event #{event.id} marked as {status}"
            )
            session.add(
                PlayerModerationEvent(
                    player_id=event.player_id,
                    xuid=event.xuid,
                    player_name=event.player_name,
                    server_name=event.server_name,
                    action=audit_action,
                    reason=audit_reason[:500],
                    actor_user_id=resolved_by_user_id,
                    actor_username=clean_resolver,
                    status="active",
                    created_at=now,
                )
            )
        await session.flush()
        return _serialize_event(event, resolved_actor_username=actor_username)

    async def get_active_warning_counts(
        self,
        session: AsyncSession,
        player_ids: list[int] | None = None,
    ) -> dict[int, int]:
        """Return ``{player_id: count}`` for active warnings across players."""
        query = (
            select(PlayerModerationEvent.player_id, func.count())
            .where(
                PlayerModerationEvent.action == "warn",
                PlayerModerationEvent.status == "active",
                PlayerModerationEvent.player_id.is_not(None),
            )
            .group_by(PlayerModerationEvent.player_id)
        )
        if player_ids is not None:
            if not player_ids:
                return {}
            query = query.where(PlayerModerationEvent.player_id.in_(player_ids))
        res = await session.execute(query)
        return {int(pid): int(cnt) for pid, cnt in res.all() if pid is not None}

    async def prune_events(
        self,
        session: AsyncSession,
        *,
        older_than_days: int,
        voided_only: bool = False,
        dry_run: bool = False,
    ) -> int:
        """Count or delete moderation events older than ``older_than_days``."""
        if int(older_than_days) < 0:
            raise UserInputError("older_than_days must be >= 0.")
        conditions = []
        if int(older_than_days) > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(days=int(older_than_days))
            conditions.append(PlayerModerationEvent.created_at < cutoff)
        if voided_only:
            conditions.append(PlayerModerationEvent.status == "voided")
        if not conditions:
            raise UserInputError(
                "Specify older_than_days > 0 or voided_only=True to prune moderation events."
            )
        count = int(
            (
                await session.scalar(
                    select(func.count())
                    .select_from(PlayerModerationEvent)
                    .where(*conditions)
                )
            )
            or 0
        )
        if not dry_run and count > 0:
            await session.execute(delete(PlayerModerationEvent).where(*conditions))
        return count
