"""Standalone isolation tests for Database and db.protocols helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bedrock_server_manager.db.database import Database
from bedrock_server_manager.db.protocols import (
    MigrationConfig,
    StorageDiagnostics,
    clear_lease,
    has_active_lease,
    schedule_activation,
)


async def test_database_health_check_with_in_memory_sqlite_and_injected_config() -> (
    None
):
    db = Database(
        "sqlite:///:memory:",
        migration_config=MigrationConfig(removed_revisions=frozenset()),
    )
    db.initialize()
    try:
        assert await db.check_health() is True
    finally:
        if db.engine is not None:
            await db.engine.dispose()
        db.close()


def test_schedule_lease_helpers_and_storage_diagnostics() -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    state = schedule_activation({"enabled": True, "time": "03:00"}, moment=now)
    assert state["status"] == "waiting"
    assert has_active_lease(state, moment=now) is False

    state["lease"] = "tok-1"
    state["lease_expires_at"] = (now + timedelta(minutes=5)).isoformat()
    assert has_active_lease(state, moment=now) is True
    assert has_active_lease(state, moment=now + timedelta(minutes=10)) is False

    clear_lease(state)
    assert has_active_lease(state, moment=now) is False

    diag = StorageDiagnostics(attempts=2, successes=2)
    assert diag.kind == "storage"
    assert diag.successes == 2

    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        StorageDiagnostics(last_duration_ms=float("nan"))


async def test_database_respects_injected_removed_revisions_and_sentinel(
    ephemeral_db_target,
) -> None:
    import pytest
    from sqlalchemy import text

    from bedrock_server_manager.error import ConfigurationError

    with ephemeral_db_target("bsm_iso") as target:
        db = Database(
            target.async_url,
            migration_config=MigrationConfig(
                removed_revisions=frozenset({"legacy_rev_1"}),
                sentinel_table="custom_items",
            ),
        )
        db.initialize()
        try:
            assert db.engine is not None
            async with db.engine.begin() as conn:
                await conn.execute(
                    text(
                        "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"
                    )
                )
                await conn.execute(
                    text(
                        "INSERT INTO alembic_version (version_num) VALUES ('legacy_rev_1')"
                    )
                )
            with pytest.raises(ConfigurationError, match="legacy_rev_1"):
                await db._ensure_tables_created()
        finally:
            await db.shutdown()
