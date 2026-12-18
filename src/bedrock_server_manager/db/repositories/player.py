"""
Repository for managing Player database entity operations.
"""

from typing import Dict, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...error import UserInputError
from ..models import Player


class PlayerRepository:
    """Handle database persistence for Minecraft players."""

    async def get_all_players(self, session: AsyncSession) -> List[Dict[str, str]]:
        """Return all known players as a list of dicts with 'name' and 'xuid' keys."""
        result = await session.execute(select(Player))
        players = result.scalars().all()
        return [{"name": str(p.player_name), "xuid": str(p.xuid)} for p in players]

    async def save_players(
        self, session: AsyncSession, players_data: List[Dict[str, str]]
    ) -> int:
        """Save or updates player records in the database."""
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
            return 0

        existing_result = await session.execute(
            select(Player).where(Player.xuid.in_(list(deduped.keys())))
        )
        existing_by_xuid = {
            str(p.xuid): p for p in existing_result.scalars().all() if p.xuid
        }

        updated_count = 0
        added_count = 0
        for xuid, player_name in deduped.items():
            player = existing_by_xuid.get(xuid)
            if player is not None:
                if player.player_name != player_name:
                    player.player_name = player_name
                    updated_count += 1
            else:
                player = Player(player_name=player_name, xuid=xuid)
                session.add(player)
                existing_by_xuid[xuid] = player
                added_count += 1

        return added_count + updated_count
