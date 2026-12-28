"""
Repository for managing Server database entity persistence.
"""

from datetime import datetime, timezone
from typing import List, Optional, cast

from pydantic import JsonValue
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from ...state.models import ServerConfigState, json_equal
from ..models import Server, ServerAccessGrant, ServerBan


def _format_utc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def _parse_utc(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class ServerRepository:
    """Handle database persistence for server configurations."""

    async def get_all_servers(self, session: AsyncSession) -> List[ServerConfigState]:
        """Return all servers from the database as ServerConfigState models."""
        result = await session.execute(select(Server))
        servers = []
        for s in result.scalars().all():
            s_name = str(s.server_name)
            custom_dict: dict[str, JsonValue] = (
                dict(s.custom) if isinstance(s.custom, dict) else {}
            )
            cfg = ServerConfigState(
                server_name=s_name,
                installed_version=str(s.installed_version or "UNKNOWN"),
                status=str(s.status or "UNKNOWN"),
                autoupdate=bool(s.autoupdate),
                autostart=bool(s.autostart),
                target_version=str(s.target_version or "UNKNOWN"),
                custom=custom_dict,
                last_player_activity_at=_format_utc(s.last_player_activity_at),
            )
            servers.append(cfg)
        return servers

    async def get_server_by_name(
        self, session: AsyncSession, server_name: str
    ) -> Optional[Server]:
        """Return a Server SQLAlchemy model record by server_name."""
        result = await session.execute(
            select(Server).filter(Server.server_name == server_name)
        )
        return cast(Optional[Server], result.scalar_one_or_none())

    async def save_server(self, session: AsyncSession, cfg: ServerConfigState) -> None:
        """Persists or updates a single ServerConfigState record."""
        server_record = await self.get_server_by_name(session, cfg.server_name)
        if server_record:
            server_record.installed_version = cfg.installed_version
            server_record.status = cfg.status
            server_record.autoupdate = cfg.autoupdate
            server_record.autostart = cfg.autostart
            server_record.target_version = cfg.target_version
            if not json_equal(server_record.custom, cfg.custom):
                server_record.custom = cfg.custom
                flag_modified(server_record, "custom")
            if cfg.last_player_activity_at is not None:
                parsed_activity = _parse_utc(cfg.last_player_activity_at)
                existing_activity = (
                    server_record.last_player_activity_at.replace(tzinfo=timezone.utc)
                    if server_record.last_player_activity_at
                    and server_record.last_player_activity_at.tzinfo is None
                    else server_record.last_player_activity_at
                )
                if existing_activity is None or (
                    parsed_activity is not None and parsed_activity >= existing_activity
                ):
                    server_record.last_player_activity_at = parsed_activity
        else:
            server_record = Server(
                server_name=cfg.server_name,
                installed_version=cfg.installed_version,
                status=cfg.status,
                autoupdate=cfg.autoupdate,
                autostart=cfg.autostart,
                target_version=cfg.target_version,
                custom=cfg.custom,
                last_player_activity_at=_parse_utc(cfg.last_player_activity_at),
            )
            session.add(server_record)

    async def record_player_activity(
        self,
        session: AsyncSession,
        server_name: str,
        timestamp: datetime,
    ) -> str | None:
        """Persist a newer ``last_player_activity_at`` timestamp for an existing server."""
        server_record = await self.get_server_by_name(session, server_name)
        if server_record is None:
            return None
        normalized = (
            timestamp.replace(tzinfo=timezone.utc)
            if timestamp.tzinfo is None
            else timestamp.astimezone(timezone.utc)
        )
        existing = server_record.last_player_activity_at
        if existing is not None and existing.tzinfo is None:
            existing = existing.replace(tzinfo=timezone.utc)
        if existing is None or normalized >= existing:
            server_record.last_player_activity_at = normalized
            return normalized.isoformat()
        return str(existing.astimezone(timezone.utc).isoformat())

    async def delete_server(self, session: AsyncSession, server_name: str) -> bool:
        """Delete a server record and its associated bans and access grants from the database."""

        db_server = await self.get_server_by_name(session, server_name)
        if db_server:
            await session.execute(
                delete(ServerBan).filter(ServerBan.server_id == db_server.id)
            )
            if db_server.access_id:
                await session.execute(
                    delete(ServerAccessGrant).where(
                        ServerAccessGrant.server_id == db_server.access_id
                    )
                )
            await session.delete(db_server)
            return True
        return False
