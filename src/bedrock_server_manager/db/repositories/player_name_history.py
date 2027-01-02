"""Repository for DB-backed player gamertag rename history."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Player, PlayerNameHistory


def _normalize_utc(value: datetime | str | None) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _format_utc(value: datetime | None) -> str:
    dt = _normalize_utc(value)
    return dt.isoformat()


class PlayerNameHistoryRepository:
    """Persist, query, search, and prune player gamertag history in SQL."""

    async def record_renames(
        self,
        session: AsyncSession,
        renames: Sequence[dict[str, Any]],
        *,
        source: str = "observed",
    ) -> int:
        """Record one or more player rename events in ``player_name_history``."""
        if not renames:
            return 0
        recorded = 0
        for item in renames:
            old_name = str(item.get("old_name") or item.get("name") or "").strip()
            new_name = str(
                item.get("new_name") or item.get("replaced_by") or ""
            ).strip()
            if not old_name or not new_name or old_name == new_name:
                continue
            xuid_raw = item.get("xuid")
            xuid = (
                str(xuid_raw).strip()
                if isinstance(xuid_raw, str) and xuid_raw.strip()
                else None
            )
            player_id = item.get("player_id")
            if player_id is None and xuid:
                res = await session.execute(
                    select(Player.id).where(Player.xuid == xuid)
                )
                player_id = res.scalar_one_or_none()
            if player_id is None:
                res = await session.execute(
                    select(Player.id).where(
                        func.lower(Player.player_name) == new_name.lower()
                    )
                )
                player_id = res.scalar_one_or_none()
            if player_id is None:
                continue

            changed_at = _normalize_utc(item.get("changed_at"))
            entry_source = str(item.get("source") or source or "observed")[:20]
            session.add(
                PlayerNameHistory(
                    player_id=int(player_id),
                    xuid=xuid,
                    old_name=old_name,
                    new_name=new_name,
                    changed_at=changed_at,
                    source=entry_source,
                )
            )
            recorded += 1
        if recorded:
            await session.flush()
        return recorded

    async def get_history(
        self,
        session: AsyncSession,
        *,
        player_id: int | None = None,
        xuid: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, str]]:
        """Return newest-first gamertag history entries for a player."""
        conditions = []
        if player_id is not None and xuid:
            conditions.append(
                or_(
                    PlayerNameHistory.player_id == player_id,
                    PlayerNameHistory.xuid == xuid,
                )
            )
        elif player_id is not None:
            conditions.append(PlayerNameHistory.player_id == player_id)
        elif xuid:
            conditions.append(PlayerNameHistory.xuid == xuid)
        else:
            return []

        res = await session.execute(
            select(PlayerNameHistory)
            .where(*conditions)
            .order_by(PlayerNameHistory.changed_at.desc(), PlayerNameHistory.id.desc())
            .limit(max(1, int(limit)))
        )
        return [
            {
                "name": str(row.old_name),
                "replaced_by": str(row.new_name),
                "changed_at": _format_utc(row.changed_at),
            }
            for row in res.scalars().all()
        ]

    async def find_player_ids_matching_past_name(
        self, session: AsyncSession, query: str
    ) -> set[int]:
        """Return player IDs whose past gamertags contain ``query`` (case-insensitive)."""
        clean = query.strip().lower()
        if not clean:
            return set()
        pattern = f"%{clean}%"
        res = await session.execute(
            select(PlayerNameHistory.player_id)
            .where(func.lower(PlayerNameHistory.old_name).like(pattern))
            .distinct()
        )
        return {int(pid) for pid in res.scalars().all() if pid is not None}

    async def prune_history(
        self,
        session: AsyncSession,
        *,
        max_age_days: int = 0,
        max_entries: int = 50,
        dry_run: bool = False,
    ) -> int:
        """Prune name history entries older than ``max_age_days`` or beyond ``max_entries`` per player."""
        ids_to_delete: set[int] = set()
        if max_age_days > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(days=int(max_age_days))
            old_res = await session.execute(
                select(PlayerNameHistory.id).where(
                    PlayerNameHistory.changed_at < cutoff
                )
            )
            ids_to_delete.update(int(i) for i in old_res.scalars().all())

        if max_entries > 0:
            all_res = await session.execute(
                select(PlayerNameHistory.id, PlayerNameHistory.player_id).order_by(
                    PlayerNameHistory.player_id.asc(),
                    PlayerNameHistory.changed_at.desc(),
                    PlayerNameHistory.id.desc(),
                )
            )
            counts: dict[int, int] = {}
            for row_id, pid in all_res.all():
                if int(row_id) in ids_to_delete:
                    continue
                cnt = counts.get(int(pid), 0) + 1
                counts[int(pid)] = cnt
                if cnt > max_entries:
                    ids_to_delete.add(int(row_id))

        if not dry_run and ids_to_delete:
            await session.execute(
                delete(PlayerNameHistory).where(PlayerNameHistory.id.in_(ids_to_delete))
            )
        return len(ids_to_delete)
