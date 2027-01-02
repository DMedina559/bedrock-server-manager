import asyncio
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, Optional, cast

import sqlalchemy as sa
from sqlalchemy import Connection, delete, inspect, literal, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from . import models
from .database import Database

# Define the order of migration/restore to respect foreign key constraints
MODELS_TO_MANAGE = [
    models.User,
    models.Server,
    models.ServerBan,
    models.Setting,
    models.PluginSetting,
    models.Plugin,
    models.RegistrationToken,
    models.Player,
    models.PlayerSession,
    models.PlayerServerStats,
    models.PlayerNameHistory,
    models.PlayerModerationEvent,
    models.PlayerGroup,
    models.PlayerGroupMember,
    models.AuditLog,
    models.DiagnosticHistoryRow,
    models.Schedule,
    models.ExecutionGroup,
    models.TargetExecution,
    models.AccessRevision,
    models.AccountPermissions,
    models.AccountServerAccess,
    models.ServerAccessGrant,
    models.IntegrationToken,
    models.LoginSession,
    models.AccountSecurity,
    models.AuthThrottle,
    models.AuthSecurityEvent,
    models.TrustedDevice,
    models.PasskeyCredential,
    models.PasskeyChallenge,
    models.MarketplaceSource,
    models.MarketplaceInstallation,
]


def default_serializer(obj: Any) -> str:
    """JSON serializer for objects not serializable by default json code."""
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")


async def get_current_db_revision(engine: Optional[AsyncEngine]) -> Optional[str]:
    """Return the current Alembic revision from the database asynchronously."""
    if not engine:
        return None

    def _get_rev(connection: Connection) -> Optional[str]:
        inspector = inspect(connection)
        if inspector.has_table("alembic_version"):
            result = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one_or_none()
            return cast(Optional[str], result)
        return None

    async with engine.connect() as connection:
        return cast(Optional[str], await connection.run_sync(_get_rev))


async def backup_database(db: Database, output_path: str) -> None:
    """Backups all database records to a JSON file asynchronously without auto-migrating."""
    backup_data: Dict[str, Any] = {}

    if not db.engine:
        db.initialize()
    assert db.engine is not None

    def _read_snapshot(connection: Connection) -> Dict[str, Any]:
        snapshot: Dict[str, Any] = {}
        inspector = inspect(connection)
        existing_tables = set(inspector.get_table_names())

        if "alembic_version" in existing_tables:
            current_rev = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one_or_none()
            if current_rev:
                snapshot["_metadata"] = {"alembic_version": str(current_rev)}

        for model in MODELS_TO_MANAGE:
            table = getattr(model, "__table__")
            table_name = table.name
            if table_name not in existing_tables:
                continue

            existing_cols = inspector.get_columns(table_name)
            if not existing_cols:
                snapshot[model.__name__] = []
                continue

            model_col_types = {c.name: c.type for c in table.columns}
            reflected_table = sa.table(
                table_name,
                *(
                    sa.column(
                        col["name"], model_col_types.get(col["name"], col["type"])
                    )
                    for col in existing_cols
                ),
            )
            rows = connection.execute(select(reflected_table)).mappings().all()
            snapshot[model.__name__] = [dict(row) for row in rows]
        return snapshot

    async with db.engine.connect() as connection:
        backup_data = await connection.run_sync(_read_snapshot)

    payload = json.dumps(backup_data, default=default_serializer, indent=4)

    def _write_atomic() -> None:
        parent = os.path.dirname(os.path.abspath(output_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            prefix=".db_backup.",
            suffix=".tmp",
            dir=parent or ".",
        )
        try:
            if os.name != "nt":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, output_path)
            if os.name != "nt" and parent:
                try:
                    dir_fd = os.open(parent, os.O_RDONLY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                except OSError:
                    pass
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    await asyncio.to_thread(_write_atomic)


REQUIRED_FULL_BACKUP_TABLES = frozenset({"User", "Setting", "Server"})


def validate_backup_payload(
    backup_data: Any, *, require_full: bool = False
) -> list[str]:
    """Validate a JSON database backup payload before any destructive restore.

    Rejects non-dict payloads, payloads containing no recognized managed tables,
    incomplete full restores when ``require_full=True``, invalid ``_metadata``
    sections, malformed table row lists, and oversized passkey credential IDs.

    :returns: List of recognized managed table names present in ``backup_data``.
    """
    if not isinstance(backup_data, dict):
        raise ValueError("Invalid database backup payload: expected a JSON object.")

    metadata = backup_data.get("_metadata")
    if metadata is not None and not isinstance(metadata, dict):
        raise ValueError(
            "Invalid database backup payload: '_metadata' must be a JSON object."
        )

    managed_names = {model.__name__ for model in MODELS_TO_MANAGE}
    present_tables = [key for key in backup_data if key in managed_names]
    if not present_tables:
        raise ValueError(
            "Invalid database backup payload: no recognized database tables found."
        )

    for table_name in present_tables:
        rows = backup_data[table_name]
        if not isinstance(rows, list):
            raise ValueError(
                f"Invalid database backup payload: table '{table_name}' must be a list of records."
            )
        for idx, rec in enumerate(rows):
            if not isinstance(rec, dict):
                raise ValueError(
                    f"Invalid database backup payload: record {idx} in '{table_name}' must be an object."
                )

    oversized_passkeys = [
        rec.get("id")
        for rec in backup_data.get("PasskeyCredential", [])
        if isinstance(rec.get("credential_id"), str) and len(rec["credential_id"]) > 768
    ]
    if oversized_passkeys:
        raise ValueError(
            "Cannot restore backup: "
            f"{len(oversized_passkeys)} passkey record(s) have credential_id exceeding 768 characters."
        )

    if require_full:
        missing_required = sorted(REQUIRED_FULL_BACKUP_TABLES - set(present_tables))
        if missing_required:
            raise ValueError(
                "Incomplete database backup payload: missing required table(s): "
                f"{', '.join(missing_required)}."
            )

    return present_tables


def _dependent_child_models(
    parent_models: list[Any],
) -> list[tuple[Any, Any]]:
    """Return ``(parent_model, child_model)`` pairs where child has an FK to parent."""
    by_tablename = {m.__tablename__: m for m in MODELS_TO_MANAGE}
    parent_set = set(parent_models)
    deps: list[tuple[Any, Any]] = []
    for child in MODELS_TO_MANAGE:
        if child in parent_set:
            continue
        for fk in child.__table__.foreign_keys:
            parent = by_tablename.get(fk.column.table.name)
            if parent is not None and parent in parent_set and parent is not child:
                deps.append((parent, child))
                break
    return deps


async def restore_database(
    db: Database,
    backup_data: Dict[str, Any],
    *,
    require_full: bool = False,
) -> None:
    """Restores database records from a dictionary payload asynchronously.

    Only managed tables explicitly present in ``backup_data`` are cleared and
    replaced, leaving omitted tables untouched. Refuses to delete parent tables
    when an omitted dependent child table contains live rows (preventing
    foreign-key cascade data loss). Set ``require_full=True`` to require core
    tables (``User``, ``Setting``, ``Server``) and complete table coverage for
    populated tables before restoring.
    """
    present_tables = set(
        validate_backup_payload(backup_data, require_full=require_full)
    )
    models_to_replace = [m for m in MODELS_TO_MANAGE if m.__name__ in present_tables]
    omitted_dependents = _dependent_child_models(models_to_replace)

    async with db.session_manager() as session:
        # 0. Guard against FK cascade deletion of live rows in omitted child tables.
        if omitted_dependents:
            existing_tables = set(
                await session.run_sync(
                    lambda sync_sess: inspect(sync_sess.connection()).get_table_names()
                )
            )
            for parent_model, child_model in omitted_dependents:
                if child_model.__tablename__ not in existing_tables:
                    continue
                has_rows = (
                    await session.execute(
                        select(literal(1)).select_from(child_model.__table__).limit(1)
                    )
                ).first() is not None
                if has_rows:
                    raise ValueError(
                        f"Cannot restore '{parent_model.__name__}' without dependent table "
                        f"'{child_model.__name__}', which contains existing records."
                    )

        # 1. Delete existing data for included tables only (reverse order to respect foreign keys)
        for model in reversed(models_to_replace):
            await session.execute(delete(model))

        # 2. Insert new data
        for model in models_to_replace:
            model_name = model.__name__
            if model_name not in backup_data:
                continue

            records_data = backup_data[model_name]
            if model is models.ServerBan:
                deduped_bans: list[dict[str, Any]] = []
                seen_pairs: dict[tuple[Any, Any], int] = {}
                for rec in records_data:
                    srv_id = rec.get("server_id")
                    xuid = rec.get("xuid")
                    if srv_id is not None and xuid is not None:
                        pair = (srv_id, xuid)
                        if pair in seen_pairs:
                            existing = deduped_bans[seen_pairs[pair]]
                            new_id = rec.get("id")
                            old_id = existing.get("id")
                            if (
                                not isinstance(old_id, int)
                                or not isinstance(new_id, int)
                                or new_id >= old_id
                            ):
                                deduped_bans[seen_pairs[pair]] = rec
                            continue
                        seen_pairs[pair] = len(deduped_bans)
                    deduped_bans.append(rec)
                records_data = deduped_bans

            table_cols = getattr(model, "__table__").columns
            valid_col_names = {col.name for col in table_cols}
            new_objects = []
            for record_dict in records_data:
                row_data = {
                    k: v for k, v in record_dict.items() if k in valid_col_names
                }
                if model is models.RegistrationToken and not row_data.get(
                    "token_digest"
                ):
                    raw_token = record_dict.get("token")
                    if isinstance(raw_token, str) and raw_token:
                        row_data["token_digest"] = hashlib.sha256(
                            raw_token.encode("utf-8")
                        ).hexdigest()
                    else:
                        continue
                # Convert ISO datetime strings back to datetime objects, normalizing
                # timezone-aware columns to UTC for cross-dialect backup/restore parity.
                for col in table_cols:
                    col_name = col.name
                    if col_name in row_data and row_data[col_name] is not None:
                        is_datetime = (
                            isinstance(col.type, sa.types.DateTime)
                            or type(col.type).__name__ == "DateTime"
                        )

                        if is_datetime and isinstance(row_data[col_name], str):
                            try:
                                parsed_dt = datetime.fromisoformat(row_data[col_name])
                                if getattr(col.type, "timezone", False):
                                    if parsed_dt.tzinfo is None:
                                        parsed_dt = parsed_dt.replace(
                                            tzinfo=timezone.utc
                                        )
                                    else:
                                        parsed_dt = parsed_dt.astimezone(timezone.utc)
                                row_data[col_name] = parsed_dt
                            except ValueError:
                                pass

                new_objects.append(model(**row_data))

            session.add_all(new_objects)
        await session.flush()

        # 3. Reset PostgreSQL SERIAL/IDENTITY sequences after explicit integer PK inserts
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            for model in MODELS_TO_MANAGE:
                table = getattr(model, "__table__")
                if "id" in table.c and isinstance(table.c.id.type, sa.types.Integer):
                    table_name = table.name
                    seq_name = (
                        await session.execute(
                            text("SELECT pg_get_serial_sequence(:table_name, 'id')"),
                            {"table_name": table_name},
                        )
                    ).scalar_one_or_none()
                    if seq_name:
                        await session.execute(
                            text(
                                f"SELECT setval(:seq_name, "
                                f"COALESCE((SELECT MAX(id) FROM {table_name}), 1), "
                                f"(SELECT MAX(id) IS NOT NULL FROM {table_name}))"
                            ),
                            {"seq_name": seq_name},
                        )
        await session.commit()
