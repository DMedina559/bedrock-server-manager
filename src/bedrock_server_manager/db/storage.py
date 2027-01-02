# src/bedrock_server_manager/db/storage.py
"""
Persistence Storage Layer providing state persistence operations between AppState and SQLAlchemy.
"""

import asyncio
import logging
import time
from collections.abc import Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timezone
from typing import (
    TYPE_CHECKING,
    Any,
    AsyncGenerator,
    Awaitable,
    Callable,
    Optional,
    TypeVar,
)

from pydantic import BaseModel, JsonValue
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from ..error import BSMError, StorageError
from ..state.app_state import AppState
from ..state.changeset import ChangeSet
from ..state.models import ServerConfigState, json_equal
from ..state.settings import SettingsState
from ..state.updates import UNSET, Unset
from .protocols import StorageDiagnosticObserver, StorageDiagnostics
from .repositories import (
    AuditLogRepository,
    MarketplaceRepository,
    ModerationRepository,
    PlayerGroupRepository,
    PlayerNameHistoryRepository,
    PlayerRepository,
    PluginRepository,
    ServerBanRepository,
    ServerRepository,
    SettingsRepository,
    UserRepository,
)

if TYPE_CHECKING:
    from .database import Database

Record = TypeVar("Record", bound=BaseModel)

logger = logging.getLogger(__name__)


class _DBPlayerNameHistoryFacade:
    """DB-backed facade exposing ``record_renames``, ``get_history``, and ``prune_history``."""

    def __init__(self, storage: "Storage") -> None:
        self._storage = storage

    async def record_renames(
        self, renames: Sequence[dict[str, Any]], *, source: str = "observed"
    ) -> int:
        if not renames:
            return 0
        async with self._storage.transaction() as session:
            return await self._storage.player_name_history_repo.record_renames(
                session, renames, source=source
            )

    async def get_history(
        self, xuid: str | None, *, player_id: int | None = None, limit: int = 50
    ) -> list[dict[str, str]]:
        if not xuid and player_id is None:
            return []
        async with self._storage.transaction() as session:
            return await self._storage.player_name_history_repo.get_history(
                session, player_id=player_id, xuid=xuid, limit=limit
            )

    async def find_player_ids_matching_past_name(self, query: str) -> set[int]:
        async with self._storage.transaction() as session:
            return await self._storage.player_name_history_repo.find_player_ids_matching_past_name(
                session, query
            )

    async def prune_history(
        self,
        *,
        max_age_days: int = 0,
        max_entries: int = 50,
        dry_run: bool = False,
    ) -> int:
        async with self._storage.transaction() as session:
            return await self._storage.player_name_history_repo.prune_history(
                session,
                max_age_days=max_age_days,
                max_entries=max_entries,
                dry_run=dry_run,
            )


class Storage:
    """Handle loading, persisting, and transaction boundaries between the in-memory
    AppState and the persistent database.
    """

    def __init__(self, db: "Database", data_dir: str):
        self.db = db
        self.data_dir = data_dir
        from .repositories.scheduler import SchedulerRepository

        self.scheduler_repo = SchedulerRepository(db, storage=self)
        self._scheduler_state: AppState | None = None
        self.settings_repo = SettingsRepository()
        self.server_repo = ServerRepository()
        self.plugin_repo = PluginRepository()
        self.marketplace_repo = MarketplaceRepository()
        self.user_repo = UserRepository()
        self.ban_repo = ServerBanRepository()
        self.moderation_repo = ModerationRepository()
        self.player_repo = PlayerRepository()
        self.player_group_repo = PlayerGroupRepository()
        self.player_name_history_repo = PlayerNameHistoryRepository()
        self.player_name_history = _DBPlayerNameHistoryFacade(self)
        self.on_player_renames: Any = None
        self.on_player_first_joins: Any = None
        self.audit_log_repo = AuditLogRepository()
        self._flush_lock = asyncio.Lock()
        self.diagnostics: StorageDiagnosticObserver | None = None
        self.telemetry = StorageDiagnostics()
        self.custom_settings_validator: (
            Callable[[str, dict, dict, str | None], dict] | None
        ) = None

    @asynccontextmanager
    async def _write_scope(self):
        started = time.monotonic()
        acquired = False
        stats = self.telemetry
        stats.lock_waiters += 1
        try:
            async with self._flush_lock:
                acquired = True
                stats.lock_waiters -= 1
                waited = max(0, (time.monotonic() - started) * 1000)
                stats.lock_wait_ms = waited
                stats.total_lock_wait_ms += waited
                stats.max_lock_wait_ms = max(stats.max_lock_wait_ms, waited)
                yield
        finally:
            if not acquired:
                stats.lock_waiters -= 1

    def diagnostic_snapshot(self) -> StorageDiagnostics:
        """Return owned write/reload observations without querying the database."""
        return self.telemetry.model_copy(deep=True)

    @property
    def write_lock(self) -> asyncio.Lock:
        """Serialize domain transactions with state flushes and reloads."""
        return self._flush_lock

    @asynccontextmanager
    async def transaction(
        self, *, durable: bool = False
    ) -> AsyncGenerator[AsyncSession, None]:
        """Observe transactions without making diagnostic writes part of the transaction."""
        diagnostics = self.diagnostics
        started = time.monotonic()
        error: BaseException | None = None
        stats = self.telemetry
        stats.attempts += 1
        stats.active += 1
        try:
            transaction = (
                self._transaction(durable=True) if durable else self._transaction()
            )
            async with transaction as session:
                yield session
        except BaseException as failure:
            error = failure
            raise
        finally:
            stats.active -= 1
            stats.last_duration_ms = max(0, (time.monotonic() - started) * 1000)
            if error is None:
                stats.successes += 1
                stats.last_success_at = time.time()
                stats.last_error_type = None
            else:
                stats.failures += 1
                stats.last_error_type = type(error).__name__
                if diagnostics is not None:
                    diagnostics.record(
                        "storage", "transaction", started=started, error=error
                    )

    @asynccontextmanager
    async def _transaction(
        self, *, durable: bool = False
    ) -> AsyncGenerator[AsyncSession, None]:
        """Commit once; a rolled-back unit of work must be replayed by its caller."""
        manager = (
            self.db.session_manager(durable=True)
            if durable
            else self.db.session_manager()
        )
        async with manager as session:
            try:
                yield session
                await session.commit()
            except BaseException as error:
                try:
                    await session.rollback()
                except BaseException as rollback_error:
                    error.add_note(
                        f"Transaction rollback also failed: {type(rollback_error).__name__}"
                    )
                if (
                    isinstance(error, (BSMError, asyncio.CancelledError))
                    or error.__class__.__name__ == "HTTPException"
                ):
                    raise
                if not isinstance(error, Exception):
                    raise
                raise StorageError("Database transaction failed.") from error

    async def commit_record(
        self,
        name: str,
        *,
        get_lock: Callable[[str], asyncio.Lock],
        get: Callable[[str], Record | None],
        build: Callable[[Record | None], Record],
        save: Callable[[AsyncSession, Record], Awaitable[None]],
        publish: Callable[[Record], None],
        before_publish: Callable[[], Awaitable[None]] | None = None,
        durable: bool = False,
    ) -> Record:
        """Publish a service mutation only after its transaction commits."""
        async with self._write_scope():
            async with get_lock(name):
                previous = get(name)
                record = build(previous)
                if (
                    isinstance(record, ServerConfigState)
                    and self.custom_settings_validator is not None
                ):
                    checked = self.custom_settings_validator(
                        "server",
                        (
                            previous.custom
                            if isinstance(previous, ServerConfigState)
                            else {}
                        ),
                        record.custom,
                        name,
                    )
                    record = record.model_copy(update={"custom": checked})
                async with self.transaction(durable=durable) as session:
                    await save(session, record)
                if before_publish is not None:
                    await before_publish()
                publish(record)
        return record

    async def commit_settings(
        self,
        state: AppState,
        mutate: Callable[[SettingsState], None],
    ) -> None:
        async with self._write_scope():
            async with state.settings.get_lock("global"):
                candidate = type(state.settings).model_validate(
                    state.settings.model_dump()
                )
                mutate(candidate)
                if self.custom_settings_validator is not None:
                    candidate.custom = self.custom_settings_validator(
                        "global", state.settings.custom, candidate.custom, None
                    )
                if candidate.model_dump() == state.settings.model_dump():
                    return
                async with self.transaction() as session:
                    await self.settings_repo.save_settings(session, candidate.to_dict())
                candidate.clear_dirty()
                state.settings = candidate

    async def apply_changeset(self, state: AppState, changeset: ChangeSet) -> None:
        """Retry the complete unit of work, never a commit after a rollback."""
        for attempt in range(6):
            try:
                await self._apply_changeset_once(state, changeset)
                return
            except StorageError as error:
                cause = error.__cause__
                locked = isinstance(cause, OperationalError) and any(
                    word in str(cause.orig).lower() for word in ("locked", "busy")
                )
                if not locked or attempt == 5:
                    raise
                await asyncio.sleep(0.05 * (2**attempt))

    async def _apply_changeset_once(
        self, state: AppState, changeset: ChangeSet
    ) -> None:
        """Persist snapshots, then acknowledge only the versions actually committed."""
        changeset = deepcopy(changeset)
        if changeset.is_empty():
            return
        async with self._write_scope():
            settings_snapshot = None
            async with self.transaction() as session:
                if changeset.settings_changed:
                    async with state.settings.get_lock("global"):
                        settings_snapshot = state.settings.to_dict()
                    await self.settings_repo.save_settings(session, settings_snapshot)
                server_snapshots = await self._save_records(
                    session,
                    changeset.servers_changed,
                    state.servers.get_lock,
                    state.servers.get,
                    self.server_repo.save_server,
                )
                plugin_snapshots = await self._save_records(
                    session,
                    changeset.plugins_changed,
                    state.plugins.get_lock,
                    state.plugins.get,
                    self.plugin_repo.save_plugin,
                )
                user_snapshots = await self._save_records(
                    session,
                    changeset.users_changed,
                    state.users.get_lock,
                    state.users.get,
                    self.user_repo.save_user,
                )
            # The transaction has committed. Failed commits never acknowledge dirtiness.
            if settings_snapshot is not None:
                async with state.settings.get_lock("global"):
                    if json_equal(state.settings.to_dict(), settings_snapshot):
                        state.settings.clear_dirty()
            await self._acknowledge_records(
                server_snapshots,
                state.servers.get_lock,
                state.servers.get,
                state.servers.remove_dirty_server,
            )
            await self._acknowledge_records(
                plugin_snapshots,
                state.plugins.get_lock,
                state.plugins.get,
                state.plugins.remove_dirty_plugin,
            )
            await self._acknowledge_records(
                user_snapshots,
                state.users.get_lock,
                state.users.get,
                state.users.remove_dirty_user,
            )

    @staticmethod
    async def _save_records(
        session: AsyncSession,
        names: set[str],
        get_lock: Callable[[str], asyncio.Lock],
        get: Callable[[str], Record | None],
        save: Callable[[AsyncSession, Record], Awaitable[None]],
    ) -> list[tuple[str, Record]]:
        snapshots = []
        for name in names:
            async with get_lock(name):
                snapshot = get(name)
            if snapshot is not None:
                snapshot = type(snapshot).model_validate(snapshot)
                await save(session, snapshot)
                snapshots.append((name, snapshot))
        return snapshots

    @staticmethod
    async def _acknowledge_records(
        snapshots: list[tuple[str, Record]],
        get_lock: Callable[[str], asyncio.Lock],
        get: Callable[[str], Record | None],
        remove_dirty: Callable[[str], None],
    ) -> None:
        for name, snapshot in snapshots:
            async with get_lock(name):
                current = get(name)
                if current is not None and json_equal(
                    current.model_dump(mode="json"), snapshot.model_dump(mode="json")
                ):
                    remove_dirty(name)

    async def load_state(self, state: Optional[AppState] = None) -> AppState:
        """Load persistent state from the database into the AppState model. If no
        AppState instance is provided, a new one is created.
        """
        if state is None:
            state = AppState()

        started = time.monotonic()
        stats = self.telemetry
        stats.reload_attempts += 1
        stats.reload_active = True
        try:
            async with self._write_scope():
                result = await self._load_state(state)
            stats.reload_successes += 1
            stats.last_reload_at = time.time()
            stats.last_reload_error_type = None
            return result
        except BaseException as error:
            stats.reload_failures += 1
            stats.last_reload_error_type = type(error).__name__
            if self.diagnostics is not None:
                self.diagnostics.record(
                    "storage", "reload", started=started, error=error
                )
            raise
        finally:
            stats.reload_active = False
            stats.last_reload_duration_ms = max(0, (time.monotonic() - started) * 1000)

    async def _load_state(self, state: AppState) -> AppState:
        async with self.db.session_manager() as session:
            if await self.settings_repo.remove_obsolete_player_interval(session):
                await session.commit()
            settings_dict = await self.settings_repo.get_all_settings(session)
            if settings_dict:
                loaded_settings = SettingsState.from_dict(
                    settings_dict, data_dir=self.data_dir
                )
            else:
                loaded_settings = SettingsState.create_defaults(self.data_dir)
                logger.info(
                    "No settings found in database during load_state. Persisting defaults."
                )
                await self.settings_repo.save_settings(
                    session, loaded_settings.to_dict()
                )
                await session.commit()

            servers = await self.server_repo.get_all_servers(session)
            plugins = await self.plugin_repo.get_all_plugins(session)
            users = await self.user_repo.get_all_users(session)

        # Mutations made while reads were pending must survive a reload.
        async with state.settings.get_lock("global"):
            if not state.settings.is_dirty:
                state.settings = loaded_settings
        loaded_servers = {item.server_name: item for item in servers}
        loaded_plugins = {item.plugin_name: item for item in plugins}
        loaded_users = {item.username: item for item in users}
        loaded_servers.update(
            {
                name: state.servers.servers[name]
                for name in state.servers.dirty_servers
                if name in state.servers.servers
            }
        )
        loaded_plugins.update(
            {
                name: state.plugins.plugins[name]
                for name in state.plugins.dirty_plugins
                if name in state.plugins.plugins
            }
        )
        loaded_users.update(
            {
                name: state.users.users[name]
                for name in state.users.dirty_users
                if name in state.users.users
            }
        )
        state.servers.replace_loaded(loaded_servers)
        state.plugins.replace_loaded(loaded_plugins)
        state.users.replace_loaded(loaded_users)
        state.scheduler.replace_loaded(await self.scheduler_repo.list())
        self._scheduler_state = state
        return state

    async def save_players_detailed(
        self, players_data: Sequence[Mapping[str, Any]]
    ) -> tuple[list[str], list[str], dict[str, str]]:
        """Save player data via player repository and return ``(applied, skipped, conflicts)``."""
        renames: list[dict[str, Any]] = []
        async with self.transaction() as session:
            result = await self.player_repo.save_players_detailed(
                session, players_data, renames_out=renames
            )
        if renames:
            await self.player_name_history.record_renames(renames)
            await self._dispatch_player_renames(renames)
        return result

    async def update_player(
        self,
        player_id: int,
        *,
        name: str,
        xuid: str | None = None,
        alias: str | None | Unset = UNSET,
        notes: str | None | Unset = UNSET,
    ) -> dict[str, Any]:
        """Update an existing player's gamertag, XUID, alias, and/or notes within a transaction."""
        rename_event: dict[str, Any] | None = None
        async with self.transaction() as session:
            before = await self.player_repo.get_player_by_id(session, player_id)
            updated = await self.player_repo.update_player(
                session,
                player_id,
                name=name,
                xuid=xuid,
                alias=alias,
                notes=notes,
            )
            old_name = str(before.get("name") or "").strip()
            new_name = str(updated.get("name") or "").strip()
            if old_name and new_name and old_name != new_name:
                rename_event = {
                    "player_id": player_id,
                    "xuid": updated.get("xuid") or before.get("xuid"),
                    "old_name": old_name,
                    "new_name": new_name,
                    "changed_at": datetime.now(timezone.utc).isoformat(),
                    "source": "manual",
                }
                await self.player_name_history_repo.record_renames(
                    session, [rename_event], source="manual"
                )
        if rename_event is not None:
            await self._dispatch_player_renames([rename_event])
        return updated

    async def merge_players(self, source_id: int, target_id: int) -> dict[str, Any]:
        """Atomically merge ``source_id`` player into ``target_id`` within a transaction."""
        async with self.transaction() as session:
            return await self.player_repo.merge_players(session, source_id, target_id)

    async def set_player_user(
        self, player_id: int, user_id: int | None
    ) -> dict[str, Any]:
        """Link or unlink a BSM user on a player within a transaction."""
        async with self.transaction() as session:
            return await self.player_repo.set_player_user(session, player_id, user_id)

    async def upsert_player_alias(
        self, *, name: str, xuid: str | None = None, alias: str
    ) -> None:
        """Create or update a player's administrative alias within a transaction."""
        async with self.transaction() as session:
            await self.player_repo.upsert_player_alias(
                session, name=name, xuid=xuid, alias=alias
            )

    async def remove_players(
        self, player_ids: list[int]
    ) -> tuple[list[str], list[str]]:
        """Remove players by ID via player repository within a transaction."""
        async with self.transaction() as session:
            return await self.player_repo.remove_players(session, player_ids)

    async def save_players(self, players_data: Sequence[Mapping[str, Any]]) -> int:
        """Save player data to the database via player repository within a transaction."""
        renames: list[dict[str, Any]] = []
        async with self.transaction() as session:
            res = await self.player_repo.save_players(
                session, players_data, renames_out=renames
            )
        if renames:
            await self.player_name_history.record_renames(renames)
            await self._dispatch_player_renames(renames)
        return int(res)

    async def record_player_activity_batch(
        self,
        players_data: Sequence[Mapping[str, Any]],
        server_timestamps: Mapping[str, datetime],
        session_events: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, str]:
        """Persist player identity/activity updates, session transitions, and server activity."""
        updated_servers: dict[str, str] = {}
        renames: list[dict[str, Any]] = []
        first_joins: list[dict[str, Any]] = []
        async with self.transaction() as session:
            if players_data:
                await self.player_repo.save_players(
                    session, players_data, renames_out=renames
                )
                await session.flush()
            for event in session_events:
                fj = await self.player_repo.record_session_event(
                    session,
                    xuid=str(event["xuid"]),
                    name=str(event["name"]),
                    server_name=str(event["server_name"]),
                    action=str(event["action"]),
                    timestamp=event["timestamp"],
                    reason=event.get("reason"),
                )
                if fj is not None:
                    first_joins.append(fj)
            for server_name, seen_at in server_timestamps.items():
                recorded = await self.server_repo.record_player_activity(
                    session, server_name, seen_at
                )
                if recorded is not None:
                    updated_servers[server_name] = recorded
        if renames:
            await self.player_name_history.record_renames(renames)
            await self._dispatch_player_renames(renames)
        if first_joins:
            await self._dispatch_player_first_joins(first_joins)
        return updated_servers

    async def _dispatch_player_first_joins(
        self, first_joins: list[dict[str, Any]]
    ) -> None:
        callback = self.on_player_first_joins
        if not callable(callback) or not first_joins:
            return
        try:
            await callback(first_joins)
        except Exception as error:
            logger.warning("Player first-join callback failed: %s", error)

    async def get_players_by_user_id(self, user_id: int) -> list[dict[str, Any]]:
        """Return all player records linked to ``user_id``."""
        async with self.transaction() as session:
            return await self.player_repo.get_players_by_user_id(session, user_id)

    async def prune_moderation_events(
        self,
        *,
        older_than_days: int = 0,
        voided_only: bool = False,
        dry_run: bool = False,
    ) -> int:
        """Count or delete moderation events matching age/voided criteria."""
        async with self.transaction() as session:
            return await self.moderation_repo.prune_events(
                session,
                older_than_days=older_than_days,
                voided_only=voided_only,
                dry_run=dry_run,
            )

    async def _dispatch_player_renames(self, renames: list[dict[str, Any]]) -> None:
        callback = getattr(self, "on_player_renames", None)
        if callback is None:
            return
        try:
            await callback(renames)
        except Exception as error:
            logger.warning("Player rename callback failed: %s", error)

    async def get_player_history(
        self,
        player_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
        server_name: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> dict[str, Any]:
        """Return session history, playtime aggregates, and previous gamertags for a player."""
        async with self.transaction() as session:
            history = await self.player_repo.get_player_history(
                session,
                player_id,
                limit=limit,
                offset=offset,
                server_name=server_name,
                since=since,
                until=until,
            )
        xuid = history.pop("xuid", None)
        history["name_history"] = await self.player_name_history.get_history(
            xuid, player_id=player_id
        )
        return history

    async def get_player_leaderboard(
        self,
        *,
        metric: str = "playtime",
        server_name: str | None = None,
        window_days: int | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Return ranked players by playtime or session count."""
        async with self.transaction() as session:
            return await self.player_repo.get_player_leaderboard(
                session,
                metric=metric,
                server_name=server_name,
                window_days=window_days,
                limit=limit,
            )

    async def get_player_activity_summary(
        self,
        *,
        server_name: str | None = None,
        inactive_days: int = 30,
        inactive_limit: int = 50,
    ) -> dict[str, Any]:
        """Return fleet-wide or per-server player activity, peak concurrency, and inactive players."""
        async with self.transaction() as session:
            return await self.player_repo.get_player_activity_summary(
                session,
                server_name=server_name,
                inactive_days=inactive_days,
                inactive_limit=inactive_limit,
            )

    async def record_moderation_event(
        self,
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
        """Persist a player moderation event within a transaction."""
        async with self.transaction() as session:
            return await self.moderation_repo.record_event(
                session,
                action=action,
                player_name=player_name,
                xuid=xuid,
                player_id=player_id,
                server_name=server_name,
                reason=reason,
                expires_at=expires_at,
                actor_user_id=actor_user_id,
                actor_username=actor_username,
            )

    async def get_player_moderation_events(
        self,
        player_id: int,
        *,
        action: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[dict[str, Any]]]:
        """Return ``(total, events)`` moderation history for one player."""
        async with self.transaction() as session:
            return await self.moderation_repo.get_player_events(
                session,
                player_id,
                action=action,
                limit=limit,
                offset=offset,
            )

    async def update_player_moderation_status(
        self,
        player_id: int,
        event_id: int,
        *,
        status: str,
        resolution_note: str | None = None,
        resolved_by: str | None = None,
        resolved_by_user_id: int | None = None,
    ) -> dict[str, Any]:
        """Update the resolution status of a player's moderation event."""
        async with self.transaction() as session:
            return await self.moderation_repo.update_event_status(
                session,
                player_id,
                event_id,
                status=status,
                resolution_note=resolution_note,
                resolved_by=resolved_by,
                resolved_by_user_id=resolved_by_user_id,
            )

    async def get_active_warning_counts(
        self, player_ids: list[int] | None = None
    ) -> dict[int, int]:
        """Return ``{player_id: active_warning_count}`` across players."""
        async with self.transaction() as session:
            return await self.moderation_repo.get_active_warning_counts(
                session, player_ids=player_ids
            )

    async def list_player_groups(self) -> list[dict[str, Any]]:
        """Return all managed player groups with their member IDs."""
        async with self.transaction() as session:
            return await self.player_group_repo.list_groups(session)

    async def get_player_group(self, group_id: int) -> dict[str, Any]:
        """Return a single managed player group by ID."""
        async with self.transaction() as session:
            return await self.player_group_repo.get_group(session, group_id)

    async def get_player_group_members_records(
        self, group_id: int
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Return ``(group_dict, member_players)`` for one player group."""
        async with self.transaction() as session:
            return await self.player_group_repo.get_group_members_records(
                session, group_id
            )

    async def create_player_group(
        self,
        *,
        name: str,
        color: str | None = None,
        description: str | None = None,
        is_public: bool = False,
        player_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Create a managed player group."""
        async with self.transaction() as session:
            return await self.player_group_repo.create_group(
                session,
                name=name,
                color=color,
                description=description,
                is_public=is_public,
                player_ids=player_ids,
            )

    async def update_player_group(
        self,
        group_id: int,
        *,
        name: str | Unset = UNSET,
        color: str | None | Unset = UNSET,
        description: str | None | Unset = UNSET,
        is_public: bool | Unset = UNSET,
    ) -> dict[str, Any]:
        """Update a managed player group."""
        async with self.transaction() as session:
            return await self.player_group_repo.update_group(
                session,
                group_id,
                name=name,
                color=color,
                description=description,
                is_public=is_public,
            )

    async def delete_player_group(self, group_id: int) -> dict[str, Any]:
        """Delete a managed player group by ID."""
        async with self.transaction() as session:
            return await self.player_group_repo.delete_group(session, group_id)

    async def set_player_group_members(
        self,
        group_id: int,
        *,
        player_ids: list[int] | None = None,
        add_player_ids: list[int] | None = None,
        remove_player_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Replace, add, or remove members on a managed player group."""
        async with self.transaction() as session:
            return await self.player_group_repo.set_members(
                session,
                group_id,
                player_ids=player_ids,
                add_player_ids=add_player_ids,
                remove_player_ids=remove_player_ids,
            )

    async def get_groups_by_player_ids(
        self, player_ids: list[int] | None = None
    ) -> dict[int, list[dict[str, Any]]]:
        """Return group badges keyed by player ID."""
        async with self.transaction() as session:
            return await self.player_group_repo.get_groups_by_player_ids(
                session, player_ids=player_ids
            )

    async def prune_player_sessions(
        self, *, older_than_days: int, dry_run: bool = False
    ) -> int:
        """Prune completed player sessions older than ``older_than_days``."""
        if int(older_than_days) <= 0:
            return 0
        from datetime import timedelta, timezone

        cutoff = datetime.now(timezone.utc) - timedelta(days=int(older_than_days))
        async with self.transaction() as session:
            return await self.player_repo.prune_completed_sessions(
                session, cutoff_dt=cutoff, dry_run=dry_run
            )

    async def prune_retention_history(
        self,
        *,
        player_sessions_days: int = 0,
        player_name_history_days: int = 0,
        player_name_history_max_entries: int = 50,
        player_moderation_events_days: int = 0,
        audit_logs_days: int = 0,
        auth_events_days: int = 0,
    ) -> dict[str, int]:
        """Enforce configured age/count retention policies for history tables."""
        from datetime import timedelta, timezone

        from sqlalchemy import delete

        from .models import AuditLog, AuthSecurityEvent

        now_dt = datetime.now(timezone.utc)
        pruned: dict[str, int] = {}

        if int(player_sessions_days) > 0:
            pruned["player_sessions"] = await self.prune_player_sessions(
                older_than_days=int(player_sessions_days)
            )

        if int(player_moderation_events_days) > 0:
            pruned["player_moderation_events"] = await self.prune_moderation_events(
                older_than_days=int(player_moderation_events_days)
            )

        if (
            int(player_name_history_days) > 0
            or int(player_name_history_max_entries) > 0
        ):
            pruned["player_name_history"] = (
                await self.player_name_history.prune_history(
                    max_age_days=max(0, int(player_name_history_days)),
                    max_entries=max(0, int(player_name_history_max_entries)),
                )
            )

        if int(audit_logs_days) > 0 or int(auth_events_days) > 0:
            async with self.transaction() as session:
                if int(audit_logs_days) > 0:
                    cutoff_dt = now_dt - timedelta(days=int(audit_logs_days))
                    res = await session.execute(
                        delete(AuditLog).where(AuditLog.timestamp < cutoff_dt)
                    )
                    pruned["audit_logs"] = max(0, int(getattr(res, "rowcount", 0) or 0))
                if int(auth_events_days) > 0:
                    cutoff_unix = int(
                        (now_dt - timedelta(days=int(auth_events_days))).timestamp()
                    )
                    res = await session.execute(
                        delete(AuthSecurityEvent).where(
                            AuthSecurityEvent.timestamp < cutoff_unix
                        )
                    )
                    pruned["auth_security_events"] = max(
                        0, int(getattr(res, "rowcount", 0) or 0)
                    )

        return pruned

    async def get_all_players(self) -> list[dict[str, Any]]:
        """Return all known and pending players from the database within a transaction."""
        async with self.transaction() as session:
            res = await self.player_repo.get_all_players(session)
            return list(res)

    async def get_player_by_id(self, player_id: int) -> dict[str, Any]:
        """Return a single player by database ID within a transaction."""
        async with self.transaction() as session:
            return await self.player_repo.get_player_by_id(session, player_id)

    async def get_aliases_for_players(
        self,
        *,
        xuids: Iterable[str] = (),
        names: Iterable[str] = (),
    ) -> tuple[dict[str, str], dict[str, str]]:
        """Return ``(alias_by_xuid, alias_by_name_lower)`` for the given players."""
        async with self.transaction() as session:
            return await self.player_repo.get_aliases_for_players(
                session, xuids=xuids, names=names
            )

    async def get_player_custom_value(
        self, player_id: int, key: str
    ) -> tuple[bool, JsonValue]:
        """Read a custom JSON dot-path key from a player within a transaction."""
        async with self.transaction() as session:
            return await self.player_repo.get_player_custom_value(
                session, player_id, key
            )

    async def set_player_custom_value(
        self, player_id: int, key: str, value: JsonValue
    ) -> dict[str, JsonValue]:
        """Write a custom JSON dot-path key on a player within a transaction."""
        async with self.transaction() as session:
            return await self.player_repo.set_player_custom_value(
                session, player_id, key, value
            )

    async def delete_player_custom_value(
        self, player_id: int, key: str
    ) -> tuple[bool, dict[str, JsonValue]]:
        """Delete a custom JSON dot-path key from a player within a transaction."""
        async with self.transaction() as session:
            return await self.player_repo.delete_player_custom_value(
                session, player_id, key
            )

    async def delete_server(self, state: AppState, server_name: str) -> None:
        """Serialize deletion with reload/flush and acknowledge only after commit."""
        async with self._write_scope():
            async with state.servers.get_lock(server_name):
                async with self.transaction() as session:
                    await self.server_repo.delete_server(session, server_name)
                state.servers.remove(server_name)
                state.runtime.remove_server_runtime(server_name)

    async def flush(self, state: AppState) -> None:
        """Persist pending entity snapshots through the same commit boundary."""
        changeset = ChangeSet()
        if state.settings.is_dirty:
            changeset.add_setting("global")
        changeset.servers_changed.update(state.servers.dirty_servers)
        changeset.plugins_changed.update(state.plugins.dirty_plugins)
        changeset.users_changed.update(state.users.dirty_users)
        await self.apply_changeset(state, changeset)
