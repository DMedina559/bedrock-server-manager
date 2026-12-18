from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from bedrock_server_manager.db.database import Database


async def test_database_initialization_with_url():
    database = Database(db_url="sqlite+aiosqlite:///:memory:")
    database.initialize()
    try:
        assert isinstance(database.engine, AsyncEngine)
        assert database.SessionLocal is not None
        assert not database._tables_created
    finally:
        await database.shutdown()


async def test_session_manager_uses_migrated_schema(db):
    async with db.session_manager() as session:
        assert isinstance(session, AsyncSession)
        version = (
            await session.execute(text("SELECT version_num FROM alembic_version"))
        ).scalar_one()
        assert version
        tables = await session.run_sync(
            lambda sync: inspect(sync.bind).get_table_names()
        )
        assert {
            "users",
            "servers",
            "alembic_version",
            "schedules",
            "schedule_runs",
        }.issubset(tables)


async def test_real_migrations_are_idempotent_and_persist_on_reopen(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'migration.db'}"
    versions = []
    for _ in range(2):
        database = Database(url)
        database.initialize()
        try:
            async with database.session_manager() as session:
                versions.append(
                    (
                        await session.execute(
                            text("SELECT version_num FROM alembic_version")
                        )
                    ).scalar_one()
                )
            await database._ensure_tables_created()
        finally:
            await database.shutdown()
    assert versions[0] == versions[1]


async def test_unreadable_migration_head_does_not_mark_schema_ready(
    tmp_path, monkeypatch
):
    import pytest
    from alembic.script import ScriptDirectory

    from bedrock_server_manager.error import ConfigurationError

    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'head.db'}")
    database.initialize()
    try:
        async with database.session_manager():
            pass
        database._tables_created = False

        def missing(*args, **kwargs):
            raise FileNotFoundError("migration resources missing")

        with monkeypatch.context() as fault:
            fault.setattr(ScriptDirectory, "from_config", missing)
            with pytest.raises(ConfigurationError):
                async with database.session_manager():
                    pass
            assert not database._tables_created
        async with database.session_manager():
            pass
        assert database._tables_created
    finally:
        await database.shutdown()


def test_migration_urls_select_declared_sync_drivers():
    from sqlalchemy.engine import make_url

    cases = {
        "sqlite:///test.db": "sqlite:///test.db",
        "postgresql://localhost/test": "postgresql+psycopg://localhost/test",
        "postgresql+asyncpg://localhost/test": "postgresql+psycopg://localhost/test",
        "mysql://localhost/test": "mysql+pymysql://localhost/test",
        "mariadb+aiomysql://localhost/test": "mariadb+pymysql://localhost/test",
    }
    for source, expected in cases.items():
        actual = Database(source)._get_sync_db_url()
        assert actual == expected
        assert not make_url(actual).get_dialect().is_async


def test_access_migration_preserves_accounts_servers_and_identity(tmp_path):
    """Upgrade populated databases, reopen idempotently, and support downgrade."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module

    config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    config.set_main_option("skip_logging_config", "true")
    engine = create_engine(f"sqlite:///{tmp_path / 'access-migration.db'}")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "f72c401a908b")
        connection.execute(
            text(
                "INSERT INTO users (username, hashed_password, role, is_active) VALUES ('existing', 'hash', 'user', 1)"
            )
        )
        connection.execute(
            text("INSERT INTO servers (server_name) VALUES ('existing-server')")
        )
        command.upgrade(config, "head")
        assert (
            connection.execute(text("SELECT auth_revision FROM users")).scalar_one()
            == 0
        )
        for table in (
            "login_sessions",
            "account_security",
            "auth_throttle",
            "auth_security_events",
            "trusted_devices",
            "passkey_credentials",
            "passkey_challenges",
        ):
            assert (
                connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
                == 0
            )
        connection.execute(
            text(
                "INSERT INTO integration_tokens (id, owner_id, name, digest, permissions, created_at, expires_at) "
                "VALUES ('forever', 'owner', 'test', 'hash', '[]', 1, NULL)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO login_sessions (id, owner_id, name, user_agent, ip_address, created_at, last_seen_at, expires_at, verified_at) "
                "VALUES (:id, :owner, 'old login', 'test', '127.0.0.1', 1, 1, 9999999999, 1)"
            ),
            {"id": "a" * 32, "owner": "b" * 32},
        )
        assert connection.execute(
            text("SELECT authentication_method, factor_verified FROM login_sessions")
        ).one() == ("unknown", 0)
        assert (
            connection.execute(
                text("SELECT expires_at FROM integration_tokens WHERE id='forever'")
            ).scalar_one()
            is None
        )
        identity = connection.execute(text("SELECT access_id FROM users")).scalar_one()
        assert len(identity) == 32
        assert (
            len(connection.execute(text("SELECT access_id FROM servers")).scalar_one())
            == 32
        )
        command.upgrade(config, "head")
        assert (
            connection.execute(text("SELECT access_id FROM users")).scalar_one()
            == identity
        )
        command.downgrade(config, "f72c401a908b")
        assert (
            connection.execute(text("SELECT username FROM users")).scalar_one()
            == "existing"
        )
        assert (
            connection.execute(text("SELECT server_name FROM servers")).scalar_one()
            == "existing-server"
        )
    engine.dispose()


async def test_sqlite_close_then_repeated_stop_does_not_leak_future_errors():
    """aiosqlite clears its connection before invoking the patched stop hook."""
    import asyncio
    import gc

    database = Database("sqlite+aiosqlite:///:memory:")
    database.initialize()
    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    errors = []
    loop.set_exception_handler(lambda _loop, context: errors.append(context))
    try:
        async with database.engine.connect() as connection:
            adapted = await connection.get_raw_connection()
            raw = adapted.driver_connection
            await connection.execute(text("SELECT 1"))
        await raw.close()
        stopped = raw.stop()
        assert raw.stop() is stopped
        if stopped is not None:
            await stopped
        await database.shutdown()
        gc.collect()
        await asyncio.sleep(0)
        assert errors == []
    finally:
        await database.shutdown()
        loop.set_exception_handler(previous_handler)


def test_registration_token_digest_migration_upgrades_plaintext_and_downgrades_safely(
    tmp_path,
):
    import hashlib
    import time
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module

    config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    config.set_main_option("skip_logging_config", "true")
    engine = create_engine(f"sqlite:///{tmp_path / 'registration-migration.db'}")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        # 1. Upgrade to revision prior to digest storage
        command.upgrade(config, "f72c401a908b")
        insert = text(
            "INSERT INTO registration_tokens (id, token, role, expires) VALUES (:id, :token, :role, :expires)"
        )
        raw_token = "legacy_secret_invite_123"
        expected_digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        connection.execute(
            insert,
            {
                "id": 1,
                "token": raw_token,
                "role": "user",
                "expires": int(time.time()) + 3600,
            },
        )

        # 2. Upgrade to head (g83c712e49a0)
        command.upgrade(config, "head")

        # 3. Verify column is token_digest and plaintext token is gone
        row = connection.execute(
            text("SELECT id, token_digest, role FROM registration_tokens WHERE id=1")
        ).fetchone()
        assert row is not None
        assert row[1] == expected_digest
        assert row[2] == "user"

        columns = [
            col["name"]
            for col in inspect(connection).get_columns("registration_tokens")
        ]
        assert "token_digest" in columns
        assert "token" not in columns
        indexes = inspect(connection).get_indexes("registration_tokens")
        digest_indexes = [
            item for item in indexes if item["column_names"] == ["token_digest"]
        ]
        assert len(digest_indexes) == 1
        assert digest_indexes[0]["unique"]
        assert not any(
            item["column_names"] == ["token_digest"]
            for item in inspect(connection).get_unique_constraints(
                "registration_tokens"
            )
        )

        # 4. Downgrade back to f72c401a908b and verify columns
        command.downgrade(config, "f72c401a908b")
        columns_downgraded = [
            col["name"]
            for col in inspect(connection).get_columns("registration_tokens")
        ]
        assert "token" in columns_downgraded
        assert "token_digest" not in columns_downgraded

        # Downgrade cannot recover one-way secrets: invitations are invalidated.
        assert (
            connection.execute(
                text("SELECT token FROM registration_tokens WHERE id=1")
            ).scalar_one()
            is None
        )

        # 5. Upgrade back to head removes those unusable legacy rows.
        command.upgrade(config, "head")
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM registration_tokens")
            ).scalar_one()
            == 0
        )
    engine.dispose()


def test_baseline_4_0_to_head_and_base_round_trip(tmp_path):
    """Verify the squashed 4.0 baseline upgrades cleanly to head and downgrades to base."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module

    config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    config.set_main_option("skip_logging_config", "true")
    script = ScriptDirectory.from_config(config)
    assert script.get_bases() == ["e4d63b721a90"]

    engine = create_engine(f"sqlite:///{tmp_path / 'baseline-roundtrip.db'}")
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            insp = inspect(connection)

            ban_fks = insp.get_foreign_keys("server_bans")
            assert any(
                fk["constrained_columns"] == ["server_id"]
                and fk.get("options", {}).get("ondelete") == "CASCADE"
                for fk in ban_fks
            )
            audit_fks = insp.get_foreign_keys("audit_logs")
            assert any(
                fk["constrained_columns"] == ["user_id"]
                and fk.get("options", {}).get("ondelete") == "SET NULL"
                for fk in audit_fks
            )
            sched_indexes = {idx["name"] for idx in insp.get_indexes("schedule_runs")}
            assert "ix_schedule_runs_schedule_started_run" in sched_indexes

            command.downgrade(config, "base")
            remaining = set(inspect(connection).get_table_names()) - {"alembic_version"}
            assert remaining == set()

            command.upgrade(config, "head")
            assert "users" in inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_h94d823f5ab1_reconciles_4_1_passkey_drift_and_duplicate_bans(tmp_path):
    """Existing 4.1.x DBs with credential_id(1400), duplicate UQ, and duplicate bans upgrade cleanly."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module

    config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    config.set_main_option("skip_logging_config", "true")
    engine = create_engine(f"sqlite:///{tmp_path / 'reconcile-4-1.db'}")
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "g83c712e49a0")
            # Simulate 4.1.x passkey_credentials table with String(1400) + inline UNIQUE
            connection.execute(text("DROP TABLE passkey_credentials"))
            connection.execute(text("""
                    CREATE TABLE passkey_credentials (
                        id VARCHAR(32) PRIMARY KEY,
                        owner_id VARCHAR(32) NOT NULL,
                        credential_id VARCHAR(1400) NOT NULL UNIQUE,
                        public_key TEXT NOT NULL,
                        sign_count INTEGER NOT NULL DEFAULT 0,
                        name VARCHAR(100) NOT NULL,
                        transports JSON NOT NULL,
                        aaguid VARCHAR(64),
                        user_verified BOOLEAN NOT NULL DEFAULT 0,
                        backup_eligible BOOLEAN NOT NULL DEFAULT 0,
                        backup_state BOOLEAN NOT NULL DEFAULT 0,
                        created_at INTEGER NOT NULL,
                        last_used_at INTEGER,
                        revoked_at INTEGER
                    )
                    """))
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX ix_passkey_credentials_credential_id "
                    "ON passkey_credentials (credential_id)"
                )
            )
            # Insert duplicate (server_id, xuid) bans
            connection.execute(
                text(
                    "INSERT INTO servers (id, server_name, access_id) VALUES (1, 'srv', 'a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO server_bans (id, server_id, player_name, xuid) VALUES (1, 1, 'p1', 'x1'), (2, 1, 'p1_new', 'x1')"
                )
            )

            command.upgrade(config, "head")
            insp = inspect(connection)

            # Duplicate ban deduplicated, keeping latest id=2
            remaining_bans = connection.execute(
                text("SELECT id, player_name FROM server_bans")
            ).fetchall()
            assert remaining_bans == [(2, "p1_new")]

            # passkey_credentials.credential_id narrowed to 768 with no duplicate UQ constraint
            cred_col = next(
                c
                for c in insp.get_columns("passkey_credentials")
                if c["name"] == "credential_id"
            )
            assert cred_col["type"].length == 768
            assert not any(
                uq["column_names"] == ["credential_id"]
                for uq in insp.get_unique_constraints("passkey_credentials")
            )
    finally:
        engine.dispose()


async def test_ensure_tables_created_before_initialize_and_rejects_unstamped_db(
    tmp_path,
):
    import sqlite3

    import pytest

    from bedrock_server_manager.error import ConfigurationError

    # 1. Calling _ensure_tables_created() directly before initialize() must not raise AttributeError
    fresh_db = Database(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")
    try:
        await fresh_db._ensure_tables_created()
        assert fresh_db._tables_created is True
    finally:
        await fresh_db.shutdown()
        assert fresh_db._tables_created is False

    # 2. Existing unstamped DB with users table must raise ConfigurationError instead of crashing in Alembic
    unstamped_path = tmp_path / "unstamped.db"
    with sqlite3.connect(unstamped_path) as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
    unstamped_db = Database(f"sqlite+aiosqlite:///{unstamped_path}")
    unstamped_db.initialize()
    try:
        with pytest.raises(ConfigurationError, match="missing Alembic revision"):
            await unstamped_db._ensure_tables_created()
    finally:
        await unstamped_db.shutdown()
