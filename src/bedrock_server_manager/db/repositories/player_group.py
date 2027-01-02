"""Repository for managing PlayerGroup and PlayerGroupMember database entities."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...error import OperationConflictError, ResourceNotFoundError, UserInputError
from ...state.updates import UNSET, Unset
from ..models import Player, PlayerGroup, PlayerGroupMember


def _format_utc(value: Optional[datetime]) -> str:
    if value is None:
        return datetime.now(timezone.utc).isoformat()
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def _serialize_group(group: PlayerGroup, *, member_ids: list[int]) -> dict[str, Any]:
    return {
        "id": int(group.id),
        "name": str(group.name),
        "color": group.color,
        "description": group.description,
        "is_public": bool(group.is_public),
        "created_at": _format_utc(group.created_at),
        "member_count": len(member_ids),
        "member_ids": member_ids,
    }


class PlayerGroupRepository:
    """Handle database persistence for managed player groups and memberships."""

    async def list_groups(self, session: AsyncSession) -> list[dict[str, Any]]:
        """Return all player groups ordered by name with their member player IDs."""
        groups_res = await session.execute(
            select(PlayerGroup).order_by(func.lower(PlayerGroup.name).asc())
        )
        groups = list(groups_res.scalars().all())
        if not groups:
            return []

        members_res = await session.execute(
            select(PlayerGroupMember.group_id, PlayerGroupMember.player_id).order_by(
                PlayerGroupMember.player_id.asc()
            )
        )
        members_by_group: dict[int, list[int]] = {}
        for gid, pid in members_res.all():
            members_by_group.setdefault(int(gid), []).append(int(pid))

        return [
            _serialize_group(g, member_ids=members_by_group.get(int(g.id), []))
            for g in groups
        ]

    async def get_group(self, session: AsyncSession, group_id: int) -> dict[str, Any]:
        """Return a single player group with member IDs."""
        res = await session.execute(
            select(PlayerGroup).where(PlayerGroup.id == group_id)
        )
        group = res.scalar_one_or_none()
        if group is None:
            raise ResourceNotFoundError(f"Player group with ID '{group_id}' not found.")
        mem_res = await session.execute(
            select(PlayerGroupMember.player_id)
            .where(PlayerGroupMember.group_id == group_id)
            .order_by(PlayerGroupMember.player_id.asc())
        )
        member_ids = [int(pid) for pid in mem_res.scalars().all()]
        return _serialize_group(group, member_ids=member_ids)

    async def get_group_members_records(
        self, session: AsyncSession, group_id: int
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Return ``(group_dict, member_player_dicts)`` for bulk operations."""
        group_dict = await self.get_group(session, group_id)
        mem_res = await session.execute(
            select(Player)
            .join(PlayerGroupMember, PlayerGroupMember.player_id == Player.id)
            .where(PlayerGroupMember.group_id == group_id)
            .order_by(Player.id.asc())
        )
        players = [
            {
                "id": int(p.id),
                "name": str(p.player_name or ""),
                "xuid": str(p.xuid) if p.xuid is not None else None,
                "alias": p.alias,
            }
            for p in mem_res.scalars().all()
        ]
        return group_dict, players

    async def create_group(
        self,
        session: AsyncSession,
        *,
        name: str,
        color: str | None = None,
        description: str | None = None,
        is_public: bool = False,
        player_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Create a new player group with optional initial members."""
        clean_name = name.strip()
        if not clean_name:
            raise UserInputError("Group name cannot be empty.")

        conflict = await session.execute(
            select(PlayerGroup).where(
                func.lower(PlayerGroup.name) == clean_name.lower()
            )
        )
        if conflict.scalar_one_or_none() is not None:
            raise OperationConflictError(f"Player group '{clean_name}' already exists.")

        clean_color = (
            color.strip() if isinstance(color, str) and color.strip() else None
        )
        clean_desc = (
            description.strip()
            if isinstance(description, str) and description.strip()
            else None
        )
        now = datetime.now(timezone.utc)
        group = PlayerGroup(
            name=clean_name,
            color=clean_color,
            description=clean_desc,
            is_public=bool(is_public),
            created_at=now,
        )
        session.add(group)
        await session.flush()

        member_ids: list[int] = []
        if player_ids:
            unique_ids = sorted(set(int(pid) for pid in player_ids))
            existing_res = await session.execute(
                select(Player.id).where(Player.id.in_(unique_ids))
            )
            found_ids = sorted(int(pid) for pid in existing_res.scalars().all())
            missing = sorted(set(unique_ids) - set(found_ids))
            if missing:
                raise ResourceNotFoundError(
                    f"Player ID(s) not found: {', '.join(str(m) for m in missing)}"
                )
            for pid in found_ids:
                session.add(
                    PlayerGroupMember(group_id=group.id, player_id=pid, added_at=now)
                )
            member_ids = found_ids
            await session.flush()

        return _serialize_group(group, member_ids=member_ids)

    async def update_group(
        self,
        session: AsyncSession,
        group_id: int,
        *,
        name: str | Unset = UNSET,
        color: str | None | Unset = UNSET,
        description: str | None | Unset = UNSET,
        is_public: bool | Unset = UNSET,
    ) -> dict[str, Any]:
        """Update a player group's name, color, description, and/or visibility."""
        res = await session.execute(
            select(PlayerGroup).where(PlayerGroup.id == group_id)
        )
        group = res.scalar_one_or_none()
        if group is None:
            raise ResourceNotFoundError(f"Player group with ID '{group_id}' not found.")

        if name is not UNSET:
            clean_name = name.strip()
            if not clean_name:
                raise UserInputError("Group name cannot be empty.")
            conflict = await session.execute(
                select(PlayerGroup).where(
                    func.lower(PlayerGroup.name) == clean_name.lower(),
                    PlayerGroup.id != group.id,
                )
            )
            if conflict.scalar_one_or_none() is not None:
                raise OperationConflictError(
                    f"Player group '{clean_name}' already exists."
                )
            group.name = clean_name
        if color is not UNSET:
            group.color = (
                color.strip() if isinstance(color, str) and color.strip() else None
            )
        if description is not UNSET:
            group.description = (
                description.strip()
                if isinstance(description, str) and description.strip()
                else None
            )
        if is_public is not UNSET:
            group.is_public = bool(is_public)

        mem_res = await session.execute(
            select(PlayerGroupMember.player_id)
            .where(PlayerGroupMember.group_id == group_id)
            .order_by(PlayerGroupMember.player_id.asc())
        )
        member_ids = [int(pid) for pid in mem_res.scalars().all()]
        return _serialize_group(group, member_ids=member_ids)

    async def delete_group(
        self, session: AsyncSession, group_id: int
    ) -> dict[str, Any]:
        """Delete a player group by ID and return its snapshot before deletion."""
        snapshot = await self.get_group(session, group_id)
        res = await session.execute(
            select(PlayerGroup).where(PlayerGroup.id == group_id)
        )
        group = res.scalar_one_or_none()
        if group is not None:
            await session.delete(group)
        return snapshot

    async def set_members(
        self,
        session: AsyncSession,
        group_id: int,
        *,
        player_ids: list[int] | None = None,
        add_player_ids: list[int] | None = None,
        remove_player_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Replace, add, or remove members on a player group."""
        res = await session.execute(
            select(PlayerGroup).where(PlayerGroup.id == group_id)
        )
        group = res.scalar_one_or_none()
        if group is None:
            raise ResourceNotFoundError(f"Player group with ID '{group_id}' not found.")

        mem_res = await session.execute(
            select(PlayerGroupMember.player_id).where(
                PlayerGroupMember.group_id == group_id
            )
        )
        current_ids = {int(pid) for pid in mem_res.scalars().all()}

        if player_ids is not None:
            target_ids = {int(pid) for pid in player_ids}
        else:
            target_ids = set(current_ids)
            if add_player_ids:
                target_ids.update(int(pid) for pid in add_player_ids)
            if remove_player_ids:
                target_ids.difference_update(int(pid) for pid in remove_player_ids)

        to_add = sorted(target_ids - current_ids)
        to_remove = sorted(current_ids - target_ids)

        if to_add:
            existing_res = await session.execute(
                select(Player.id).where(Player.id.in_(to_add))
            )
            found_ids = {int(pid) for pid in existing_res.scalars().all()}
            missing = sorted(set(to_add) - found_ids)
            if missing:
                raise ResourceNotFoundError(
                    f"Player ID(s) not found: {', '.join(str(m) for m in missing)}"
                )
            now = datetime.now(timezone.utc)
            for pid in to_add:
                session.add(
                    PlayerGroupMember(group_id=group_id, player_id=pid, added_at=now)
                )

        if to_remove:
            await session.execute(
                delete(PlayerGroupMember).where(
                    PlayerGroupMember.group_id == group_id,
                    PlayerGroupMember.player_id.in_(to_remove),
                )
            )

        await session.flush()
        return _serialize_group(group, member_ids=sorted(target_ids))

    async def get_groups_by_player_ids(
        self, session: AsyncSession, player_ids: list[int] | None = None
    ) -> dict[int, list[dict[str, Any]]]:
        """Return ``{player_id: [{"id", "name", "color", "is_public"}]}`` for enriching player records."""
        stmt = select(
            PlayerGroupMember.player_id,
            PlayerGroup.id,
            PlayerGroup.name,
            PlayerGroup.color,
            PlayerGroup.is_public,
        ).join(PlayerGroup, PlayerGroup.id == PlayerGroupMember.group_id)
        if player_ids is not None:
            if not player_ids:
                return {}
            stmt = stmt.where(PlayerGroupMember.player_id.in_(player_ids))
        stmt = stmt.order_by(func.lower(PlayerGroup.name).asc())
        res = await session.execute(stmt)
        mapping: dict[int, list[dict[str, Any]]] = {}
        for pid, gid, gname, gcolor, gpublic in res.all():
            mapping.setdefault(int(pid), []).append(
                {
                    "id": int(gid),
                    "name": str(gname),
                    "color": gcolor,
                    "is_public": bool(gpublic),
                }
            )
        return mapping
