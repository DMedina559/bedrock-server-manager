"""Repository for managing per-server and global ServerBan database operations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...error import ResourceNotFoundError
from ...models.common import BanMutation
from ...state.models import BanItem
from ..models import Server, ServerBan, User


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


def _to_ban_item(
    ban: ServerBan,
    *,
    server_name: Optional[str],
    banned_by_username: Optional[str] = None,
) -> BanItem:
    return BanItem(
        id=int(ban.id),
        server_name=server_name,
        is_global=ban.server_id is None,
        player_name=str(ban.player_name or ""),
        xuid=str(ban.xuid or ""),
        reason=ban.reason,
        banned_at=_format_utc(ban.banned_at),
        expires_at=_format_utc(ban.expires_at),
        banned_by=banned_by_username,
        unban_schedule_id=ban.unban_schedule_id,
    )


class ServerBanRepository:
    """Handle database operations for per-server and global player bans."""

    async def add_or_update_ban(
        self,
        session: AsyncSession,
        server_name: str,
        player_name: str,
        xuid: str,
        reason: Optional[str] = None,
        *,
        expires_at: Optional[datetime] = None,
        banned_by_user_id: Optional[int] = None,
        unban_schedule_id: Optional[str] = None,
    ) -> BanMutation:
        """Adds or updates a server ban record in the given session."""
        result = await session.execute(
            select(Server).filter(Server.server_name == server_name)
        )
        server = result.scalar_one_or_none()
        if not server:
            raise ResourceNotFoundError(f"Server '{server_name}' not found.")

        ban_result = await session.execute(
            select(ServerBan).filter(
                ServerBan.server_id == server.id, ServerBan.xuid == xuid
            )
        )
        existing_ban = ban_result.scalar_one_or_none()
        norm_expires = _normalize_utc(expires_at)

        if existing_ban:
            existing_ban.player_name = player_name
            existing_ban.reason = reason
            existing_ban.expires_at = norm_expires
            if banned_by_user_id is not None:
                existing_ban.banned_by_user_id = banned_by_user_id
            existing_ban.unban_schedule_id = unban_schedule_id
            return BanMutation(
                outcome="updated",
                message=f"Ban updated for player '{player_name}'.",
            )

        new_ban = ServerBan(
            server_id=server.id,
            player_name=player_name,
            xuid=xuid,
            reason=reason,
            expires_at=norm_expires,
            banned_by_user_id=banned_by_user_id,
            unban_schedule_id=unban_schedule_id,
        )
        session.add(new_ban)
        return BanMutation(
            outcome="added",
            message=f"Player '{player_name}' banned successfully.",
        )

    async def remove_ban(
        self, session: AsyncSession, server_name: str, xuid: str
    ) -> BanMutation:
        """Remove a server ban record by XUID in the given session."""
        result = await session.execute(
            select(Server).filter(Server.server_name == server_name)
        )
        server = result.scalar_one_or_none()
        if not server:
            raise ResourceNotFoundError(f"Server '{server_name}' not found.")

        ban_result = await session.execute(
            select(ServerBan).filter(
                ServerBan.server_id == server.id, ServerBan.xuid == xuid
            )
        )
        ban = ban_result.scalar_one_or_none()

        if not ban:
            raise ResourceNotFoundError(
                f"Ban for '{xuid}' not found on '{server_name}'."
            )

        await session.delete(ban)
        return BanMutation(outcome="removed", message="Ban removed successfully.")

    async def add_or_update_bans_batch(
        self,
        session: AsyncSession,
        server_name: str,
        players: list[
            tuple[str, str, Optional[str]]
            | tuple[str, str, Optional[str], Optional[datetime], Optional[str]]
        ],
        *,
        banned_by_user_id: Optional[int] = None,
        removed_schedule_ids_out: Optional[list[str]] = None,
    ) -> tuple[list[str], list[str]]:
        """Add or update multiple server ban records and return ``(applied_xuids, skipped_xuids)``."""
        result = await session.execute(
            select(Server).filter(Server.server_name == server_name)
        )
        server = result.scalar_one_or_none()
        if not server:
            raise ResourceNotFoundError(f"Server '{server_name}' not found.")

        xuids = [entry[0] for entry in players]
        ban_result = await session.execute(
            select(ServerBan).filter(
                ServerBan.server_id == server.id, ServerBan.xuid.in_(xuids)
            )
        )
        existing_by_xuid = {ban.xuid: ban for ban in ban_result.scalars().all()}

        applied: list[str] = []
        skipped: list[str] = []
        for entry in players:
            if len(entry) == 3:
                xuid, player_name, reason = entry
                expires_at: Optional[datetime] = None
                schedule_id: Optional[str] = None
            else:
                xuid, player_name, reason, expires_at, schedule_id = entry
            norm_expires = _normalize_utc(expires_at)

            existing_ban = existing_by_xuid.get(xuid)
            if existing_ban is not None:
                prev_expires = _normalize_utc(existing_ban.expires_at)
                if (
                    existing_ban.player_name == player_name
                    and existing_ban.reason == reason
                    and prev_expires == norm_expires
                    and existing_ban.unban_schedule_id == schedule_id
                ):
                    skipped.append(xuid)
                else:
                    if (
                        removed_schedule_ids_out is not None
                        and existing_ban.unban_schedule_id
                        and existing_ban.unban_schedule_id != schedule_id
                    ):
                        removed_schedule_ids_out.append(existing_ban.unban_schedule_id)
                    existing_ban.player_name = player_name
                    existing_ban.reason = reason
                    existing_ban.expires_at = norm_expires
                    if banned_by_user_id is not None:
                        existing_ban.banned_by_user_id = banned_by_user_id
                    existing_ban.unban_schedule_id = schedule_id
                    applied.append(xuid)
            else:
                session.add(
                    ServerBan(
                        server_id=server.id,
                        player_name=player_name,
                        xuid=xuid,
                        reason=reason,
                        expires_at=norm_expires,
                        banned_by_user_id=banned_by_user_id,
                        unban_schedule_id=schedule_id,
                    )
                )
                applied.append(xuid)
        return applied, skipped

    async def remove_bans_batch(
        self,
        session: AsyncSession,
        server_name: str,
        xuids: list[str],
        *,
        removed_details_out: Optional[list[dict[str, Optional[str]]]] = None,
    ) -> tuple[list[str], list[str]]:
        """Remove multiple server ban records by XUID and return ``(applied_xuids, skipped_xuids)``."""
        result = await session.execute(
            select(Server).filter(Server.server_name == server_name)
        )
        server = result.scalar_one_or_none()
        if not server:
            raise ResourceNotFoundError(f"Server '{server_name}' not found.")

        ban_result = await session.execute(
            select(ServerBan).filter(
                ServerBan.server_id == server.id, ServerBan.xuid.in_(xuids)
            )
        )
        existing_by_xuid = {ban.xuid: ban for ban in ban_result.scalars().all()}

        applied: list[str] = []
        skipped: list[str] = []
        for xuid in xuids:
            ban = existing_by_xuid.get(xuid)
            if ban is None:
                skipped.append(xuid)
            else:
                if removed_details_out is not None:
                    removed_details_out.append(
                        {
                            "xuid": str(ban.xuid or xuid),
                            "player_name": str(ban.player_name or xuid),
                            "unban_schedule_id": ban.unban_schedule_id,
                        }
                    )
                await session.delete(ban)
                applied.append(xuid)
        return applied, skipped

    async def add_or_update_global_bans_batch(
        self,
        session: AsyncSession,
        players: list[
            tuple[str, str, Optional[str], Optional[datetime], Optional[str]]
        ],
        *,
        banned_by_user_id: Optional[int] = None,
        removed_schedule_ids_out: Optional[list[str]] = None,
    ) -> tuple[list[str], list[str]]:
        """Add or update multiple global ban records (``server_id IS NULL``)."""
        xuids = [entry[0] for entry in players]
        ban_result = await session.execute(
            select(ServerBan).where(
                ServerBan.server_id.is_(None), ServerBan.xuid.in_(xuids)
            )
        )
        existing_by_xuid = {
            str(ban.xuid): ban for ban in ban_result.scalars().all() if ban.xuid
        }

        applied: list[str] = []
        skipped: list[str] = []
        for xuid, player_name, reason, expires_at, schedule_id in players:
            norm_expires = _normalize_utc(expires_at)
            existing_ban = existing_by_xuid.get(xuid)
            if existing_ban is not None:
                prev_expires = _normalize_utc(existing_ban.expires_at)
                if (
                    existing_ban.player_name == player_name
                    and existing_ban.reason == reason
                    and prev_expires == norm_expires
                    and existing_ban.unban_schedule_id == schedule_id
                ):
                    skipped.append(xuid)
                else:
                    if (
                        removed_schedule_ids_out is not None
                        and existing_ban.unban_schedule_id
                        and existing_ban.unban_schedule_id != schedule_id
                    ):
                        removed_schedule_ids_out.append(existing_ban.unban_schedule_id)
                    existing_ban.player_name = player_name
                    existing_ban.reason = reason
                    existing_ban.expires_at = norm_expires
                    if banned_by_user_id is not None:
                        existing_ban.banned_by_user_id = banned_by_user_id
                    existing_ban.unban_schedule_id = schedule_id
                    applied.append(xuid)
            else:
                session.add(
                    ServerBan(
                        server_id=None,
                        player_name=player_name,
                        xuid=xuid,
                        reason=reason,
                        expires_at=norm_expires,
                        banned_by_user_id=banned_by_user_id,
                        unban_schedule_id=schedule_id,
                    )
                )
                applied.append(xuid)
        return applied, skipped

    async def remove_global_bans_batch(
        self,
        session: AsyncSession,
        xuids: list[str],
        *,
        removed_details_out: Optional[list[dict[str, Optional[str]]]] = None,
    ) -> tuple[list[str], list[str]]:
        """Remove multiple global ban records by XUID."""
        ban_result = await session.execute(
            select(ServerBan).where(
                ServerBan.server_id.is_(None), ServerBan.xuid.in_(xuids)
            )
        )
        existing_by_xuid = {
            str(ban.xuid): ban for ban in ban_result.scalars().all() if ban.xuid
        }

        applied: list[str] = []
        skipped: list[str] = []
        for xuid in xuids:
            ban = existing_by_xuid.get(xuid)
            if ban is None:
                skipped.append(xuid)
            else:
                if removed_details_out is not None:
                    removed_details_out.append(
                        {
                            "xuid": str(ban.xuid or xuid),
                            "player_name": str(ban.player_name or xuid),
                            "unban_schedule_id": ban.unban_schedule_id,
                        }
                    )
                await session.delete(ban)
                applied.append(xuid)
        return applied, skipped

    async def get_global_bans(
        self, session: AsyncSession, *, include_expired: bool = True
    ) -> list[BanItem]:
        """Return all global bans (``server_id IS NULL``)."""
        now = datetime.now(timezone.utc)
        stmt = (
            select(ServerBan, User.username)
            .outerjoin(User, ServerBan.banned_by_user_id == User.id)
            .where(ServerBan.server_id.is_(None))
            .order_by(ServerBan.banned_at.desc(), ServerBan.id.desc())
        )
        if not include_expired:
            stmt = stmt.where(
                or_(ServerBan.expires_at.is_(None), ServerBan.expires_at > now)
            )
        result = await session.execute(stmt)
        return [
            _to_ban_item(ban, server_name=None, banned_by_username=username)
            for ban, username in result.all()
        ]

    async def get_bans(
        self,
        session: AsyncSession,
        server_name: str,
        *,
        include_global: bool = False,
        include_expired: bool = True,
    ) -> list[BanItem]:
        """Return bans for a specific server (optionally including active global bans)."""
        result = await session.execute(
            select(Server).filter(Server.server_name == server_name)
        )
        server = result.scalar_one_or_none()
        if not server:
            raise ResourceNotFoundError(f"Server '{server_name}' not found.")

        now = datetime.now(timezone.utc)
        if include_global:
            scope_cond = or_(
                ServerBan.server_id == server.id, ServerBan.server_id.is_(None)
            )
        else:
            scope_cond = ServerBan.server_id == server.id

        stmt = (
            select(ServerBan, User.username)
            .outerjoin(User, ServerBan.banned_by_user_id == User.id)
            .where(scope_cond)
            .order_by(ServerBan.banned_at.desc(), ServerBan.id.desc())
        )
        if not include_expired:
            stmt = stmt.where(
                or_(ServerBan.expires_at.is_(None), ServerBan.expires_at > now)
            )
        ban_result = await session.execute(stmt)
        return [
            _to_ban_item(
                ban,
                server_name=server_name if ban.server_id is not None else None,
                banned_by_username=username,
            )
            for ban, username in ban_result.all()
        ]

    async def get_effective_bans(
        self, session: AsyncSession, server_name: str
    ) -> list[BanItem]:
        """Return non-expired per-server and global bans enforced on ``server_name``."""
        return await self.get_bans(
            session,
            server_name,
            include_global=True,
            include_expired=False,
        )
