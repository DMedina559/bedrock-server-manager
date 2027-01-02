"""BSM-agnostic fixtures for standalone subsystem test suites.

Run with ``pytest tests/subsystems --confcutdir=tests/subsystems`` to guarantee
zero coupling to BSM application fixtures (``AppContext``, ``bcm_config``, etc.).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Callable, ContextManager, Iterator

import pytest
import pytest_asyncio
from bsm_test_utils.database import (
    DatabaseTarget,
    isolated_database_url,
    normalize_database_urls,
)
from bsm_test_utils.fixtures import (  # noqa: F401
    fake_clock,
    mock_http_server,
    permission_tracker,
    synthetic_app_paths,
    synthetic_worker_host,
)

from bedrock_server_manager.db.database import Database
from bedrock_server_manager.db.storage import Storage


@pytest.fixture
def ephemeral_db_target(
    tmp_path: Path,
) -> Callable[[str], ContextManager[DatabaseTarget]]:
    """Return a context-manager factory yielding an empty isolated DatabaseTarget.

    Honors ``BSM_TEST_DB_URL`` when set to a non-SQLite engine (PostgreSQL/MariaDB
    in CI); otherwise allocates a fresh SQLite file inside ``tmp_path``.
    """

    @contextlib.contextmanager
    def _factory(prefix: str = "bsm_sub") -> Iterator[DatabaseTarget]:
        configured = os.environ.get("BSM_TEST_DB_URL", "").strip()
        if configured and not configured.startswith("sqlite"):
            with isolated_database_url(configured, tmp_path, prefix=prefix) as target:
                yield target
            return
        db_file = tmp_path / f"{prefix}.db"
        yield normalize_database_urls(f"sqlite:///{db_file}")

    return _factory


@pytest.fixture(scope="session")
def _sqlite_template_db(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, str | None]:
    """Migrate one empty SQLite template per session for fast per-test cloning."""
    path = tmp_path_factory.mktemp("subsystem-db-schema") / "empty.db"
    database = Database(f"sqlite:///{path}")
    database._run_alembic_upgrade()
    with closing(sqlite3.connect(path)) as conn:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        revision = str(row[0]) if row else None
    return path, revision


@pytest_asyncio.fixture
async def db(tmp_path: Path, _sqlite_template_db: tuple[Path, str | None]):
    """Yield an isolated, migrated Database without any BSM config or AppContext.

    Honors ``BSM_TEST_DB_URL`` when set (e.g., PostgreSQL or MariaDB in CI);
    otherwise clones the pre-migrated SQLite template into ``tmp_path``.
    """
    configured = os.environ.get("BSM_TEST_DB_URL", "").strip()
    if configured and not configured.startswith("sqlite"):
        with isolated_database_url(configured, tmp_path, prefix="bsm_sub") as target:
            sync_db = Database(target.sync_url)
            sync_db._run_alembic_upgrade()
            database = Database(target.async_url)
            database.initialize()
            database._tables_created = True
            try:
                yield database
            finally:
                await database.shutdown()
        return

    template_path, revision = _sqlite_template_db
    db_file = tmp_path / "subsystem.db"
    shutil.copyfile(template_path, db_file)
    database = Database(f"sqlite+aiosqlite:///{db_file}")
    database.initialize()
    database.schema_revision = revision
    database._tables_created = True
    try:
        yield database
    finally:
        await database.shutdown()


@pytest_asyncio.fixture
async def db_session(db: Database):
    """Yield a fresh async SQLAlchemy session from the standalone subsystem DB."""
    async with db.session_manager() as session:
        yield session


@pytest_asyncio.fixture
async def storage(db: Database, tmp_path: Path) -> Storage:
    """Provide a standalone Storage instance backed by an isolated temp directory."""
    data_dir = tmp_path / "storage_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Storage(db=db, data_dir=str(data_dir))
