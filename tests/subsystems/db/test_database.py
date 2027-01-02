import sqlalchemy as sa
from alembic import command
from alembic.config import Config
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
            "execution_groups",
            "target_executions",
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
    ephemeral_db_target, monkeypatch
):
    import pytest
    from alembic.script import ScriptDirectory

    from bedrock_server_manager.error import ConfigurationError

    with ephemeral_db_target("bsm_head") as target:
        database = Database(target.async_url)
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
        "postgres://localhost/test": "postgresql+psycopg://localhost/test",
        "postgresql://localhost/test": "postgresql+psycopg://localhost/test",
        "postgresql+asyncpg://localhost/test": "postgresql+psycopg://localhost/test",
        "mysql://localhost/test": "mysql+pymysql://localhost/test",
        "mariadb+aiomysql://localhost/test": "mariadb+pymysql://localhost/test",
    }
    for source, expected in cases.items():
        actual = Database(source)._get_sync_db_url()
        assert actual == expected
        assert not make_url(actual).get_dialect().is_async

    assert (
        Database("postgres://localhost/test")._get_db_url()
        == "postgresql+asyncpg://localhost/test"
    )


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
    assert script.get_current_head() == "h94d823f5ab1"

    engine = create_engine(f"sqlite:///{tmp_path / 'baseline-roundtrip.db'}")
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            insp = inspect(connection)

            marker = next(
                column
                for column in insp.get_columns("marketplace_sources")
                if column["name"] == "credential_revision"
            )
            assert marker["nullable"]
            assert marker["type"].length == 32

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
            group_indexes = {
                idx["name"] for idx in insp.get_indexes("execution_groups")
            }
            assert "ix_execution_groups_schedule_created_group" in group_indexes
            target_indexes = {
                idx["name"] for idx in insp.get_indexes("target_executions")
            }
            assert "ix_target_executions_group_seq" in target_indexes

            command.downgrade(config, "base")
            remaining = set(inspect(connection).get_table_names()) - {"alembic_version"}
            assert remaining == set()

            command.upgrade(config, "head")
            assert "users" in inspect(connection).get_table_names()
    finally:
        engine.dispose()


def test_h94d823f5ab1_preserves_existing_marketplace_sources(ephemeral_db_target):
    """An existing source table gains the nullable marker without losing records."""
    from datetime import datetime, timezone
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module
    from bedrock_server_manager.db.models import Base

    with ephemeral_db_target("bsm_mp_upg") as target:
        config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
        config.set_main_option("skip_logging_config", "true")
        config.set_main_option("sqlalchemy.url", target.sync_url.replace("%", "%%"))
        engine = create_engine(target.sync_url)
        try:
            with engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "g83c712e49a0")

                Base.metadata.tables["marketplace_sources"].create(connection)
                connection.execute(
                    text(
                        "ALTER TABLE marketplace_sources DROP COLUMN credential_revision"
                    )
                )
                mp_tbl = sa.table(
                    "marketplace_sources",
                    sa.column("id", sa.String(36)),
                    sa.column("name", sa.String(120)),
                    sa.column("source_type", sa.String(32)),
                    sa.column("mode", sa.String(32)),
                    sa.column("location", sa.String(1024)),
                    sa.column("enabled", sa.Boolean()),
                    sa.column("allow_insecure", sa.Boolean()),
                    sa.column("has_credentials", sa.Boolean()),
                    sa.column("created_at", sa.DateTime(timezone=True)),
                    sa.column("updated_at", sa.DateTime(timezone=True)),
                )
                now = datetime.now(timezone.utc)
                connection.execute(
                    mp_tbl.insert().values(
                        id="existing",
                        name="Existing",
                        source_type="github",
                        mode="catalog",
                        location="example/repo",
                        enabled=True,
                        allow_insecure=False,
                        has_credentials=True,
                        created_at=now,
                        updated_at=now,
                    )
                )

                command.upgrade(config, "head")
                record = connection.execute(text("""
                    SELECT name, has_credentials, credential_revision
                    FROM marketplace_sources WHERE id = 'existing'
                """)).one()
                assert (record[0], bool(record[1]), record[2]) == (
                    "Existing",
                    True,
                    None,
                )
                assert (
                    connection.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar_one()
                    == "h94d823f5ab1"
                )
        finally:
            engine.dispose()


def test_h94d823f5ab1_reconciles_4_1_passkey_drift_and_duplicate_bans(
    ephemeral_db_target,
):
    """Existing 4.1.x DBs with credential_id(1400), duplicate UQ, and duplicate bans upgrade cleanly."""
    from pathlib import Path

    import pytest
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module

    with ephemeral_db_target("bsm_rec41") as target:
        if target.dialect in ("mysql", "mariadb"):
            pytest.skip(
                "MariaDB/MySQL utf8mb4 index limit (3072B) prevents creating a 4.1 VARCHAR(1400) UNIQUE column"
            )
        config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
        config.set_main_option("skip_logging_config", "true")
        config.set_main_option("sqlalchemy.url", target.sync_url.replace("%", "%%"))
        engine = create_engine(target.sync_url)
        try:
            with engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "g83c712e49a0")
                # Simulate 4.1.x passkey_credentials table with String(1400) + inline UNIQUE
                connection.execute(text("DROP TABLE passkey_credentials"))
                legacy_meta = sa.MetaData()
                sa.Table(
                    "passkey_credentials",
                    legacy_meta,
                    sa.Column("id", sa.String(32), primary_key=True),
                    sa.Column("owner_id", sa.String(32), nullable=False),
                    sa.Column(
                        "credential_id", sa.String(1400), nullable=False, unique=True
                    ),
                    sa.Column("public_key", sa.Text(), nullable=False),
                    sa.Column(
                        "sign_count", sa.Integer(), nullable=False, server_default="0"
                    ),
                    sa.Column("name", sa.String(100), nullable=False),
                    sa.Column("transports", sa.JSON(), nullable=False),
                    sa.Column("aaguid", sa.String(64), nullable=True),
                    sa.Column(
                        "user_verified",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    ),
                    sa.Column(
                        "backup_eligible",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    ),
                    sa.Column(
                        "backup_state",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    ),
                    sa.Column("created_at", sa.Integer(), nullable=False),
                    sa.Column("last_used_at", sa.Integer(), nullable=True),
                    sa.Column("revoked_at", sa.Integer(), nullable=True),
                )
                legacy_meta.create_all(connection)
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
    ephemeral_db_target,
):
    import pytest
    from sqlalchemy import create_engine

    from bedrock_server_manager.error import ConfigurationError

    # 1. Calling _ensure_tables_created() directly before initialize() must not raise AttributeError
    with ephemeral_db_target("bsm_fresh") as target:
        fresh_db = Database(target.async_url)
        try:
            await fresh_db._ensure_tables_created()
            assert fresh_db._tables_created is True
        finally:
            await fresh_db.shutdown()
            assert fresh_db._tables_created is False

    # 2. Existing unstamped DB with users table must raise ConfigurationError instead of crashing in Alembic
    with ephemeral_db_target("bsm_unstamped") as target:
        sync_engine = create_engine(target.sync_url)
        try:
            with sync_engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(80))"
                    )
                )
        finally:
            sync_engine.dispose()
        unstamped_db = Database(target.async_url)
        unstamped_db.initialize()
        try:
            with pytest.raises(ConfigurationError, match="missing Alembic revision"):
                await unstamped_db._ensure_tables_created()
        finally:
            await unstamped_db.shutdown()

    # 3. Existing DB stamped at a removed pre-4.0 revision must raise clear ConfigurationError
    with ephemeral_db_target("bsm_pre40") as target:
        sync_engine = create_engine(target.sync_url)
        try:
            with sync_engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(80))"
                    )
                )
                conn.execute(
                    text(
                        "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO alembic_version (version_num) VALUES ('7fedd71b1a1a')"
                    )
                )
        finally:
            sync_engine.dispose()
        pre40_db = Database(target.async_url)
        pre40_db.initialize()
        try:
            with pytest.raises(
                ConfigurationError, match="pre-4.0 revision '7fedd71b1a1a'"
            ):
                await pre40_db._ensure_tables_created()
        finally:
            await pre40_db.shutdown()


def test_migrated_schema_matches_orm_metadata_with_zero_drift(tmp_path):
    """Alembic head must match SQLAlchemy Base.metadata with zero autogenerate diff."""
    from pathlib import Path

    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module
    from bedrock_server_manager.db.models import Base

    config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    config.set_main_option("skip_logging_config", "true")
    engine = create_engine(f"sqlite:///{tmp_path / 'parity.db'}")
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            ctx = MigrationContext.configure(connection)
            assert compare_metadata(ctx, Base.metadata) == []
    finally:
        engine.dispose()


def test_schema_convergence_across_fresh_4_0_and_4_1_upgrades(tmp_path):
    """Fresh head, 4.0->head, and 4.1->head databases must converge to identical schemas."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module

    def _fingerprint(connection):
        insp = inspect(connection)
        tables = sorted(t for t in insp.get_table_names() if t != "alembic_version")
        result = {}
        for tbl in tables:
            cols = [
                (c["name"], str(c["type"]), bool(c["nullable"]))
                for c in insp.get_columns(tbl)
            ]
            idxs = sorted(
                (i["name"], tuple(i["column_names"]), bool(i["unique"]))
                for i in insp.get_indexes(tbl)
            )
            fks = sorted(
                (
                    tuple(fk["constrained_columns"]),
                    fk["referred_table"],
                    tuple(fk["referred_columns"]),
                    fk.get("options", {}).get("ondelete"),
                )
                for fk in insp.get_foreign_keys(tbl)
            )
            result[tbl] = {"cols": cols, "idxs": idxs, "fks": fks}
        return result

    config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    config.set_main_option("skip_logging_config", "true")

    fingerprints = {}
    for label, steps in (
        ("fresh", ["head"]),
        ("from_4_0", ["e4d63b721a90", "head"]),
        ("from_4_1", ["g83c712e49a0", "head"]),
    ):
        engine = create_engine(f"sqlite:///{tmp_path / f'{label}.db'}")
        try:
            with engine.begin() as conn:
                config.attributes["connection"] = conn
                for target in steps:
                    command.upgrade(config, target)
                fingerprints[label] = _fingerprint(conn)
        finally:
            engine.dispose()

    assert fingerprints["fresh"] == fingerprints["from_4_0"]
    assert fingerprints["fresh"] == fingerprints["from_4_1"]


def test_h94d823f5ab1_rejects_oversized_passkey_credentials(ephemeral_db_target):
    """Narrowing credential_id to 768 must fail clearly if an existing 4.1 row exceeds 768 chars."""
    from pathlib import Path

    import pytest
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module

    with ephemeral_db_target("bsm_bigpk") as target:
        if target.dialect in ("mysql", "mariadb"):
            pytest.skip(
                "MariaDB/MySQL utf8mb4 index limit (3072B) prevents creating a 4.1 VARCHAR(1400) UNIQUE column"
            )
        config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
        config.set_main_option("skip_logging_config", "true")
        config.set_main_option("sqlalchemy.url", target.sync_url.replace("%", "%%"))
        engine = create_engine(target.sync_url)
        try:
            with engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "g83c712e49a0")
                connection.execute(text("DROP TABLE passkey_credentials"))
                legacy_meta = sa.MetaData()
                pk_tbl = sa.Table(
                    "passkey_credentials",
                    legacy_meta,
                    sa.Column("id", sa.String(32), primary_key=True),
                    sa.Column("owner_id", sa.String(32), nullable=False),
                    sa.Column(
                        "credential_id", sa.String(1400), nullable=False, unique=True
                    ),
                    sa.Column("public_key", sa.Text(), nullable=False),
                    sa.Column(
                        "sign_count", sa.Integer(), nullable=False, server_default="0"
                    ),
                    sa.Column("name", sa.String(100), nullable=False),
                    sa.Column("transports", sa.JSON(), nullable=False),
                    sa.Column("aaguid", sa.String(64), nullable=True),
                    sa.Column(
                        "user_verified",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    ),
                    sa.Column(
                        "backup_eligible",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    ),
                    sa.Column(
                        "backup_state",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.false(),
                    ),
                    sa.Column("created_at", sa.Integer(), nullable=False),
                    sa.Column("last_used_at", sa.Integer(), nullable=True),
                    sa.Column("revoked_at", sa.Integer(), nullable=True),
                )
                legacy_meta.create_all(connection)
                connection.execute(
                    pk_tbl.insert().values(
                        id="pk1",
                        owner_id="owner1",
                        credential_id="x" * 800,
                        public_key="pub",
                        sign_count=0,
                        name="huge",
                        transports=[],
                        created_at=1,
                    )
                )
                with pytest.raises(RuntimeError, match="exceed 768 characters"):
                    command.upgrade(config, "head")
                insp = inspect(connection)
                assert "legacy_server" in {
                    c["name"] for c in insp.get_columns("schedules")
                }
                assert "last_seen" in {c["name"] for c in insp.get_columns("users")}
                assert "description" in {c["name"] for c in insp.get_columns("plugins")}
        finally:
            engine.dispose()


def test_h94d823f5ab1_preserves_canonical_passkey_unique_index_when_exposed_as_uq(
    tmp_path, monkeypatch
):
    """On MySQL/MariaDB, get_unique_constraints() returns unique indexes; canonical index must survive."""
    from pathlib import Path

    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    import bedrock_server_manager.db.database as database_module

    config = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    config.set_main_option("skip_logging_config", "true")
    engine = create_engine(f"sqlite:///{tmp_path / 'mysql-uq-sim.db'}")
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "g83c712e49a0")

            orig_inspect = sa.inspect

            def fake_inspect(target):
                insp = orig_inspect(target)
                orig_get_uqs = insp.get_unique_constraints

                def wrapped_get_uqs(table_name, *args, **kwargs):
                    uqs = list(orig_get_uqs(table_name, *args, **kwargs))
                    if table_name == "passkey_credentials":
                        uqs.append(
                            {
                                "name": "ix_passkey_credentials_credential_id",
                                "column_names": ["credential_id"],
                            }
                        )
                    return uqs

                insp.get_unique_constraints = wrapped_get_uqs
                return insp

            monkeypatch.setattr(sa, "inspect", fake_inspect)
            command.upgrade(config, "head")
            monkeypatch.undo()

            indexes = orig_inspect(connection).get_indexes("passkey_credentials")
            assert any(
                idx["name"] == "ix_passkey_credentials_credential_id" and idx["unique"]
                for idx in indexes
            )
    finally:
        engine.dispose()


def test_alembic_migration_4_2_migrates_legacy_schedules_and_runs(tmp_path):
    from pathlib import Path

    import bedrock_server_manager.db.database as database_module

    db_file = tmp_path / "migration_test.db"
    db_url = f"sqlite:///{db_file}"
    cfg = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    cfg.set_main_option("skip_logging_config", "true")
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to the 4.1 revision immediately preceding the consolidated 4.2 migration
    command.upgrade(cfg, "g83c712e49a0")

    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO schedules (schedule_id, configuration, state) VALUES (:id, :cfg, :st)"
            ),
            {
                "id": "legacy-backup",
                "cfg": '{"task":"backup:create","server_name":"survival","enabled":true,"time":"03:00","timezone":"UTC","weekdays":[0,1,2,3,4,5,6],"catch_up":true,"stagger_minutes":15,"options":{}}',
                "st": '{"status":"completed","attempts":1}',
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO schedules (schedule_id, configuration, state) VALUES (:id, :cfg, :st)"
            ),
            {
                "id": "legacy-global",
                "cfg": '{"task":"system:sync_marketplace_sources","server_name":"survival","enabled":true,"time":"04:00","timezone":"UTC","weekdays":[0,1,2,3,4,5,6],"catch_up":true,"stagger_minutes":5,"options":{}}',
                "st": '{"status":"waiting","attempts":0}',
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO schedules (schedule_id, configuration, state) VALUES (:id, :cfg, :st)"
            ),
            {
                "id": "legacy-plugin",
                "cfg": '{"task":"demo_plugin:nightly_maintenance","server_name":"survival","enabled":true,"time":"05:00","timezone":"UTC","weekdays":[0,1,2,3,4,5,6],"catch_up":true,"stagger_minutes":10,"options":{"notify":true}}',
                "st": '{"status":"waiting","attempts":0}',
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO schedule_runs (run_id, schedule_id, slot, status, started_at, finished_at, correlation_id, error) "
                "VALUES (:rid, :sid, :slot, :status, :started, :finished, :corr, :err)"
            ),
            {
                "rid": "r" * 32,
                "sid": "legacy-backup",
                "slot": "schedule:legacy-backup:abc:2026-12-27T03:00:00+00:00",
                "status": "completed",
                "started": "2026-12-27T03:00:00+00:00",
                "finished": "2026-12-27T03:01:00+00:00",
                "corr": "corr-1",
                "err": None,
            },
        )

    # Upgrade to head (consolidated 4.2 migration h94d823f5ab1)
    command.upgrade(cfg, "head")

    inspector = sa.inspect(engine)
    assert inspector.has_table("execution_groups")
    assert inspector.has_table("target_executions")
    assert not inspector.has_table("schedule_runs")

    import json

    with engine.connect() as conn:
        rows = {
            r[0]: json.loads(r[1]) if isinstance(r[1], str) else r[1]
            for r in conn.execute(
                sa.text("SELECT schedule_id, configuration FROM schedules")
            ).fetchall()
        }
        assert "server_name" not in rows["legacy-backup"]
        assert "stagger_minutes" not in rows["legacy-backup"]
        assert rows["legacy-backup"]["targets"] == {"servers": ["survival"]}
        assert rows["legacy-backup"]["execution"]["mode"] == "parallel"
        assert rows["legacy-global"]["targets"] is None
        assert "server_name" not in rows["legacy-plugin"]
        assert rows["legacy-plugin"]["targets"] == {"servers": ["survival"]}
        assert rows["legacy-plugin"]["options"] == {"notify": True}

        groups = conn.execute(
            sa.text(
                "SELECT group_id, schedule_id, status, total_targets, completed_targets FROM execution_groups"
            )
        ).fetchall()
        assert len(groups) == 1
        assert groups[0] == ("r" * 32, "legacy-backup", "completed", 1, 1)

        targets = conn.execute(
            sa.text("SELECT execution_id, target_key, status FROM target_executions")
        ).fetchall()
        assert len(targets) == 1
        assert targets[0] == ("r" * 32, "servers:survival", "completed")

    # Downgrade back to g83c712e49a0 restores schedule_runs cleanly
    command.downgrade(cfg, "g83c712e49a0")
    inspector = sa.inspect(engine)
    assert inspector.has_table("schedule_runs")
    assert not inspector.has_table("execution_groups")
    assert not inspector.has_table("target_executions")
    engine.dispose()


def test_alembic_migration_preserves_completed_slot_identity(tmp_path):
    import json
    from pathlib import Path

    import bedrock_server_manager.db.database as database_module
    from bedrock_server_manager.scheduler.engine import signature

    db_file = tmp_path / "slot_migration.db"
    db_url = f"sqlite:///{db_file}"
    cfg = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    cfg.set_main_option("skip_logging_config", "true")
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "g83c712e49a0")
    old_cfg = {
        "task": "backup:create",
        "server_name": "survival",
        "enabled": True,
        "time": "03:00",
        "timezone": "UTC",
        "weekdays": [0, 1, 2, 3, 4, 5, 6],
        "catch_up": True,
        "stagger_minutes": 0,
        "options": {},
    }
    old_sig = signature(old_cfg)
    old_slot = f"schedule:daily-slot:{old_sig}:2026-12-28T03:00:00+00:00"
    old_state = {
        "status": "completed",
        "slot": old_slot,
        "last_planned_slot": old_slot,
        "completed_slots": [old_slot],
    }

    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO schedules (schedule_id, configuration, state) VALUES (:id, :cfg, :st)"
            ),
            {
                "id": "daily-slot",
                "cfg": json.dumps(old_cfg),
                "st": json.dumps(old_state),
            },
        )

    command.upgrade(cfg, "head")

    with engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT configuration, state FROM schedules WHERE schedule_id = 'daily-slot'"
            )
        ).fetchone()
        assert row is not None
        new_cfg = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        new_state = json.loads(row[1]) if isinstance(row[1], str) else row[1]

    new_sig = signature(new_cfg)
    expected_slot = f"schedule:daily-slot:{new_sig}:2026-12-28T03:00:00+00:00"
    assert new_state["slot"] == expected_slot
    assert new_state["last_planned_slot"] == expected_slot
    assert expected_slot in new_state["completed_slots"]
    engine.dispose()
