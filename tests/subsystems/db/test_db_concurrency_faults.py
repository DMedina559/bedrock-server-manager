"""Multi-DB concurrency and transaction rollback fault tests for the DB subsystem."""

from __future__ import annotations

import pytest
from bsm_test_utils.concurrency import AsyncBarrier, run_concurrent
from sqlalchemy import select

from bedrock_server_manager.db.database import Database
from bedrock_server_manager.db.models import Setting


async def test_concurrent_setting_writes_converge_without_corruption(
    db: Database,
) -> None:
    """Concurrent independent setting writes across engines persist cleanly."""
    barrier = AsyncBarrier(5, timeout=5.0)

    async def _write(idx: int) -> str:
        await barrier.wait()
        key = f"concurrent.key.{idx}"
        val = f"value-{idx}"
        async with db.session_manager() as session:
            session.add(Setting(key=key, value=val))
            await session.commit()
        async with db.session_manager() as session:
            row = (
                await session.execute(select(Setting).where(Setting.key == key))
            ).scalar_one()
        return str(row.value)

    result = await run_concurrent(*(_write(i) for i in range(5)))
    assert result.failure_count == 0
    assert sorted(result.values) == [f"value-{i}" for i in range(5)]


async def test_transaction_rollback_leaves_database_clean(db: Database) -> None:
    """An exception inside a session rolls back uncommitted rows cleanly."""
    with pytest.raises(RuntimeError, match="injected rollback"):
        async with db.session_manager() as session:
            session.add(Setting(key="rollback.key", value="should-not-commit"))
            await session.flush()
            raise RuntimeError("injected rollback")

    async with db.session_manager() as session:
        row = (
            await session.execute(select(Setting).where(Setting.key == "rollback.key"))
        ).scalar_one_or_none()
        assert row is None

    assert await db.check_health() is True
