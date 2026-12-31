"""Drag-and-drop extraction test for the generic async SQLAlchemy database engine."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

DATABASE_FILES = (
    "foundation/errors.py",
    "error.py",
    "db/protocols.py",
    "db/database.py",
)


def test_database_engine_runs_unrelated_schema_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=DATABASE_FILES,
        script="""
        import asyncio
        from sqlalchemy import Column, Integer, MetaData, String, Table, select

        from vendored_app.db.database import Database
        from vendored_app.db.protocols import MigrationConfig

        async def main() -> None:
            metadata = MetaData()
            widgets = Table(
                "widgets",
                metadata,
                Column("id", Integer, primary_key=True),
                Column("label", String(64), nullable=False),
            )

            db_path = TMP_DIR / "custom.db"
            cfg = MigrationConfig(
                removed_revisions=frozenset({"legacy_v1"}),
                sentinel_table="widgets",
                removed_revision_formatter=lambda rev: f"Custom app dropped {rev}",
            )
            db = Database(
                f"sqlite+aiosqlite:///{db_path}",
                migration_config=cfg,
            )
            db.initialize()
            try:
                await db.ensure_metadata_tables(metadata)
                async with db.session_manager() as session:
                    await session.execute(widgets.insert().values(id=1, label="alpha"))
                    await session.commit()
                async with db.session_manager() as session:
                    row = (await session.execute(select(widgets.c.label))).scalar_one()
                    assert row == "alpha"
            finally:
                if db.engine is not None:
                    await db.engine.dispose()
                db.close()

        asyncio.run(main())
        """,
    )
