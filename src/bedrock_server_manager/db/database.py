# src/bedrock_server_manager/db/database.py
"""
Database abstraction layer for Bedrock Server Manager.

This module provides the :class:`~.Database` class, which handles the connection
to the database (SQLite, PostgreSQL, etc.) using SQLAlchemy. It manages session
creation and lifecycle asynchronously.
"""

import asyncio
import logging
import sqlite3
import weakref
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path
from typing import Any, AsyncGenerator

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from ..error import ConfigurationError
from .protocols import MigrationConfig

logger = logging.getLogger(__name__)

REMOVED_PRE_4_0_REVISIONS = frozenset(
    {
        "f2a7eb2d7c36",
        "a85adea2863c",
        "b4f56007b674",
        "7fedd71b1a1a",
        "c39b8e4271d0",
        "d1a602f43b71",
    }
)


class Base(DeclarativeBase):
    pass


class Database:
    """Manage asynchronous database connections and sessions.

    :ivar db_url: The database connection URL.

    :ivar engine: The SQLAlchemy async engine.

    :ivar SessionLocal: The async session factory.

    :ivar _tables_created: Flag indicating if tables have been created.
    """

    def __init__(
        self,
        db_url: str,
        *,
        migration_config: MigrationConfig | None = None,
    ):
        """Initialize the Database instance.

        :param db_url: The database connection URL.
        :param migration_config: Optional Alembic configuration override.
        """
        self.db_url = db_url
        self.migration_config = migration_config or MigrationConfig(
            removed_revisions=REMOVED_PRE_4_0_REVISIONS
        )
        self.schema_revision: str | None = None
        self.engine: AsyncEngine | None = None
        self.SessionLocal: async_sessionmaker[AsyncSession] | None = None
        self._tables_created = False
        self._init_lock: asyncio.Lock | None = None

    def _alembic_ini_path(self) -> str:
        if self.migration_config.alembic_ini_path is not None:
            return str(self.migration_config.alembic_ini_path)
        return str(files("bedrock_server_manager").joinpath("db/alembic.ini"))

    async def check_health(self) -> bool:
        """Verify a database round trip without changing stored data."""
        if self.engine is None:
            return False
        async with asyncio.timeout(2):
            async with self.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        return True

    def _get_db_url(self) -> str:
        """Convert the standard database URL into an async-compatible URL."""
        if self.db_url.startswith("sqlite://"):
            return self.db_url.replace("sqlite://", "sqlite+aiosqlite://", 1)
        if self.db_url.startswith("postgres://"):
            return self.db_url.replace("postgres://", "postgresql+asyncpg://", 1)
        if self.db_url.startswith("postgresql://"):
            return self.db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
        if self.db_url.startswith("mysql://") or self.db_url.startswith("mariadb://"):
            return self.db_url.replace("://", "+aiomysql://", 1)
        return self.db_url

    def _get_sync_db_url(self) -> str:
        """Convert an async database URL back into a standard sync URL (for Alembic)."""
        url = self._get_db_url()
        url = url.replace("sqlite+aiosqlite://", "sqlite://", 1)
        url = url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
        url = url.replace("mysql+aiomysql://", "mysql+pymysql://", 1)
        url = url.replace("mariadb+aiomysql://", "mariadb+pymysql://", 1)
        return url

    def initialize(self) -> None:
        """Initialize the async database engine and session factory. This method is
        idempotent.
        """
        if self.engine:
            return

        db_url = self._get_db_url()

        connect_args = {}
        if db_url.startswith("sqlite"):
            connect_args["timeout"] = 20.0

            db_file = make_url(self._get_sync_db_url()).database
            if db_file and db_file != ":memory:":
                Path(db_file).parent.mkdir(parents=True, exist_ok=True)

        self.engine = create_async_engine(
            db_url,
            hide_parameters=True,
            connect_args=connect_args,
            pool_pre_ping=True,
            pool_recycle=3600,
        )

        if db_url.startswith("sqlite"):

            wal_configured = False

            @event.listens_for(self.engine.sync_engine, "connect")
            def set_sqlite_pragma_async(dbapi_connection, connection_record):
                nonlocal wal_configured
                raw_conn = getattr(dbapi_connection, "_connection", None)
                if raw_conn is not None and not getattr(
                    raw_conn, "_bsm_idempotent_stop", False
                ):
                    open_cursors: weakref.WeakSet[sqlite3.Cursor] = weakref.WeakSet()

                    def _active_connection():
                        # aiosqlite clears the connection before calling stop().
                        # Its _conn property raises rather than returning None.
                        try:
                            return raw_conn._conn
                        except ValueError:
                            return None

                    def _cleanup_conn() -> None:
                        conn = _active_connection()
                        for cur in list(open_cursors):
                            try:
                                cur.close()
                            except Exception:
                                pass
                        open_cursors.clear()
                        if conn is not None:
                            try:
                                conn.rollback()
                            except Exception:
                                pass

                    def _clean_close() -> None:
                        conn = _active_connection()
                        _cleanup_conn()
                        if conn is not None:
                            conn.close()

                    orig_stop = raw_conn.stop
                    stop_future = None

                    def _idempotent_stop():
                        nonlocal stop_future
                        if stop_future is None:
                            tx = getattr(raw_conn, "_tx", None)
                            if tx is not None:
                                try:
                                    loop = asyncio.get_running_loop()
                                    tx.put_nowait((loop.create_future(), _cleanup_conn))
                                except Exception:
                                    pass
                            stop_future = orig_stop()
                        return stop_future

                    raw_conn.stop = _idempotent_stop

                    orig_execute = raw_conn._execute

                    async def _interruptible_execute(fn, *args, **kwargs):
                        conn = _active_connection()
                        is_close = conn is not None and fn == conn.close
                        if is_close:
                            fn = _clean_close
                        else:
                            bound_self = getattr(fn, "__self__", None)
                            if isinstance(bound_self, sqlite3.Cursor):
                                open_cursors.add(bound_self)
                        try:
                            res = await orig_execute(fn, *args, **kwargs)
                            if isinstance(res, sqlite3.Cursor):
                                open_cursors.add(res)
                            return res
                        except asyncio.CancelledError:
                            conn = _active_connection()
                            if conn is not None and not is_close:
                                try:
                                    conn.interrupt()
                                except Exception:
                                    pass
                            raise

                    raw_conn._execute = _interruptible_execute
                    raw_conn._bsm_idempotent_stop = True

                cursor = dbapi_connection.cursor()
                if not wal_configured:
                    cursor.execute("PRAGMA journal_mode=WAL")
                    wal_configured = True
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

        self.SessionLocal = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        self._tables_created = False

    def _create_sync_migration_engine(self, sync_url: str):
        """Create a synchronous SQLAlchemy engine configured for migrations."""
        kwargs: dict[str, Any] = {"hide_parameters": True}
        if sync_url.startswith("sqlite"):
            kwargs["connect_args"] = {"timeout": 20.0}
        sync_engine = create_engine(sync_url, **kwargs)
        if sync_url.startswith("sqlite"):

            @event.listens_for(sync_engine, "connect")
            def _configure_sqlite_sync(dbapi_connection: Any, _record: Any) -> None:
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute("PRAGMA busy_timeout=20000")
                    # SQLite requires foreign_keys=OFF during batch_alter_table
                    # table recreations when child tables reference the rebuilt table.
                    cursor.execute("PRAGMA foreign_keys=OFF")
                finally:
                    cursor.close()

        return sync_engine

    def _run_alembic_upgrade(self) -> None:
        """Runs synchronous Alembic migration command."""

        sync_url = self._get_sync_db_url()
        logging.getLogger("alembic").setLevel(logging.WARNING)

        alembic_cfg = Config(self._alembic_ini_path())
        alembic_cfg.set_main_option("skip_logging_config", "true")
        alembic_cfg.set_main_option("sqlalchemy.url", sync_url.replace("%", "%%"))

        sync_engine = self._create_sync_migration_engine(sync_url)
        try:
            with sync_engine.begin() as connection:
                alembic_cfg.attributes["connection"] = connection
                command.upgrade(alembic_cfg, "head")
            if sync_url.startswith("sqlite"):
                with sync_engine.connect().execution_options(
                    isolation_level="AUTOCOMMIT"
                ) as connection:
                    fk_violations = connection.exec_driver_sql(
                        "PRAGMA foreign_key_check"
                    ).fetchall()
                    if fk_violations:
                        raise RuntimeError(
                            f"SQLite foreign key integrity check failed after migration: {fk_violations}"
                        )
                    connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        finally:
            sync_engine.dispose()

    def _get_head_revision(self) -> str | None:
        """Return the current head revision from Alembic script directory."""
        try:
            alembic_cfg = Config(self._alembic_ini_path())
            alembic_cfg.set_main_option("skip_logging_config", "true")

            script = ScriptDirectory.from_config(alembic_cfg)
            head = script.get_current_head()
            if head is None:
                raise ConfigurationError("No database migration head is configured.")
            return str(head)
        except Exception as e:
            raise ConfigurationError(
                "Database migration head could not be resolved."
            ) from e

    def _run_alembic_downgrade(self, revision: str = "-1") -> None:
        """Runs synchronous Alembic downgrade command."""

        sync_url = self._get_sync_db_url()
        logging.getLogger("alembic").setLevel(logging.WARNING)

        alembic_cfg = Config(self._alembic_ini_path())
        alembic_cfg.set_main_option("skip_logging_config", "true")
        alembic_cfg.set_main_option("sqlalchemy.url", sync_url.replace("%", "%%"))

        sync_engine = self._create_sync_migration_engine(sync_url)
        try:
            with sync_engine.begin() as connection:
                alembic_cfg.attributes["connection"] = connection
                command.downgrade(alembic_cfg, revision)
        finally:
            sync_engine.dispose()

    async def upgrade_schema(self) -> None:
        """Runs pending Alembic database migrations up to head asynchronously."""
        await asyncio.to_thread(self._run_alembic_upgrade)

    async def downgrade_schema(self, revision: str = "-1") -> None:
        """Runs Alembic database migrations downgrade asynchronously."""
        await asyncio.to_thread(self._run_alembic_downgrade, revision)

    async def _ensure_tables_created(self) -> None:
        """Ensure that the database tables are created asynchronously and auto-upgraded
        if out of date.
        """
        if self._tables_created:
            return
        if self._init_lock is None:
            self._init_lock = asyncio.Lock()
        async with self._init_lock:
            if self._tables_created:
                return
            if not self.engine:
                self.initialize()

            assert self.engine is not None

            sentinel = self.migration_config.sentinel_table

            def inspect_db_state(conn):
                inspector = inspect(conn)
                has_sentinel = (
                    inspector.has_table(sentinel) if sentinel is not None else False
                )
                has_version = inspector.has_table("alembic_version")
                current_rev = None
                if has_version:
                    res = conn.execute(text("SELECT version_num FROM alembic_version"))
                    current_rev = res.scalar_one_or_none()
                return has_sentinel, has_version, current_rev

            async with self.engine.connect() as conn:
                has_sentinel, has_version, current_rev = await conn.run_sync(
                    inspect_db_state
                )

            head_rev = self._get_head_revision()

            upgraded = False
            if current_rev in self.migration_config.removed_revisions:
                if self.migration_config.removed_revision_formatter is not None:
                    msg = self.migration_config.removed_revision_formatter(
                        str(current_rev)
                    )
                else:
                    msg = (
                        f"Database is at pre-4.0 revision '{current_rev}'. "
                        "Direct upgrades from pre-4.0 schemas are no longer supported. "
                        "Upgrade to Bedrock Server Manager 4.0.x first."
                    )
                raise ConfigurationError(msg)
            if has_sentinel and (not has_version or not current_rev):
                raise ConfigurationError(
                    self.migration_config.missing_revision_message
                    or (
                        "Existing database is missing Alembic revision metadata. "
                        "Run 'bedrock-server-manager database upgrade' to stamp and upgrade the schema."
                    )
                )
            if (sentinel is not None and not has_sentinel) or (
                head_rev and current_rev != head_rev
            ):
                logger.info("Auto-upgrading database schema to head...")
                await asyncio.to_thread(self._run_alembic_upgrade)
                upgraded = True

            self.schema_revision = head_rev if upgraded else current_rev
            self._tables_created = True

    async def ensure_metadata_tables(self, metadata: Any) -> None:
        """Create tables for an arbitrary SQLAlchemy ``MetaData`` without Alembic."""
        if not self.engine:
            raise RuntimeError("Database is not initialized. Call initialize() first.")
        async with self.engine.begin() as conn:
            await conn.run_sync(metadata.create_all)
        self._tables_created = True

    @asynccontextmanager
    async def session_manager(
        self, *, durable: bool = False
    ) -> AsyncGenerator[AsyncSession, None]:
        """Async context manager for database sessions.

        :param durable: Require SQLite's FULL synchronous policy for this session.
        :Yields: *AsyncSession* -- An async database session."""
        if not self.SessionLocal:
            self.initialize()
        await self._ensure_tables_created()
        assert self.SessionLocal is not None
        assert self.engine is not None
        if not durable or self.engine.dialect.name != "sqlite":
            async with self.SessionLocal() as db:
                yield db
            return

        # The caller may remove a filesystem recovery journal after commit.
        # WAL synchronous=NORMAL is not sufficient for that power-loss boundary.
        async with self.engine.connect() as connection:
            original = int(
                (await connection.exec_driver_sql("PRAGMA synchronous")).scalar_one()
            )
            try:
                await connection.exec_driver_sql("PRAGMA synchronous=FULL")
                await connection.commit()
                async with self.SessionLocal(bind=connection) as db:
                    yield db
            finally:
                # Restore the pooled connection's original policy after the session closes.
                try:
                    await connection.rollback()
                    await connection.exec_driver_sql(f"PRAGMA synchronous={original}")
                    await connection.commit()
                except BaseException:
                    await connection.invalidate()
                    raise

    def close(self) -> None:
        """Closes the database connection engine synchronously if possible."""
        engine = self.engine
        self.engine = None
        self.SessionLocal = None
        self._tables_created = False
        self._init_lock = None
        if engine:
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(engine.dispose())
                dispose_tasks: set[asyncio.Task[None]] = getattr(
                    self, "_dispose_tasks", set()
                )
                self._dispose_tasks = dispose_tasks
                dispose_tasks.add(task)
                task.add_done_callback(dispose_tasks.discard)
            except RuntimeError:
                asyncio.run(engine.dispose())

    async def shutdown(self) -> None:
        """Gracefully closes the database connection engine asynchronously."""
        if self.engine:
            await self.engine.dispose()
            self.engine = None
            self.SessionLocal = None
        self._tables_created = False
        self._init_lock = None


async def run_migrations_upgrade(db: Database) -> None:
    """Runs pending Alembic database migrations up to head asynchronously."""
    await db.upgrade_schema()


async def run_migrations_downgrade(db: Database, revision: str = "-1") -> None:
    """Runs Alembic database migrations downgrade asynchronously."""
    await db.downgrade_schema(revision)
