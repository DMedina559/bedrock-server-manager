import json

from sqlalchemy import delete, func, select

from bedrock_server_manager.db.backup import (
    backup_database,
    get_current_db_revision,
    restore_database,
)
from bedrock_server_manager.db.models import Server, User


async def test_backup_and_restore_database(app_context, tmp_path):
    """Test backup_database creates a valid json copy and restore_database restores it accurately."""
    # Prepare initial data
    async with app_context.db.session_manager() as session:
        user = User(username="db_test_user", hashed_password="pw", role="admin")
        server = Server(server_name="db_test_server", installed_version="1.0.0")
        session.add(user)
        session.add(server)
        await session.commit()

    backup_file = tmp_path / "test_backup.json"

    # Run backup
    await backup_database(app_context.db, str(backup_file))
    assert backup_file.exists()

    # Check metadata
    metadata = json.loads(backup_file.read_text()).get("_metadata", {})
    assert isinstance(metadata, dict)
    assert "alembic_version" in metadata or len(metadata) == 0

    # Delete data
    async with app_context.db.session_manager() as session:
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

    await restore_database(app_context.db, backup_data)

    # Verify restore
    async with app_context.db.session_manager() as session:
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


async def test_restore_database_missing_models(app_context):
    """Test restore_database ignores missing or unknown models from the payload mapping."""
    backup_data = {
        "User": [
            {"username": "missing_model_user", "hashed_password": "pw", "role": "admin"}
        ],
        "NonExistentModel": [{"foo": "bar"}],
    }

    await restore_database(app_context.db, backup_data)

    async with app_context.db.session_manager() as session:
        res = await session.execute(select(User))
        users = res.scalars().all()
        assert len(users) == 1
        assert users[0].username == "missing_model_user"


async def test_get_current_db_revision_no_engine():
    """Test get_current_db_revision returns None smoothly if no valid engine is passed."""
    res = await get_current_db_revision(None)
    assert res is None


async def test_backup_database_does_not_auto_migrate_older_schema(tmp_path):
    """backup_database must read existing tables without auto-upgrading a 4.0 DB."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    import bedrock_server_manager.db.database as database_module
    from bedrock_server_manager.db.database import Database

    db_path = tmp_path / "v40.db"
    config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    config.set_main_option("skip_logging_config", "true")
    sync_engine = create_engine(f"sqlite:///{db_path}")
    try:
        with sync_engine.begin() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "e4d63b721a90")
            conn.execute(
                text(
                    "INSERT INTO users (username, hashed_password, role, is_active) "
                    "VALUES ('v40_admin', 'hash', 'admin', 1)"
                )
            )
    finally:
        sync_engine.dispose()

    db = Database(f"sqlite+aiosqlite:///{db_path}")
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


async def test_restore_database_ignores_dropped_columns(app_context):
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

    await restore_database(app_context.db, backup_data)

    async with app_context.db.session_manager() as session:
        user = (
            await session.execute(
                select(User).where(User.username == "legacy_backup_user")
            )
        ).scalar_one()
        assert user.role == "admin"
