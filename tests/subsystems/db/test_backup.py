import json

from sqlalchemy import delete, func, select

from bedrock_server_manager.db.backup import (
    backup_database,
    get_current_db_revision,
    restore_database,
)
from bedrock_server_manager.db.models import Server, User


async def test_backup_and_restore_database(db, tmp_path):
    """Test backup_database creates a valid json copy and restore_database restores it accurately."""
    # Prepare initial data
    async with db.session_manager() as session:
        user = User(username="db_test_user", hashed_password="pw", role="admin")
        server = Server(server_name="db_test_server", installed_version="1.0.0")
        session.add(user)
        session.add(server)
        await session.commit()

    backup_file = tmp_path / "test_backup.json"

    # Run backup
    await backup_database(db, str(backup_file))
    assert backup_file.exists()

    # Check metadata
    metadata = json.loads(backup_file.read_text()).get("_metadata", {})
    assert isinstance(metadata, dict)
    assert metadata.get("alembic_version") == await get_current_db_revision(db.engine)

    # Delete data
    async with db.session_manager() as session:
        await session.execute(delete(User))
        await session.execute(delete(Server))
        await session.commit()

        u_count = (
            await session.execute(select(func.count()).select_from(User))
        ).scalar()
        s_count = (
            await session.execute(select(func.count()).select_from(Server))
        ).scalar()
        assert u_count == 0
        assert s_count == 0

    # Restore data
    with open(backup_file, "r") as f:
        backup_data = json.load(f)

    await restore_database(db, backup_data)

    # Verify restore
    async with db.session_manager() as session:
        u_count = (
            await session.execute(select(func.count()).select_from(User))
        ).scalar()
        s_count = (
            await session.execute(select(func.count()).select_from(Server))
        ).scalar()
        assert u_count == 1
        assert s_count == 1

        res = await session.execute(select(User))
        restored_user = res.scalars().first()
        assert restored_user.username == "db_test_user"


async def test_restore_database_missing_models(db):
    """Test restore_database ignores missing or unknown models from the payload mapping."""
    backup_data = {
        "User": [
            {"username": "missing_model_user", "hashed_password": "pw", "role": "admin"}
        ],
        "NonExistentModel": [{"foo": "bar"}],
    }

    await restore_database(db, backup_data)

    async with db.session_manager() as session:
        res = await session.execute(select(User))
        users = res.scalars().all()
        assert len(users) == 1
        assert users[0].username == "missing_model_user"


async def test_get_current_db_revision_no_engine():
    """Test get_current_db_revision returns None smoothly if no valid engine is passed."""
    res = await get_current_db_revision(None)
    assert res is None


async def test_backup_database_does_not_auto_migrate_older_schema(
    tmp_path, ephemeral_db_target
):
    """backup_database must read existing tables without auto-upgrading a 4.0 DB."""
    from pathlib import Path

    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module
    from bedrock_server_manager.db.database import Database

    with ephemeral_db_target("bsm_v40_bak") as target:
        config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
        config.set_main_option("skip_logging_config", "true")
        config.set_main_option("sqlalchemy.url", target.sync_url.replace("%", "%%"))
        sync_engine = create_engine(target.sync_url)
        try:
            with sync_engine.begin() as conn:
                config.attributes["connection"] = conn
                command.upgrade(config, "e4d63b721a90")
                legacy_users = sa.table(
                    "users",
                    sa.column("username", sa.String(80)),
                    sa.column("hashed_password", sa.String(255)),
                    sa.column("role", sa.String(50)),
                    sa.column("is_active", sa.Boolean()),
                )
                conn.execute(
                    legacy_users.insert().values(
                        username="v40_admin",
                        hashed_password="hash",
                        role="admin",
                        is_active=True,
                    )
                )
        finally:
            sync_engine.dispose()

        db = Database(target.async_url)
        db.initialize()
        try:
            out_path = tmp_path / "v40_backup.json"
            await backup_database(db, str(out_path))
            assert await get_current_db_revision(db.engine) == "e4d63b721a90"
            payload = json.loads(out_path.read_text())
            assert payload["_metadata"]["alembic_version"] == "e4d63b721a90"
            assert len(payload["User"]) == 1
            assert payload["User"][0]["username"] == "v40_admin"
            assert "PasskeyCredential" not in payload
        finally:
            await db.shutdown()


async def test_restore_database_ignores_dropped_columns(db):
    """restore_database should ignore columns removed in newer schemas (e.g. users.last_seen)."""
    backup_data = {
        "User": [
            {
                "username": "legacy_backup_user",
                "hashed_password": "pw",
                "role": "admin",
                "last_seen": "2026-01-01T00:00:00+00:00",
            }
        ],
    }

    await restore_database(db, backup_data)

    async with db.session_manager() as session:
        user = (
            await session.execute(
                select(User).where(User.username == "legacy_backup_user")
            )
        ).scalar_one()
        assert user.role == "admin"


async def test_restore_database_normalizes_naive_and_aware_iso_datetimes(db):
    """Cross-dialect backups with naive (SQLite/MariaDB) or aware (PostgreSQL) ISO timestamps restore cleanly."""
    from bedrock_server_manager.db.models import AuditLog

    backup_data = {
        "AuditLog": [
            {
                "id": 1,
                "action": "from_sqlite_naive",
                "timestamp": "2026-06-15T12:30:00",
                "details": {"source": "sqlite"},
            },
            {
                "id": 2,
                "action": "from_postgres_aware",
                "timestamp": "2026-06-15T14:30:00+02:00",
                "details": {"source": "postgresql"},
            },
        ],
    }

    await restore_database(db, backup_data)

    async with db.session_manager() as session:
        rows = (
            (await session.execute(select(AuditLog).order_by(AuditLog.id.asc())))
            .scalars()
            .all()
        )
        assert len(rows) == 2
        assert rows[0].action == "from_sqlite_naive"
        assert rows[1].action == "from_postgres_aware"
        assert rows[0].timestamp is not None
        assert rows[1].timestamp is not None
        assert rows[0].timestamp.replace(tzinfo=None) == rows[1].timestamp.replace(
            tzinfo=None
        )


async def test_restore_database_handles_4_0_tokens_and_duplicate_bans(db):
    """Restoring a 4.0 JSON backup hashes legacy plaintext tokens and deduplicates bans."""
    import hashlib

    from bedrock_server_manager.db.models import RegistrationToken, ServerBan

    raw_token = "legacy-4-0-invite-token"
    expected_digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    backup_data = {
        "Server": [{"id": 1, "server_name": "legacy_srv"}],
        "ServerBan": [
            {
                "id": 20,
                "server_id": 1,
                "player_name": "NewName",
                "xuid": "xuid_dup",
                "reason": "new",
            },
            {
                "id": 10,
                "server_id": 1,
                "player_name": "OldName",
                "xuid": "xuid_dup",
                "reason": "old",
            },
        ],
        "RegistrationToken": [
            {"id": 1, "token": raw_token, "role": "user", "expires": 2000000000},
            {"id": 2, "token": None, "role": "user", "expires": 2000000000},
        ],
    }

    await restore_database(db, backup_data)

    async with db.session_manager() as session:
        tokens = (await session.execute(select(RegistrationToken))).scalars().all()
        assert len(tokens) == 1
        assert tokens[0].token_digest == expected_digest

        bans = (await session.execute(select(ServerBan))).scalars().all()
        assert len(bans) == 1
        assert bans[0].id == 20
        assert bans[0].player_name == "NewName"
        assert bans[0].reason == "new"


async def test_restore_database_rejects_oversized_passkey_without_wiping_db(
    db,
):
    """Oversized passkey credential_id in a backup must fail before wiping existing data."""
    import pytest

    async with db.session_manager() as session:
        session.add(
            User(username="existing_keeper", hashed_password="pw", role="admin")
        )
        await session.commit()

    bad_backup = {
        "User": [],
        "PasskeyCredential": [
            {
                "id": "pk1",
                "owner_id": "owner1",
                "credential_id": "x" * 800,
                "public_key": "pub",
                "sign_count": 0,
                "name": "huge",
                "transports": [],
                "created_at": 1,
            }
        ],
    }

    with pytest.raises(ValueError, match="exceeding 768 characters"):
        await restore_database(db, bad_backup)

    async with db.session_manager() as session:
        keeper = (
            await session.execute(
                select(User).where(User.username == "existing_keeper")
            )
        ).scalar_one_or_none()
        assert keeper is not None


async def test_backup_and_restore_preserves_datetime_and_fk_rows(db, tmp_path):
    """Backup and restore preserve DateTime columns and parent/child FK rows (User -> AuditLog)."""
    from datetime import datetime, timezone

    from bedrock_server_manager.db.models import AuditLog

    ts = datetime(2026, 5, 1, 12, 30, 0, tzinfo=timezone.utc)
    async with db.session_manager() as session:
        user = User(username="audit_owner", hashed_password="pw", role="admin")
        session.add(user)
        await session.flush()
        session.add(AuditLog(user_id=user.id, action="TEST_BACKUP", timestamp=ts))
        await session.commit()

    backup_file = tmp_path / "datetime_backup.json"
    await backup_database(db, str(backup_file))
    raw = json.loads(backup_file.read_text(encoding="utf-8"))
    assert len(raw["AuditLog"]) == 1

    async with db.session_manager() as session:
        await session.execute(delete(AuditLog))
        await session.execute(delete(User))
        await session.commit()

    await restore_database(db, raw)

    async with db.session_manager() as session:
        restored = (await session.execute(select(AuditLog))).scalars().first()
        assert restored is not None
        assert restored.action == "TEST_BACKUP"
        assert isinstance(restored.timestamp, datetime)
        assert restored.timestamp.replace(tzinfo=None) == ts.replace(tzinfo=None)
