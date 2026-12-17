import json
import os
from datetime import datetime
from typing import Any, Dict, Optional, cast

import aiofiles
from sqlalchemy import Connection, delete, inspect, select, text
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
    models.AuditLog,
    models.DiagnosticHistoryRow,
    models.Schedule,
    models.ScheduleRun,
    models.AccessRevision,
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
            from sqlalchemy import text

            result = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one_or_none()
            return cast(Optional[str], result)
        return None

    async with engine.connect() as connection:
        return cast(Optional[str], await connection.run_sync(_get_rev))


async def backup_database(db: Database, output_path: str) -> None:
    """Backups all database records to a JSON file asynchronously."""
    backup_data: Dict[str, Any] = {}

    async with db.session_manager() as session:
        current_rev = await get_current_db_revision(db.engine)
        if current_rev:
            backup_data["_metadata"] = {"alembic_version": current_rev}

        for model in MODELS_TO_MANAGE:
            model_name = model.__name__
            result = await session.execute(select(model))
            records = result.scalars().all()
            model_data = []
            table_cols = getattr(model, "__table__").columns
            for record in records:
                record_dict = {c.name: getattr(record, c.name) for c in table_cols}
                model_data.append(record_dict)
            backup_data[model_name] = model_data

    async with aiofiles.open(output_path, "w", encoding="utf-8") as f:
        await f.write(json.dumps(backup_data, default=default_serializer, indent=4))
    if os.name != "nt":
        os.chmod(output_path, 0o600)


async def restore_database(db: Database, backup_data: Dict[str, Any]) -> None:
    """Restores database records from a dictionary payload asynchronously. Wipes existing data!"""
    import sqlalchemy

    async with db.session_manager() as session:
        # 1. Delete existing data (reverse order to respect foreign keys)
        for model in reversed(MODELS_TO_MANAGE):
            await session.execute(delete(model))

        # 2. Insert new data
        for model in MODELS_TO_MANAGE:
            model_name = model.__name__
            if model_name not in backup_data:
                continue

            records_data = backup_data[model_name]
            table_cols = getattr(model, "__table__").columns
            new_objects = []
            for record_dict in records_data:
                row_data = dict(record_dict)
                # Convert ISO datetime strings back to datetime objects
                for col in table_cols:
                    col_name = col.name
                    if col_name in row_data and row_data[col_name] is not None:
                        is_datetime = (
                            isinstance(col.type, sqlalchemy.types.DateTime)
                            or type(col.type).__name__ == "DateTime"
                        )

                        if is_datetime and isinstance(row_data[col_name], str):
                            try:
                                row_data[col_name] = datetime.fromisoformat(
                                    row_data[col_name]
                                )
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
                if "id" in table.c and isinstance(
                    table.c.id.type, sqlalchemy.types.Integer
                ):
                    table_name = table.name
                    await session.execute(
                        text(
                            f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "
                            f"COALESCE((SELECT MAX(id) FROM {table_name}), 1), "
                            f"(SELECT MAX(id) IS NOT NULL FROM {table_name}))"
                        )
                    )
        await session.commit()
