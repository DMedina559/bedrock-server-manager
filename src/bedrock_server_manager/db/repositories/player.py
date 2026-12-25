"""
Repository for managing Player database entity operations.
"""

from typing import Dict, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...error import OperationConflictError, ResourceNotFoundError, UserInputError
from ..models import Player


class PlayerRepository:
    """Handle database persistence for Minecraft players."""

    async def get_all_players(self, session: AsyncSession) -> List[Dict[str, str]]:
        """Return all known players as a list of dicts with 'name' and 'xuid' keys."""
        result = await session.execute(select(Player))
        players = result.scalars().all()
        return [{"name": str(p.player_name), "xuid": str(p.xuid)} for p in players]

    async def save_players_detailed(
        self, session: AsyncSession, players_data: List[Dict[str, str]]
    ) -> tuple[List[str], List[str], Dict[str, str]]:
        """Save or update player records and return ``(applied, skipped, conflicts)``."""
        if not isinstance(players_data, list):
            raise UserInputError("players_data must be a list.")

        deduped: Dict[str, str] = {}
        for p_data in players_data:
            if not (
                isinstance(p_data, dict)
                and "name" in p_data
                and "xuid" in p_data
                and isinstance(p_data["name"], str)
                and p_data["name"]
                and isinstance(p_data["xuid"], str)
                and p_data["xuid"]
            ):
                raise UserInputError(f"Invalid player entry format: {p_data}")
            deduped[p_data["xuid"]] = p_data["name"]

        if not deduped:
            return [], [], {}

        existing_xuid_result = await session.execute(
            select(Player).where(Player.xuid.in_(list(deduped.keys())))
        )
        existing_by_xuid = {
            str(p.xuid): p for p in existing_xuid_result.scalars().all() if p.xuid
        }

        existing_name_result = await session.execute(
            select(Player).where(Player.player_name.in_(list(deduped.values())))
        )
        existing_by_name = {
            str(p.player_name): p
            for p in existing_name_result.scalars().all()
            if p.player_name
        }

        applied: List[str] = []
        skipped: List[str] = []
        conflicts: Dict[str, str] = {}
        for xuid, player_name in deduped.items():
            player = existing_by_xuid.get(xuid)
            name_owner = existing_by_name.get(player_name)
            if name_owner is not None and name_owner is not player:
                conflicts[xuid] = (
                    f"Gamertag '{player_name}' is already assigned to XUID "
                    f"'{name_owner.xuid}'."
                )
                continue
            if player is not None:
                if player.player_name != player_name:
                    old_name = player.player_name
                    if old_name and existing_by_name.get(old_name) is player:
                        existing_by_name.pop(old_name, None)
                    player.player_name = player_name
                    existing_by_name[player_name] = player
                    applied.append(xuid)
                else:
                    skipped.append(xuid)
            else:
                player = Player(player_name=player_name, xuid=xuid)
                session.add(player)
                existing_by_xuid[xuid] = player
                existing_by_name[player_name] = player
                applied.append(xuid)

        return applied, skipped, conflicts

    async def save_players(
        self, session: AsyncSession, players_data: List[Dict[str, str]]
    ) -> int:
        """Save or updates player records in the database."""
        applied, _, _ = await self.save_players_detailed(session, players_data)
        return len(applied)

    async def update_player(
        self,
        session: AsyncSession,
        current_xuid: str,
        *,
        name: str,
        xuid: str,
    ) -> Dict[str, str]:
        """Update an existing player's gamertag and/or XUID.

        :raises ResourceNotFoundError: If no player matches ``current_xuid``.
        :raises OperationConflictError: If ``name`` or ``xuid`` belongs to another player.
        """
        result = await session.execute(
            select(Player).where(Player.xuid == current_xuid)
        )
        player = result.scalar_one_or_none()
        if player is None:
            raise ResourceNotFoundError(f"Player with XUID '{current_xuid}' not found.")

        if xuid != current_xuid:
            xuid_conflict = await session.execute(
                select(Player).where(Player.xuid == xuid, Player.id != player.id)
            )
            if xuid_conflict.scalar_one_or_none() is not None:
                raise OperationConflictError(
                    f"XUID '{xuid}' is already assigned to another player."
                )

        name_conflict = await session.execute(
            select(Player).where(Player.player_name == name, Player.id != player.id)
        )
        if name_conflict.scalar_one_or_none() is not None:
            raise OperationConflictError(
                f"Gamertag '{name}' is already assigned to another player."
            )

        player.player_name = name
        player.xuid = xuid
        return {"name": name, "xuid": xuid}

    async def remove_players(
        self, session: AsyncSession, xuids: List[str]
    ) -> tuple[List[str], List[str]]:
        """Delete players matching ``xuids`` and return ``(applied, skipped)``."""
        if not xuids:
            return [], []

        existing_result = await session.execute(
            select(Player).where(Player.xuid.in_(xuids))
        )
        existing_by_xuid = {
            str(p.xuid): p for p in existing_result.scalars().all() if p.xuid
        }

        applied: List[str] = []
        skipped: List[str] = []
        for xuid in xuids:
            player = existing_by_xuid.get(xuid)
            if player is not None:
                await session.delete(player)
                applied.append(xuid)
            else:
                skipped.append(xuid)

        return applied, skipped
