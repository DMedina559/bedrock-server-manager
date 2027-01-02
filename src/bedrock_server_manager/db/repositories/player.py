"""Repository for managing Player database entity operations."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from pydantic import JsonValue
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from ...error import OperationConflictError, ResourceNotFoundError, UserInputError
from ...state.updates import UNSET, Unset
from ..models import (
    Player,
    PlayerGroupMember,
    PlayerModerationEvent,
    PlayerNameHistory,
    PlayerServerStats,
    PlayerSession,
    User,
)

MAX_PLAYER_CUSTOM_BYTES = 16 * 1024
MAX_RETAINED_SESSIONS_PER_PLAYER = 200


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


def _normalize_optional_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise UserInputError("Text field must be a string or null.")
    stripped = value.strip()
    return stripped or None


def _normalize_custom_dict(value: Any) -> dict[str, JsonValue]:
    if isinstance(value, dict):
        return deepcopy(value)
    return {}


def _serialize_player(
    player: Player, *, linked_username: str | None = None
) -> Dict[str, Any]:
    return {
        "id": int(player.id),
        "name": str(player.player_name or ""),
        "xuid": str(player.xuid) if player.xuid is not None else None,
        "alias": player.alias,
        "notes": player.notes,
        "user_id": int(player.user_id) if player.user_id is not None else None,
        "linked_username": linked_username,
        "first_seen_at": _format_utc(player.first_seen_at),
        "last_seen_at": _format_utc(player.last_seen_at),
        "last_server": player.last_server,
        "custom": _normalize_custom_dict(player.custom),
    }


def _validate_custom_key(key: str) -> list[str]:
    if not isinstance(key, str) or not key.strip():
        raise UserInputError("Custom key must be a non-empty string.")
    parts = [part.strip() for part in key.split(".")]
    if any(not part for part in parts):
        raise UserInputError(f"Invalid custom key path: '{key}'.")
    return parts


def _enforce_custom_size_limit(data: dict[str, JsonValue]) -> None:
    encoded = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_PLAYER_CUSTOM_BYTES:
        raise UserInputError(
            f"Player custom data exceeds the {MAX_PLAYER_CUSTOM_BYTES}-byte limit."
        )


def _merge_pending_into_verified(verified: Player, pending: Player) -> bool:
    """Preserve non-empty metadata from a pending row when merging into a verified row."""
    changed = False
    if not verified.alias and pending.alias:
        verified.alias = pending.alias
        changed = True
    if not verified.notes and pending.notes:
        verified.notes = pending.notes
        changed = True
    if verified.user_id is None and pending.user_id is not None:
        verified.user_id = pending.user_id
        changed = True
    if not verified.last_server and pending.last_server:
        verified.last_server = pending.last_server
        changed = True
    pending_first = _normalize_utc(pending.first_seen_at)
    verified_first = _normalize_utc(verified.first_seen_at)
    if pending_first is not None and (
        verified_first is None or pending_first < verified_first
    ):
        verified.first_seen_at = pending_first
        changed = True
    pending_last = _normalize_utc(pending.last_seen_at)
    verified_last = _normalize_utc(verified.last_seen_at)
    if pending_last is not None and (
        verified_last is None or pending_last > verified_last
    ):
        verified.last_seen_at = pending_last
        changed = True
    if isinstance(pending.custom, dict) and pending.custom:
        merged_custom = _normalize_custom_dict(verified.custom)
        custom_changed = False
        for key, value in pending.custom.items():
            if key not in merged_custom:
                merged_custom[key] = deepcopy(value)
                custom_changed = True
        if custom_changed:
            verified.custom = merged_custom
            flag_modified(verified, "custom")
            changed = True
    return changed


class PlayerRepository:
    """Handle database persistence for Minecraft players."""

    async def get_all_players(self, session: AsyncSession) -> List[Dict[str, Any]]:
        """Return all known and pending players with linked account usernames."""
        result = await session.execute(
            select(Player, User.username)
            .outerjoin(User, Player.user_id == User.id)
            .order_by(Player.id.asc())
        )
        return [
            _serialize_player(player, linked_username=username)
            for player, username in result.all()
        ]

    async def get_player_by_id(
        self, session: AsyncSession, player_id: int
    ) -> Dict[str, Any]:
        """Return a single player record by database ID.

        :raises ResourceNotFoundError: If no player matches ``player_id``.
        """
        result = await session.execute(
            select(Player, User.username)
            .outerjoin(User, Player.user_id == User.id)
            .where(Player.id == player_id)
        )
        row = result.one_or_none()
        if row is None:
            raise ResourceNotFoundError(f"Player with ID '{player_id}' not found.")
        player, username = row
        return _serialize_player(player, linked_username=username)

    async def get_aliases_for_players(
        self,
        session: AsyncSession,
        *,
        xuids: Iterable[str] = (),
        names: Iterable[str] = (),
    ) -> tuple[dict[str, str], dict[str, str]]:
        """Return ``(alias_by_xuid, alias_by_name_lower)`` for the requested identities."""
        clean_xuids = sorted({str(x).strip() for x in xuids if x and str(x).strip()})
        clean_names = sorted(
            {str(n).strip().lower() for n in names if n and str(n).strip()}
        )
        if not clean_xuids and not clean_names:
            return {}, {}

        conditions = []
        if clean_xuids:
            conditions.append(Player.xuid.in_(clean_xuids))
        if clean_names:
            conditions.append(func.lower(Player.player_name).in_(clean_names))

        query = select(Player.xuid, Player.player_name, Player.alias).where(
            Player.alias.is_not(None),
            Player.alias != "",
        )
        if len(conditions) == 1:
            query = query.where(conditions[0])
        else:
            query = query.where(conditions[0] | conditions[1])

        result = await session.execute(query)
        alias_by_xuid: dict[str, str] = {}
        alias_by_name: dict[str, str] = {}
        for xuid, player_name, alias in result.all():
            if not alias:
                continue
            if xuid:
                alias_by_xuid[str(xuid)] = str(alias)
            if player_name:
                alias_by_name[str(player_name).lower()] = str(alias)
        return alias_by_xuid, alias_by_name

    async def save_players_detailed(  # noqa: C901
        self,
        session: AsyncSession,
        players_data: Sequence[Mapping[str, Any]],
        *,
        renames_out: Optional[List[Dict[str, Any]]] = None,
    ) -> tuple[List[str], List[str], Dict[str, str]]:
        """Save, update, or reconcile player records and return ``(applied, skipped, conflicts)``."""
        if not isinstance(players_data, list):
            raise UserInputError("players_data must be a list.")

        normalized_entries: List[Dict[str, Any]] = []
        seen_keys: Dict[str, int] = {}
        for p_data in players_data:
            if not isinstance(p_data, Mapping):
                raise UserInputError(f"Invalid player entry format: {p_data}")
            raw_name = p_data.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise UserInputError(f"Invalid player entry format: {p_data}")
            name = raw_name.strip()

            raw_xuid = p_data.get("xuid")
            if raw_xuid is None or raw_xuid == "":
                xuid: Optional[str] = None
            elif isinstance(raw_xuid, str) and raw_xuid.strip():
                xuid = raw_xuid.strip()
            else:
                raise UserInputError(f"Invalid player entry format: {p_data}")

            entry: Dict[str, Any] = {
                "name": name,
                "xuid": xuid,
                "key": xuid or name,
                "has_alias": "alias" in p_data,
                "alias": (
                    _normalize_optional_text(p_data.get("alias"))
                    if "alias" in p_data
                    else None
                ),
                "has_notes": "notes" in p_data,
                "notes": (
                    _normalize_optional_text(p_data.get("notes"))
                    if "notes" in p_data
                    else None
                ),
                "server_name": _normalize_optional_text(p_data.get("server_name")),
                "seen_at": _normalize_utc(p_data.get("seen_at")),
                "backfill_server_only": bool(p_data.get("backfill_server_only", False)),
            }
            dedup_key = f"x:{xuid}" if xuid else f"n:{name.lower()}"
            if dedup_key in seen_keys:
                normalized_entries[seen_keys[dedup_key]] = entry
            else:
                seen_keys[dedup_key] = len(normalized_entries)
                normalized_entries.append(entry)

        if not normalized_entries:
            return [], [], {}

        xuids_to_load = [e["xuid"] for e in normalized_entries if e["xuid"]]
        names_lower_to_load = [e["name"].lower() for e in normalized_entries]

        existing_by_xuid: Dict[str, Player] = {}
        if xuids_to_load:
            existing_xuid_result = await session.execute(
                select(Player).where(Player.xuid.in_(xuids_to_load))
            )
            for p in existing_xuid_result.scalars().all():
                if p.xuid:
                    existing_by_xuid[str(p.xuid)] = p

        existing_by_name_lower: Dict[str, Player] = {}
        if names_lower_to_load:
            existing_name_result = await session.execute(
                select(Player).where(
                    func.lower(Player.player_name).in_(names_lower_to_load)
                )
            )
            for p in existing_name_result.scalars().all():
                if p.player_name:
                    existing_by_name_lower[str(p.player_name).lower()] = p
                if p.xuid and str(p.xuid) not in existing_by_xuid:
                    existing_by_xuid[str(p.xuid)] = p

        applied: List[str] = []
        skipped: List[str] = []
        conflicts: Dict[str, str] = {}

        def _apply_optional_fields(player: Player, entry: Dict[str, Any]) -> bool:
            changed = False
            if entry["has_alias"] and player.alias != entry["alias"]:
                player.alias = entry["alias"]
                changed = True
            if entry["has_notes"] and player.notes != entry["notes"]:
                player.notes = entry["notes"]
                changed = True
            seen_at: Optional[datetime] = entry["seen_at"]
            if seen_at is not None:
                existing_first = _normalize_utc(player.first_seen_at)
                if existing_first is None or seen_at < existing_first:
                    player.first_seen_at = seen_at
                    changed = True
                existing_last = _normalize_utc(player.last_seen_at)
                if existing_last is None or seen_at > existing_last:
                    player.last_seen_at = seen_at
                    changed = True
            server_name: Optional[str] = entry["server_name"]
            if server_name:
                if entry["backfill_server_only"]:
                    if not player.last_server:
                        player.last_server = server_name
                        changed = True
                elif player.last_server != server_name:
                    player.last_server = server_name
                    changed = True
            return changed

        for entry in normalized_entries:
            name = entry["name"]
            name_lower = name.lower()
            xuid = entry["xuid"]
            item_key = entry["key"]

            if xuid is not None:
                player = existing_by_xuid.get(xuid)
                name_owner = existing_by_name_lower.get(name_lower)

                if name_owner is not None and name_owner is not player:
                    if name_owner.xuid is None:
                        if player is None:
                            # Reconcile pending row with verified XUID.
                            old_name_lower = (
                                name_owner.player_name.lower()
                                if name_owner.player_name
                                else None
                            )
                            if (
                                old_name_lower
                                and existing_by_name_lower.get(old_name_lower)
                                is name_owner
                            ):
                                existing_by_name_lower.pop(old_name_lower, None)
                            name_owner.xuid = xuid
                            name_owner.player_name = name
                            _apply_optional_fields(name_owner, entry)
                            existing_by_xuid[xuid] = name_owner
                            existing_by_name_lower[name_lower] = name_owner
                            applied.append(item_key)
                            continue
                        # Verified player changed gamertag to match a pending row: merge.
                        _merge_pending_into_verified(player, name_owner)
                        existing_by_name_lower.pop(name_lower, None)
                        await session.delete(name_owner)
                        await session.flush()
                    else:
                        conflicts[item_key] = (
                            f"Gamertag '{name}' is already assigned to XUID "
                            f"'{name_owner.xuid}'."
                        )
                        continue

                if player is not None:
                    changed = False
                    allow_name_update = True
                    seen_at: Optional[datetime] = entry["seen_at"]
                    existing_last = _normalize_utc(player.last_seen_at)
                    if entry["backfill_server_only"]:
                        if player.player_name and (
                            seen_at is None
                            or (existing_last is not None and seen_at <= existing_last)
                        ):
                            allow_name_update = False
                    elif (
                        seen_at is not None
                        and existing_last is not None
                        and seen_at < existing_last
                    ):
                        allow_name_update = False

                    if allow_name_update and player.player_name != name:
                        old_name = player.player_name or ""
                        old_lower = old_name.lower() if old_name else None
                        if (
                            renames_out is not None
                            and old_name
                            and old_lower != name_lower
                        ):
                            renames_out.append(
                                {
                                    "xuid": xuid,
                                    "old_name": old_name,
                                    "new_name": name,
                                    "changed_at": entry["seen_at"]
                                    or datetime.now(timezone.utc),
                                }
                            )
                        if (
                            old_lower
                            and existing_by_name_lower.get(old_lower) is player
                        ):
                            existing_by_name_lower.pop(old_lower, None)
                        player.player_name = name
                        existing_by_name_lower[name_lower] = player
                        changed = True
                    if _apply_optional_fields(player, entry):
                        changed = True
                    if changed:
                        applied.append(item_key)
                    else:
                        skipped.append(item_key)
                else:
                    player = Player(
                        player_name=name,
                        xuid=xuid,
                        alias=entry["alias"] if entry["has_alias"] else None,
                        notes=entry["notes"] if entry["has_notes"] else None,
                        first_seen_at=entry["seen_at"],
                        last_seen_at=entry["seen_at"],
                        last_server=entry["server_name"],
                        custom={},
                    )
                    session.add(player)
                    existing_by_xuid[xuid] = player
                    existing_by_name_lower[name_lower] = player
                    applied.append(item_key)
            else:
                # Pending player entry without XUID.
                player = existing_by_name_lower.get(name_lower)
                if player is not None:
                    changed = _apply_optional_fields(player, entry)
                    if changed:
                        applied.append(item_key)
                    else:
                        skipped.append(item_key)
                else:
                    player = Player(
                        player_name=name,
                        xuid=None,
                        alias=entry["alias"] if entry["has_alias"] else None,
                        notes=entry["notes"] if entry["has_notes"] else None,
                        custom={},
                    )
                    session.add(player)
                    existing_by_name_lower[name_lower] = player
                    applied.append(item_key)

        return applied, skipped, conflicts

    async def save_players(
        self,
        session: AsyncSession,
        players_data: Sequence[Mapping[str, Any]],
        *,
        renames_out: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """Save or update player records in the database."""
        applied, _, _ = await self.save_players_detailed(
            session, players_data, renames_out=renames_out
        )
        return len(applied)

    async def upsert_player_alias(
        self,
        session: AsyncSession,
        *,
        name: str,
        xuid: str | None = None,
        alias: str,
    ) -> None:
        """Create or update a player's administrative alias without overwriting XUID."""
        clean_name = name.strip()
        clean_alias = _normalize_optional_text(alias)
        if not clean_name or not clean_alias:
            return
        clean_xuid = xuid.strip() if isinstance(xuid, str) and xuid.strip() else None

        player: Player | None = None
        if clean_xuid:
            res = await session.execute(select(Player).where(Player.xuid == clean_xuid))
            player = res.scalar_one_or_none()
        if player is None:
            res = await session.execute(
                select(Player).where(
                    func.lower(Player.player_name) == clean_name.lower()
                )
            )
            player = res.scalar_one_or_none()

        if player is not None:
            if clean_xuid and player.xuid is None:
                player.xuid = clean_xuid
            player.alias = clean_alias
            return

        session.add(
            Player(
                player_name=clean_name,
                xuid=clean_xuid,
                alias=clean_alias,
                custom={},
            )
        )

    async def update_player(
        self,
        session: AsyncSession,
        player_id: int,
        *,
        name: str,
        xuid: str | None = None,
        alias: str | None | Unset = UNSET,
        notes: str | None | Unset = UNSET,
    ) -> Dict[str, Any]:
        """Update an existing player's gamertag, XUID, alias, and/or notes.

        :raises ResourceNotFoundError: If no player matches ``player_id``.
        :raises OperationConflictError: If ``name`` or ``xuid`` belongs to another player.
        """
        result = await session.execute(
            select(Player, User.username)
            .outerjoin(User, Player.user_id == User.id)
            .where(Player.id == player_id)
        )
        row = result.one_or_none()
        if row is None:
            raise ResourceNotFoundError(f"Player with ID '{player_id}' not found.")
        player, linked_username = row

        clean_name = name.strip()
        clean_xuid = xuid.strip() if isinstance(xuid, str) and xuid.strip() else None

        if clean_xuid is not None and clean_xuid != player.xuid:
            xuid_conflict = await session.execute(
                select(Player).where(Player.xuid == clean_xuid, Player.id != player.id)
            )
            if xuid_conflict.scalar_one_or_none() is not None:
                raise OperationConflictError(
                    f"XUID '{clean_xuid}' is already assigned to another player."
                )

        name_conflict = await session.execute(
            select(Player).where(
                func.lower(Player.player_name) == clean_name.lower(),
                Player.id != player.id,
            )
        )
        if name_conflict.scalar_one_or_none() is not None:
            raise OperationConflictError(
                f"Gamertag '{clean_name}' is already assigned to another player."
            )

        player.player_name = clean_name
        player.xuid = clean_xuid
        if alias is not UNSET:
            player.alias = _normalize_optional_text(alias)
        if notes is not UNSET:
            player.notes = _normalize_optional_text(notes)

        return _serialize_player(player, linked_username=linked_username)

    async def set_player_user(
        self,
        session: AsyncSession,
        player_id: int,
        user_id: int | None,
    ) -> Dict[str, Any]:
        """Link or unlink a BSM user account on an existing player.

        :raises ResourceNotFoundError: If the player or target user does not exist.
        """
        result = await session.execute(select(Player).where(Player.id == player_id))
        player = result.scalar_one_or_none()
        if player is None:
            raise ResourceNotFoundError(f"Player with ID '{player_id}' not found.")

        linked_username: str | None = None
        if user_id is not None:
            user_result = await session.execute(select(User).where(User.id == user_id))
            user = user_result.scalar_one_or_none()
            if user is None:
                raise ResourceNotFoundError(f"User with ID '{user_id}' not found.")
            linked_username = str(user.username) if user.username else None

        player.user_id = user_id
        return _serialize_player(player, linked_username=linked_username)

    async def remove_players(
        self, session: AsyncSession, player_ids: List[int]
    ) -> tuple[List[str], List[str]]:
        """Delete players matching ``player_ids`` and return ``(applied, skipped)``."""
        if not player_ids:
            return [], []

        existing_result = await session.execute(
            select(Player).where(Player.id.in_(player_ids))
        )
        existing_by_id = {int(p.id): p for p in existing_result.scalars().all()}

        applied: List[str] = []
        skipped: List[str] = []
        for pid in player_ids:
            player = existing_by_id.get(pid)
            if player is not None:
                await session.delete(player)
                applied.append(str(pid))
            else:
                skipped.append(str(pid))

        return applied, skipped

    async def get_player_custom_value(
        self, session: AsyncSession, player_id: int, key: str
    ) -> tuple[bool, JsonValue]:
        """Read a dot-path key from ``players.custom`` and return ``(found, value)``."""
        parts = _validate_custom_key(key)
        result = await session.execute(select(Player).where(Player.id == player_id))
        player = result.scalar_one_or_none()
        if player is None:
            raise ResourceNotFoundError(f"Player with ID '{player_id}' not found.")

        current: Any = _normalize_custom_dict(player.custom)
        for part in parts:
            if not isinstance(current, dict) or part not in current:
                return False, None
            current = current[part]
        return True, current

    async def set_player_custom_value(
        self, session: AsyncSession, player_id: int, key: str, value: JsonValue
    ) -> dict[str, JsonValue]:
        """Atomically write a dot-path key in ``players.custom`` with size cap enforcement."""
        parts = _validate_custom_key(key)
        result = await session.execute(select(Player).where(Player.id == player_id))
        player = result.scalar_one_or_none()
        if player is None:
            raise ResourceNotFoundError(f"Player with ID '{player_id}' not found.")

        custom = _normalize_custom_dict(player.custom)
        current: dict[str, Any] = custom
        for part in parts[:-1]:
            existing = current.get(part)
            if existing is None:
                existing = {}
                current[part] = existing
            elif not isinstance(existing, dict):
                raise UserInputError(
                    f"Custom path '{key}' conflicts with an existing non-object value."
                )
            current = existing
        current[parts[-1]] = deepcopy(value)

        _enforce_custom_size_limit(custom)
        player.custom = custom
        flag_modified(player, "custom")
        return custom

    async def delete_player_custom_value(
        self, session: AsyncSession, player_id: int, key: str
    ) -> tuple[bool, dict[str, JsonValue]]:
        """Remove a dot-path key from ``players.custom`` and return ``(deleted, custom)``."""
        parts = _validate_custom_key(key)
        result = await session.execute(select(Player).where(Player.id == player_id))
        player = result.scalar_one_or_none()
        if player is None:
            raise ResourceNotFoundError(f"Player with ID '{player_id}' not found.")

        custom = _normalize_custom_dict(player.custom)
        current: Any = custom
        for part in parts[:-1]:
            if not isinstance(current, dict) or part not in current:
                return False, custom
            current = current[part]
        if not isinstance(current, dict) or parts[-1] not in current:
            return False, custom

        del current[parts[-1]]
        player.custom = custom
        flag_modified(player, "custom")
        return True, custom

    async def record_session_event(
        self,
        session: AsyncSession,
        *,
        xuid: str,
        name: str,
        server_name: str,
        action: str,
        timestamp: datetime,
        reason: str | None = None,
    ) -> dict[str, Any] | None:
        """Record a player connect or disconnect session transition."""
        ts = _normalize_utc(timestamp) or datetime.now(timezone.utc)
        res = await session.execute(select(Player).where(Player.xuid == xuid))
        player = res.scalar_one_or_none()
        if player is None:
            res = await session.execute(
                select(Player).where(
                    func.lower(Player.player_name) == name.lower(),
                    Player.xuid.is_(None),
                )
            )
            player = res.scalar_one_or_none()
        if player is None:
            return None

        open_res = await session.execute(
            select(PlayerSession)
            .where(
                PlayerSession.player_id == player.id,
                PlayerSession.server_name == server_name,
                PlayerSession.disconnected_at.is_(None),
            )
            .order_by(PlayerSession.connected_at.desc(), PlayerSession.id.desc())
        )
        open_sessions = list(open_res.scalars().all())

        if action == "connected":
            first_join_payload: dict[str, Any] | None = None
            prior_stat = await session.scalar(
                select(func.count())
                .select_from(PlayerServerStats)
                .where(
                    PlayerServerStats.player_id == player.id,
                    PlayerServerStats.server_name == server_name,
                )
            )
            if not prior_stat:
                prior_sess = await session.scalar(
                    select(func.count())
                    .select_from(PlayerSession)
                    .where(
                        PlayerSession.player_id == player.id,
                        PlayerSession.server_name == server_name,
                    )
                )
                if not prior_sess:
                    first_join_payload = {
                        "server_name": server_name,
                        "player_id": int(player.id),
                        "player_name": str(player.player_name),
                        "xuid": str(player.xuid) if player.xuid else None,
                        "connected_at": ts.isoformat(),
                    }
            for stale in open_sessions:
                started = _normalize_utc(stale.connected_at) or ts
                dur = max(0, int((ts - started).total_seconds()))
                stale.disconnected_at = ts
                stale.duration_seconds = dur
                stale.disconnect_reason = "reconnected"
                await self._accumulate_server_stats(
                    session,
                    player_id=player.id,
                    server_name=server_name,
                    connected_at=started,
                    disconnected_at=ts,
                    duration_seconds=dur,
                )
            session.add(
                PlayerSession(
                    player_id=player.id,
                    server_name=server_name,
                    connected_at=ts,
                )
            )
            await session.flush()
            # Keep retained session history bounded per player.
            overflow_res = await session.execute(
                select(PlayerSession)
                .where(PlayerSession.player_id == player.id)
                .order_by(PlayerSession.connected_at.desc(), PlayerSession.id.desc())
                .offset(MAX_RETAINED_SESSIONS_PER_PLAYER)
            )
            for old_row in overflow_res.scalars().all():
                await session.delete(old_row)
            return first_join_payload
        elif action == "disconnected":
            if open_sessions:
                latest = open_sessions[0]
                started = _normalize_utc(latest.connected_at) or ts
                dur = max(0, int((ts - started).total_seconds()))
                latest.disconnected_at = ts
                latest.duration_seconds = dur
                latest.disconnect_reason = reason or "observed"
                await self._accumulate_server_stats(
                    session,
                    player_id=player.id,
                    server_name=server_name,
                    connected_at=started,
                    disconnected_at=ts,
                    duration_seconds=dur,
                )
                for extra in open_sessions[1:]:
                    started_extra = _normalize_utc(extra.connected_at) or ts
                    dur_extra = max(0, int((ts - started_extra).total_seconds()))
                    extra.disconnected_at = ts
                    extra.duration_seconds = dur_extra
                    extra.disconnect_reason = reason or "observed"
                    await self._accumulate_server_stats(
                        session,
                        player_id=player.id,
                        server_name=server_name,
                        connected_at=started_extra,
                        disconnected_at=ts,
                        duration_seconds=dur_extra,
                    )
        return None

    async def _accumulate_server_stats(
        self,
        session: AsyncSession,
        *,
        player_id: int,
        server_name: str,
        connected_at: datetime,
        disconnected_at: datetime,
        duration_seconds: int,
    ) -> None:
        """Incrementally update ``player_server_stats`` when a session closes."""
        res = await session.execute(
            select(PlayerServerStats).where(
                PlayerServerStats.player_id == player_id,
                PlayerServerStats.server_name == server_name,
            )
        )
        stat = res.scalar_one_or_none()
        norm_start = _normalize_utc(connected_at) or datetime.now(timezone.utc)
        norm_end = _normalize_utc(disconnected_at) or norm_start
        dur = max(0, int(duration_seconds))
        if stat is None:
            session.add(
                PlayerServerStats(
                    player_id=player_id,
                    server_name=server_name,
                    total_sessions=1,
                    total_playtime_seconds=dur,
                    first_seen_at=norm_start,
                    last_seen_at=norm_end,
                )
            )
        else:
            stat.total_sessions = int(stat.total_sessions or 0) + 1
            stat.total_playtime_seconds = int(stat.total_playtime_seconds or 0) + dur
            existing_first = _normalize_utc(stat.first_seen_at)
            existing_last = _normalize_utc(stat.last_seen_at)
            if existing_first is None or norm_start < existing_first:
                stat.first_seen_at = norm_start
            if existing_last is None or norm_end > existing_last:
                stat.last_seen_at = norm_end

    async def get_player_history(
        self,
        session: AsyncSession,
        player_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
        server_name: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> Dict[str, Any]:
        """Return lifetime playtime rollups and paginated/filtered session history.

        :raises ResourceNotFoundError: If no player matches ``player_id``.
        """
        player_res = await session.execute(
            select(Player.id, Player.xuid).where(Player.id == player_id)
        )
        player_row = player_res.first()
        if player_row is None:
            raise ResourceNotFoundError(f"Player with ID '{player_id}' not found.")
        player_xuid = str(player_row.xuid) if player_row.xuid else None
        now = datetime.now(timezone.utc)

        # 1. Read materialized lifetime stats per server
        stats_res = await session.execute(
            select(PlayerServerStats).where(PlayerServerStats.player_id == player_id)
        )
        per_server_map: Dict[str, Dict[str, Any]] = {}
        for stat in stats_res.scalars().all():
            per_server_map[stat.server_name] = {
                "server_name": stat.server_name,
                "session_count": int(stat.total_sessions or 0),
                "total_playtime_seconds": int(stat.total_playtime_seconds or 0),
                "last_seen_at": _format_utc(stat.last_seen_at),
            }
        stats_servers = set(per_server_map.keys())

        # 2. Fallback: include completed sessions for any server lacking a rollup row
        fallback_q = select(PlayerSession).where(
            PlayerSession.player_id == player_id,
            PlayerSession.disconnected_at.is_not(None),
        )
        if stats_servers:
            fallback_q = fallback_q.where(
                PlayerSession.server_name.not_in(stats_servers)
            )
        fallback_res = await session.execute(fallback_q)
        for row in fallback_res.scalars().all():
            connected = _normalize_utc(row.connected_at) or now
            disconnected = _normalize_utc(row.disconnected_at) or connected
            dur = (
                max(0, int(row.duration_seconds))
                if row.duration_seconds is not None
                else max(0, int((disconnected - connected).total_seconds()))
            )
            srv = row.server_name
            entry = per_server_map.get(srv)
            if entry is None:
                per_server_map[srv] = {
                    "server_name": srv,
                    "session_count": 1,
                    "total_playtime_seconds": dur,
                    "last_seen_at": disconnected.isoformat(),
                }
            else:
                entry["session_count"] += 1
                entry["total_playtime_seconds"] += dur
                if (
                    entry["last_seen_at"] is None
                    or disconnected.isoformat() > entry["last_seen_at"]
                ):
                    entry["last_seen_at"] = disconnected.isoformat()

        # 3. Add currently active sessions
        active_res = await session.execute(
            select(PlayerSession).where(
                PlayerSession.player_id == player_id,
                PlayerSession.disconnected_at.is_(None),
            )
        )
        for active_row in active_res.scalars().all():
            connected = _normalize_utc(active_row.connected_at) or now
            duration = max(0, int((now - connected).total_seconds()))
            srv = active_row.server_name
            entry = per_server_map.get(srv)
            if entry is None:
                per_server_map[srv] = {
                    "server_name": srv,
                    "session_count": 1,
                    "total_playtime_seconds": duration,
                    "last_seen_at": now.isoformat(),
                }
            else:
                entry["session_count"] += 1
                entry["total_playtime_seconds"] += duration
                entry["last_seen_at"] = now.isoformat()

        per_server = sorted(
            per_server_map.values(),
            key=lambda item: (-item["total_playtime_seconds"], item["server_name"]),
        )
        total_sessions = sum(item["session_count"] for item in per_server)
        total_playtime_seconds = sum(
            item["total_playtime_seconds"] for item in per_server
        )

        # 3. Query paginated & filtered session rows
        conditions: list[Any] = [PlayerSession.player_id == player_id]
        if server_name:
            conditions.append(PlayerSession.server_name == server_name)
        norm_since = _normalize_utc(since)
        if norm_since is not None:
            conditions.append(PlayerSession.connected_at >= norm_since)
        norm_until = _normalize_utc(until)
        if norm_until is not None:
            conditions.append(PlayerSession.connected_at <= norm_until)

        filtered_total = int(
            (
                await session.scalar(
                    select(func.count()).select_from(PlayerSession).where(*conditions)
                )
            )
            or 0
        )

        rows_res = await session.execute(
            select(PlayerSession)
            .where(*conditions)
            .order_by(PlayerSession.connected_at.desc(), PlayerSession.id.desc())
            .offset(max(0, int(offset)))
            .limit(max(1, int(limit)))
        )
        serialized_sessions: List[Dict[str, Any]] = []
        for row in rows_res.scalars().all():
            connected = _normalize_utc(row.connected_at) or now
            disconnected_at = _normalize_utc(row.disconnected_at)
            is_active = disconnected_at is None
            if disconnected_at is None:
                duration = max(0, int((now - connected).total_seconds()))
            elif row.duration_seconds is not None:
                duration = max(0, int(row.duration_seconds))
            else:
                duration = max(0, int((disconnected_at - connected).total_seconds()))
            serialized_sessions.append(
                {
                    "id": int(row.id),
                    "server_name": row.server_name,
                    "connected_at": connected.isoformat(),
                    "disconnected_at": (
                        disconnected_at.isoformat() if disconnected_at else None
                    ),
                    "duration_seconds": duration,
                    "is_active": is_active,
                    "disconnect_reason": row.disconnect_reason,
                }
            )

        return {
            "player_id": player_id,
            "xuid": player_xuid,
            "total_sessions": total_sessions,
            "total_playtime_seconds": total_playtime_seconds,
            "filtered_total": filtered_total,
            "per_server": per_server,
            "sessions": serialized_sessions,
        }

    async def get_player_leaderboard(
        self,
        session: AsyncSession,
        *,
        metric: str = "playtime",
        server_name: str | None = None,
        window_days: int | None = None,
        limit: int = 25,
    ) -> List[Dict[str, Any]]:
        """Return ranked players by playtime or session count."""
        now = datetime.now(timezone.utc)
        totals: Dict[int, Dict[str, Any]] = {}

        if window_days is None:
            # All-time from materialized player_server_stats + active sessions
            stats_q = select(PlayerServerStats)
            if server_name:
                stats_q = stats_q.where(PlayerServerStats.server_name == server_name)
            for stat in (await session.execute(stats_q)).scalars().all():
                pid = int(stat.player_id)
                bucket = totals.setdefault(
                    pid, {"playtime": 0, "sessions": 0, "last_seen": None}
                )
                bucket["playtime"] += int(stat.total_playtime_seconds or 0)
                bucket["sessions"] += int(stat.total_sessions or 0)
                ls = _normalize_utc(stat.last_seen_at)
                if ls is not None and (
                    bucket["last_seen"] is None or ls > bucket["last_seen"]
                ):
                    bucket["last_seen"] = ls

            active_q = select(PlayerSession).where(
                PlayerSession.disconnected_at.is_(None)
            )
            if server_name:
                active_q = active_q.where(PlayerSession.server_name == server_name)
            for row in (await session.execute(active_q)).scalars().all():
                pid = int(row.player_id)
                connected = _normalize_utc(row.connected_at) or now
                dur = max(0, int((now - connected).total_seconds()))
                bucket = totals.setdefault(
                    pid, {"playtime": 0, "sessions": 0, "last_seen": None}
                )
                bucket["playtime"] += dur
                bucket["sessions"] += 1
                bucket["last_seen"] = now
        else:
            cutoff = now - timedelta(days=int(window_days))
            sess_q = select(PlayerSession).where(PlayerSession.connected_at >= cutoff)
            if server_name:
                sess_q = sess_q.where(PlayerSession.server_name == server_name)
            for row in (await session.execute(sess_q)).scalars().all():
                pid = int(row.player_id)
                connected = _normalize_utc(row.connected_at) or now
                disconnected = _normalize_utc(row.disconnected_at)
                if disconnected is None:
                    dur = max(0, int((now - connected).total_seconds()))
                    ls_row = now
                elif row.duration_seconds is not None:
                    dur = max(0, int(row.duration_seconds))
                    ls_row = disconnected
                else:
                    dur = max(0, int((disconnected - connected).total_seconds()))
                    ls_row = disconnected
                bucket = totals.setdefault(
                    pid, {"playtime": 0, "sessions": 0, "last_seen": None}
                )
                bucket["playtime"] += dur
                bucket["sessions"] += 1
                if bucket["last_seen"] is None or ls_row > bucket["last_seen"]:
                    bucket["last_seen"] = ls_row

        if not totals:
            return []

        players_res = await session.execute(
            select(Player).where(Player.id.in_(list(totals.keys())))
        )
        player_map = {int(p.id): p for p in players_res.scalars().all()}

        ranked_rows: List[Dict[str, Any]] = []
        for pid, agg in totals.items():
            player = player_map.get(pid)
            if player is None:
                continue
            ls_dt = agg["last_seen"] or _normalize_utc(player.last_seen_at)
            ranked_rows.append(
                {
                    "player_id": pid,
                    "name": str(player.player_name),
                    "xuid": str(player.xuid) if player.xuid else None,
                    "alias": player.alias,
                    "total_playtime_seconds": int(agg["playtime"]),
                    "total_sessions": int(agg["sessions"]),
                    "last_seen_at": _format_utc(ls_dt),
                }
            )

        if metric == "sessions":
            ranked_rows.sort(
                key=lambda r: (
                    -r["total_sessions"],
                    -r["total_playtime_seconds"],
                    r["name"].lower(),
                )
            )
        else:
            ranked_rows.sort(
                key=lambda r: (
                    -r["total_playtime_seconds"],
                    -r["total_sessions"],
                    r["name"].lower(),
                )
            )

        entries: List[Dict[str, Any]] = []
        for idx, item in enumerate(ranked_rows[: max(1, int(limit))], start=1):
            entries.append({"rank": idx, **item})
        return entries

    async def get_player_activity_summary(
        self,
        session: AsyncSession,
        *,
        server_name: str | None = None,
        inactive_days: int = 30,
        inactive_limit: int = 50,
    ) -> Dict[str, Any]:
        """Return fleet-wide or per-server player activity, peak concurrency, and inactive candidates."""
        now = datetime.now(timezone.utc)
        cutoff_7d = now - timedelta(days=7)
        cutoff_30d = now - timedelta(days=30)
        inactive_cutoff = now - timedelta(days=max(1, int(inactive_days)))

        total_known_players = int(
            (await session.scalar(select(func.count()).select_from(Player))) or 0
        )

        # Lifetime totals from player_server_stats + active sessions
        stats_q = select(
            func.coalesce(func.sum(PlayerServerStats.total_playtime_seconds), 0),
            func.coalesce(func.sum(PlayerServerStats.total_sessions), 0),
        )
        if server_name:
            stats_q = stats_q.where(PlayerServerStats.server_name == server_name)
        stat_sums = (await session.execute(stats_q)).first()
        total_playtime_seconds = int(stat_sums[0] or 0) if stat_sums else 0
        total_sessions = int(stat_sums[1] or 0) if stat_sums else 0

        active_q = select(PlayerSession).where(PlayerSession.disconnected_at.is_(None))
        if server_name:
            active_q = active_q.where(PlayerSession.server_name == server_name)
        for row in (await session.execute(active_q)).scalars().all():
            connected = _normalize_utc(row.connected_at) or now
            total_playtime_seconds += max(0, int((now - connected).total_seconds()))
            total_sessions += 1

        # Sessions over last 30d for unique active counts & peak concurrency sweep-line
        recent_q = select(PlayerSession).where(
            (PlayerSession.connected_at >= cutoff_30d)
            | (PlayerSession.disconnected_at.is_(None))
            | (PlayerSession.disconnected_at >= cutoff_30d)
        )
        if server_name:
            recent_q = recent_q.where(PlayerSession.server_name == server_name)
        recent_sessions = list((await session.execute(recent_q)).scalars().all())

        active_7d_ids: set[int] = set()
        active_30d_ids: set[int] = set()
        events_sweep: list[tuple[datetime, int]] = []

        for row in recent_sessions:
            pid = int(row.player_id)
            start = _normalize_utc(row.connected_at) or now
            end = _normalize_utc(row.disconnected_at) or now
            if end < start:
                end = start
            active_30d_ids.add(pid)
            if end >= cutoff_7d:
                active_7d_ids.add(pid)
            clamped_start = max(start, cutoff_30d)
            events_sweep.append((clamped_start, 1))
            events_sweep.append((end, -1))

        # Sort sweep events: starts (+1) before ends (-1) at identical timestamps?
        # Ends (-1) before starts (+1) avoids double-counting reconnects at exact same ts.
        events_sweep.sort(key=lambda item: (item[0], item[1]))
        current_conc = 0
        peak_conc = 0
        peak_at: datetime | None = None
        for ts_ev, delta in events_sweep:
            current_conc += delta
            if current_conc > peak_conc:
                peak_conc = current_conc
                peak_at = ts_ev

        # Inactive players (last_seen_at older than inactive_cutoff)
        inactive_q = (
            select(Player)
            .where(
                Player.last_seen_at.is_not(None),
                Player.last_seen_at < inactive_cutoff,
            )
            .order_by(Player.last_seen_at.asc(), Player.id.asc())
            .limit(max(1, int(inactive_limit)))
        )
        if server_name:
            inactive_q = inactive_q.where(Player.last_server == server_name)
        inactive_players: List[Dict[str, Any]] = []
        for p in (await session.execute(inactive_q)).scalars().all():
            ls = _normalize_utc(p.last_seen_at)
            days_old = max(0, int((now - ls).total_seconds() // 86400)) if ls else 0
            inactive_players.append(
                {
                    "player_id": int(p.id),
                    "name": str(p.player_name),
                    "xuid": str(p.xuid) if p.xuid else None,
                    "alias": p.alias,
                    "last_server": p.last_server,
                    "last_seen_at": _format_utc(ls),
                    "days_inactive": days_old,
                }
            )

        return {
            "server_name": server_name,
            "total_known_players": total_known_players,
            "active_7d": len(active_7d_ids),
            "active_30d": len(active_30d_ids),
            "total_playtime_seconds": total_playtime_seconds,
            "total_sessions": total_sessions,
            "peak_concurrent_30d": peak_conc,
            "peak_concurrent_at": _format_utc(peak_at),
            "inactive_days": int(inactive_days),
            "inactive_players": inactive_players,
        }

    async def prune_completed_sessions(
        self,
        session: AsyncSession,
        *,
        cutoff_dt: datetime,
        dry_run: bool = False,
    ) -> int:
        """Count or delete completed player sessions disconnected before ``cutoff_dt``."""
        norm_cutoff = _normalize_utc(cutoff_dt) or datetime.now(timezone.utc)
        cond = PlayerSession.disconnected_at.is_not(None) & (
            PlayerSession.disconnected_at < norm_cutoff
        )
        count = int(
            (
                await session.scalar(
                    select(func.count()).select_from(PlayerSession).where(cond)
                )
            )
            or 0
        )
        if not dry_run and count > 0:
            await session.execute(delete(PlayerSession).where(cond))
        return count

    async def get_players_by_user_id(
        self, session: AsyncSession, user_id: int
    ) -> list[dict[str, Any]]:
        """Return all player records linked to ``user_id``."""
        res = await session.execute(
            select(Player, User.username)
            .outerjoin(User, Player.user_id == User.id)
            .where(Player.user_id == user_id)
            .order_by(Player.id.asc())
        )
        return [
            _serialize_player(player, linked_username=username)
            for player, username in res.all()
        ]

    async def merge_players(
        self,
        session: AsyncSession,
        source_id: int,
        target_id: int,
    ) -> dict[str, Any]:
        """Atomically merge ``source_id`` player into ``target_id`` and delete ``source_id``."""
        if source_id == target_id:
            raise UserInputError("Cannot merge a player into themselves.")

        src_res = await session.execute(select(Player).where(Player.id == source_id))
        source = src_res.scalar_one_or_none()
        if source is None:
            raise ResourceNotFoundError(
                f"Source player with ID '{source_id}' not found."
            )

        tgt_res = await session.execute(select(Player).where(Player.id == target_id))
        target = tgt_res.scalar_one_or_none()
        if target is None:
            raise ResourceNotFoundError(
                f"Target player with ID '{target_id}' not found."
            )

        # 1. Reassign sessions
        await session.execute(
            update(PlayerSession)
            .where(PlayerSession.player_id == source_id)
            .values(player_id=target_id)
        )

        # 2. Merge player_server_stats (summing per-server totals on collision)
        src_stats = list(
            (
                await session.execute(
                    select(PlayerServerStats).where(
                        PlayerServerStats.player_id == source_id
                    )
                )
            )
            .scalars()
            .all()
        )
        tgt_stats_map = {
            st.server_name: st
            for st in (
                await session.execute(
                    select(PlayerServerStats).where(
                        PlayerServerStats.player_id == target_id
                    )
                )
            )
            .scalars()
            .all()
        }
        for s_stat in src_stats:
            t_stat = tgt_stats_map.get(s_stat.server_name)
            if t_stat is None:
                s_stat.player_id = target_id
            else:
                t_stat.total_sessions = int(t_stat.total_sessions or 0) + int(
                    s_stat.total_sessions or 0
                )
                t_stat.total_playtime_seconds = int(
                    t_stat.total_playtime_seconds or 0
                ) + int(s_stat.total_playtime_seconds or 0)
                s_first = _normalize_utc(s_stat.first_seen_at)
                t_first = _normalize_utc(t_stat.first_seen_at)
                if s_first is not None and (t_first is None or s_first < t_first):
                    t_stat.first_seen_at = s_first
                s_last = _normalize_utc(s_stat.last_seen_at)
                t_last = _normalize_utc(t_stat.last_seen_at)
                if s_last is not None and (t_last is None or s_last > t_last):
                    t_stat.last_seen_at = s_last
                await session.delete(s_stat)

        # 3. Reassign moderation events
        await session.execute(
            update(PlayerModerationEvent)
            .where(PlayerModerationEvent.player_id == source_id)
            .values(player_id=target_id)
        )

        # 4. Merge group memberships without violating PK(group_id, player_id)
        src_groups = list(
            (
                await session.execute(
                    select(PlayerGroupMember).where(
                        PlayerGroupMember.player_id == source_id
                    )
                )
            )
            .scalars()
            .all()
        )
        tgt_group_ids = {
            int(gid)
            for gid in (
                await session.execute(
                    select(PlayerGroupMember.group_id).where(
                        PlayerGroupMember.player_id == target_id
                    )
                )
            )
            .scalars()
            .all()
        }
        for gm in src_groups:
            if int(gm.group_id) in tgt_group_ids:
                await session.delete(gm)
            else:
                gm.player_id = target_id

        # 5. Transfer name history & record source's gamertag if different
        await session.execute(
            update(PlayerNameHistory)
            .where(PlayerNameHistory.player_id == source_id)
            .values(player_id=target_id)
        )
        if (
            source.player_name
            and target.player_name
            and source.player_name != target.player_name
        ):
            session.add(
                PlayerNameHistory(
                    player_id=target_id,
                    xuid=target.xuid or source.xuid,
                    old_name=source.player_name,
                    new_name=target.player_name,
                    changed_at=datetime.now(timezone.utc),
                    source="manual",
                )
            )

        # 6. Fill blank metadata on target from source (target wins on conflicts)
        source_xuid = source.xuid
        if not target.xuid and source_xuid:
            # Clear source.xuid before assigning to target to avoid UNIQUE conflict
            source.xuid = None
            await session.flush()
            target.xuid = source_xuid
        if not target.alias and source.alias:
            target.alias = source.alias
        if not target.notes and source.notes:
            target.notes = source.notes
        if target.user_id is None and source.user_id is not None:
            target.user_id = source.user_id
        if not target.last_server and source.last_server:
            target.last_server = source.last_server

        src_first = _normalize_utc(source.first_seen_at)
        tgt_first = _normalize_utc(target.first_seen_at)
        if src_first is not None and (tgt_first is None or src_first < tgt_first):
            target.first_seen_at = src_first

        src_last = _normalize_utc(source.last_seen_at)
        tgt_last = _normalize_utc(target.last_seen_at)
        if src_last is not None and (tgt_last is None or src_last > tgt_last):
            target.last_seen_at = src_last
            if source.last_server:
                target.last_server = source.last_server

        merged_custom: dict[str, Any] = {}
        if isinstance(source.custom, dict):
            merged_custom.update(deepcopy(source.custom))
        if isinstance(target.custom, dict):
            merged_custom.update(deepcopy(target.custom))
        target.custom = merged_custom
        flag_modified(target, "custom")

        await session.delete(source)
        await session.flush()
        return await self.get_player_by_id(session, target_id)
