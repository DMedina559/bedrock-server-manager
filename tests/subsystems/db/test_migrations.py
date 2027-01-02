"""Multi-dialect Alembic migration and full-schema ORM test suite.

Exercises the real Alembic migration chain (upgrade, populated data migration,
downgrade, re-upgrade, schema convergence, and metadata parity) and all ORM
tables (CRUD, defaults, timezone-aware timestamps, JSON payloads, foreign-key
cascades, and unique constraints) against whichever database backend is
configured via ``BSM_TEST_DB_URL`` (SQLite by default, PostgreSQL 17 and
MariaDB 11 in CI).
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from bsm_test_utils.database import (
    DatabaseTarget,
    isolated_database_url,
    normalize_database_urls,
)
from sqlalchemy import create_engine, delete, inspect, select, text
from sqlalchemy.exc import IntegrityError

import bedrock_server_manager.db.database as database_module
from bedrock_server_manager.db.database import Base, Database
from bedrock_server_manager.db.models import (
    AccessRevision,
    AccountPermissions,
    AccountSecurity,
    AccountServerAccess,
    AuditLog,
    AuthSecurityEvent,
    AuthThrottle,
    DiagnosticHistoryRow,
    ExecutionGroup,
    IntegrationToken,
    LoginSession,
    MarketplaceInstallation,
    MarketplaceSource,
    PasskeyChallenge,
    PasskeyCredential,
    Player,
    PlayerGroup,
    PlayerGroupMember,
    PlayerModerationEvent,
    PlayerNameHistory,
    PlayerServerStats,
    PlayerSession,
    Plugin,
    PluginSetting,
    RegistrationToken,
    Schedule,
    Server,
    ServerAccessGrant,
    ServerBan,
    Setting,
    TargetExecution,
    TrustedDevice,
    User,
)
from bedrock_server_manager.scheduler.engine import signature

_MIGRATIONS_DIR = Path(database_module.__file__).parent / "migrations" / "versions"

# Explicit registry of every ORM table exercised by test_all_tables_async_crud_defaults_and_timezones.
# Keeping this registry synchronized with Base.metadata.tables guarantees that any newly
# added table must be covered by the multi-DB matrix.
ALL_COVERED_TABLES: frozenset[str] = frozenset(
    {
        "users",
        "settings",
        "plugin_settings",
        "servers",
        "server_bans",
        "plugins",
        "registration_tokens",
        "players",
        "player_sessions",
        "player_server_stats",
        "player_name_history",
        "player_moderation_events",
        "player_groups",
        "player_group_members",
        "diagnostic_history",
        "audit_logs",
        "schedules",
        "execution_groups",
        "target_executions",
        "access_revision",
        "account_server_access",
        "account_permissions",
        "server_access_grants",
        "integration_tokens",
        "login_sessions",
        "account_security",
        "auth_throttle",
        "auth_security_events",
        "trusted_devices",
        "passkey_credentials",
        "passkey_challenges",
        "marketplace_sources",
        "marketplace_installations",
    }
)


@contextlib.contextmanager
def _ephemeral_db_target(
    tmp_path: Path, *, prefix: str = "bsm_mig"
) -> Iterator[DatabaseTarget]:
    """Yield an empty, isolated DatabaseTarget for the active CI dialect."""
    configured = os.environ.get("BSM_TEST_DB_URL", "").strip()
    if configured and not configured.startswith("sqlite"):
        with isolated_database_url(configured, tmp_path, prefix=prefix) as target:
            yield target
        return

    db_file = tmp_path / f"{prefix}.db"
    yield normalize_database_urls(f"sqlite:///{db_file}")


def _make_alembic_config(sync_url: str) -> Config:
    cfg = Config(str(Path(database_module.__file__).parent / "alembic.ini"))
    cfg.set_main_option("skip_logging_config", "true")
    cfg.set_main_option("sqlalchemy.url", sync_url.replace("%", "%%"))
    return cfg


def _create_sync_engine(sync_url: str) -> sa.Engine:
    engine = create_engine(sync_url)
    if sync_url.startswith("sqlite"):

        @sa.event.listens_for(engine, "connect")
        def _disable_fk_for_batch_ddl(dbapi_connection: Any, _record: Any) -> None:
            cur = dbapi_connection.cursor()
            try:
                cur.execute("PRAGMA foreign_keys=OFF")
            finally:
                cur.close()

    return engine


def _schema_fingerprint(connection: sa.Connection) -> dict[str, dict[str, Any]]:
    """Build a dialect-consistent structural fingerprint of all application tables."""
    insp = inspect(connection)
    tables = sorted(t for t in insp.get_table_names() if t != "alembic_version")
    result: dict[str, dict[str, Any]] = {}
    for tbl in tables:
        cols = sorted(
            (c["name"], str(c["type"]).upper(), bool(c["nullable"]))
            for c in insp.get_columns(tbl)
        )
        pk = tuple(insp.get_pk_constraint(tbl).get("constrained_columns") or ())
        idxs = sorted(
            (i["name"], tuple(i["column_names"]), bool(i["unique"]))
            for i in insp.get_indexes(tbl)
        )
        fks = sorted(
            (
                tuple(fk["constrained_columns"]),
                fk["referred_table"],
                tuple(fk["referred_columns"]),
                (fk.get("options") or {}).get("ondelete"),
            )
            for fk in insp.get_foreign_keys(tbl)
        )
        result[tbl] = {"cols": cols, "pk": pk, "idxs": idxs, "fks": fks}
    return result


def _as_utc(value: datetime | None) -> datetime:
    assert value is not None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# Part A: Real Alembic Migration Chain Tests (SQLite / PostgreSQL / MariaDB)
# ---------------------------------------------------------------------------


async def test_fresh_upgrade_to_head_and_idempotent_reopen(tmp_path: Path) -> None:
    """Auto-upgrade via Database.session_manager() succeeds and reopens idempotently."""
    with _ephemeral_db_target(tmp_path, prefix="bsm_fresh") as target:
        cfg = _make_alembic_config(target.sync_url)
        expected_head = ScriptDirectory.from_config(cfg).get_current_head()
        assert expected_head is not None

        versions: list[str] = []
        for _ in range(2):
            database = Database(target.async_url)
            database.initialize()
            try:
                async with database.session_manager() as session:
                    rev = (
                        await session.execute(
                            text("SELECT version_num FROM alembic_version")
                        )
                    ).scalar_one()
                    versions.append(str(rev))
                await database._ensure_tables_created()
            finally:
                await database.shutdown()

        assert versions == [expected_head, expected_head]


def test_revision_chain_upgrade_with_populated_data(tmp_path: Path) -> None:
    """Step through every real revision with populated data on the active DB engine."""
    with _ephemeral_db_target(tmp_path, prefix="bsm_chain") as target:
        cfg = _make_alembic_config(target.sync_url)
        engine = _create_sync_engine(target.sync_url)
        try:
            # 1. Upgrade to 4.0 baseline (e4d63b721a90) and seed legacy rows
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "e4d63b721a90")

                # Exercise server_default=sa.false() on servers.autoupdate/autostart
                # and plugins.enabled by omitting them from INSERT.
                legacy_users = sa.table(
                    "users",
                    sa.column("id", sa.Integer()),
                    sa.column("username", sa.String(80)),
                    sa.column("hashed_password", sa.String(255)),
                    sa.column("role", sa.String(50)),
                    sa.column("is_active", sa.Boolean()),
                    sa.column("last_seen", sa.DateTime()),
                )
                legacy_servers = sa.table(
                    "servers",
                    sa.column("id", sa.Integer()),
                    sa.column("server_name", sa.String(255)),
                )
                legacy_plugins = sa.table(
                    "plugins",
                    sa.column("id", sa.Integer()),
                    sa.column("plugin_name", sa.String(255)),
                    sa.column("version", sa.String(50)),
                    sa.column("description", sa.Text()),
                )
                legacy_bans = sa.table(
                    "server_bans",
                    sa.column("id", sa.Integer()),
                    sa.column("server_id", sa.Integer()),
                    sa.column("player_name", sa.String(80)),
                    sa.column("xuid", sa.String(20)),
                    sa.column("reason", sa.String(255)),
                    sa.column("banned_at", sa.DateTime()),
                )
                legacy_audit = sa.table(
                    "audit_logs",
                    sa.column("id", sa.Integer()),
                    sa.column("timestamp", sa.DateTime()),
                    sa.column("user_id", sa.Integer()),
                    sa.column("action", sa.String(255)),
                    sa.column("details", sa.JSON()),
                )
                legacy_reg = sa.table(
                    "registration_tokens",
                    sa.column("id", sa.Integer()),
                    sa.column("token", sa.String(255)),
                    sa.column("role", sa.String(50)),
                    sa.column("expires", sa.Integer()),
                )

                conn.execute(
                    legacy_users.insert().values(
                        id=1,
                        username="legacy_admin",
                        hashed_password="hashed-pw",
                        role="admin",
                        is_active=True,
                        last_seen=datetime(2026, 1, 1, 12, 0, 0),
                    )
                )
                conn.execute(
                    legacy_servers.insert().values(id=1, server_name="survival")
                )
                conn.execute(
                    legacy_plugins.insert().values(
                        id=1,
                        plugin_name="sample_plugin",
                        version="1.0.0",
                        description="old",
                    )
                )
                conn.execute(
                    legacy_bans.insert(),
                    [
                        {
                            "id": 1,
                            "server_id": 1,
                            "player_name": "griefer_old",
                            "xuid": "2535400000000001",
                            "reason": "first",
                            "banned_at": datetime(2026, 1, 2, 10, 0, 0),
                        },
                        {
                            "id": 2,
                            "server_id": 1,
                            "player_name": "griefer_new",
                            "xuid": "2535400000000001",
                            "reason": "duplicate",
                            "banned_at": datetime(2026, 1, 3, 10, 0, 0),
                        },
                    ],
                )
                conn.execute(
                    legacy_audit.insert().values(
                        id=1,
                        timestamp=datetime(2026, 1, 2, 12, 0, 0),
                        user_id=1,
                        action="legacy_login",
                        details={"ok": True},
                    )
                )
                raw_token = "legacy-invite-secret"
                expected_digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
                conn.execute(
                    legacy_reg.insert().values(
                        id=1,
                        token=raw_token,
                        role="user",
                        expires=int(time.time()) + 3600,
                    )
                )

                # Verify boolean server defaults evaluated cleanly on all dialects
                srv_flags = conn.execute(
                    text("SELECT autoupdate, autostart FROM servers WHERE id = 1")
                ).one()
                assert (bool(srv_flags[0]), bool(srv_flags[1])) == (False, False)

            # 2. Upgrade to scheduler revision (f72c401a908b) and seed legacy schedule + run
            old_cfg = {
                "task": "backup:create",
                "server_name": "survival",
                "enabled": True,
                "time": "03:00",
                "timezone": "UTC",
                "weekdays": [0, 1, 2, 3, 4, 5, 6],
                "catch_up": True,
                "stagger_minutes": 10,
                "options": {},
            }
            old_sig = signature(old_cfg)
            old_slot = f"schedule:nightly:{old_sig}:2026-12-28T03:00:00+00:00"
            old_state = {
                "status": "completed",
                "slot": old_slot,
                "last_planned_slot": old_slot,
                "completed_slots": [old_slot],
            }
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "f72c401a908b")
                conn.execute(
                    text(
                        "INSERT INTO schedules (schedule_id, configuration, state, legacy_server) "
                        "VALUES (:sid, :cfg, :st, :legacy)"
                    ),
                    {
                        "sid": "nightly",
                        "cfg": json.dumps(old_cfg),
                        "st": json.dumps(old_state),
                        "legacy": "survival",
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO schedule_runs "
                        "(run_id, schedule_id, slot, status, started_at, finished_at, correlation_id, error) "
                        "VALUES (:rid, :sid, :slot, :status, :started, :finished, :corr, :err)"
                    ),
                    {
                        "rid": "r" * 32,
                        "sid": "nightly",
                        "slot": old_slot,
                        "status": "completed",
                        "started": "2026-12-28T03:00:00+00:00",
                        "finished": "2026-12-28T03:01:00+00:00",
                        "corr": "corr-legacy",
                        "err": None,
                    },
                )

            # 3. Upgrade to 4.1 access/credentials revision (g83c712e49a0)
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "g83c712e49a0")

                user_row = conn.execute(
                    text("SELECT access_id, auth_revision FROM users WHERE id = 1")
                ).one()
                assert len(user_row[0]) == 32
                assert user_row[1] == 0

                srv_access_id = conn.execute(
                    text("SELECT access_id FROM servers WHERE id = 1")
                ).scalar_one()
                assert len(srv_access_id) == 32

                digest = conn.execute(
                    text("SELECT token_digest FROM registration_tokens WHERE id = 1")
                ).scalar_one()
                assert digest == expected_digest

                access_rev = conn.execute(
                    text("SELECT revision FROM access_revision WHERE id = 1")
                ).scalar_one()
                assert access_rev == 0

            # 4. Upgrade to consolidated 4.2 head (h94d823f5ab1) via Database._run_alembic_upgrade()
            #    to also exercise the production migration engine path (including SQLite FK check).
            Database(target.sync_url)._run_alembic_upgrade()

            with engine.connect() as conn:

                # Duplicate bans deduplicated, keeping latest id=2
                bans = conn.execute(
                    text("SELECT id, player_name FROM server_bans")
                ).fetchall()
                assert bans == [(2, "griefer_new")]

                # Schedule config rewritten & historical run backfilled
                sched_row = conn.execute(
                    text(
                        "SELECT configuration, state FROM schedules WHERE schedule_id = 'nightly'"
                    )
                ).one()
                new_cfg = (
                    json.loads(sched_row[0])
                    if isinstance(sched_row[0], str)
                    else sched_row[0]
                )
                new_state = (
                    json.loads(sched_row[1])
                    if isinstance(sched_row[1], str)
                    else sched_row[1]
                )
                assert "server_name" not in new_cfg
                assert new_cfg["targets"] == {"servers": ["survival"]}
                expected_slot = (
                    f"schedule:nightly:{signature(new_cfg)}:2026-12-28T03:00:00+00:00"
                )
                assert new_state["slot"] == expected_slot

                groups = conn.execute(
                    text("SELECT group_id, schedule_id, status FROM execution_groups")
                ).fetchall()
                assert groups == [("r" * 32, "nightly", "completed")]

                targets = conn.execute(
                    text("SELECT execution_id, target_key FROM target_executions")
                ).fetchall()
                assert targets == [("r" * 32, "servers:survival")]

                # Audit log preserved
                audit_action = conn.execute(
                    text("SELECT action FROM audit_logs WHERE id = 1")
                ).scalar_one()
                assert audit_action == "legacy_login"
        finally:
            engine.dispose()


def test_full_downgrade_to_base_and_reupgrade_roundtrip(tmp_path: Path) -> None:
    """Downgrade step-by-step from head to base and re-upgrade to head on the active DB."""
    with _ephemeral_db_target(tmp_path, prefix="bsm_down") as target:
        cfg = _make_alembic_config(target.sync_url)
        engine = _create_sync_engine(target.sync_url)
        try:
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
                assert set(inspect(conn).get_table_names()) - {
                    "alembic_version"
                } == set(Base.metadata.tables.keys())

            for rev in ("g83c712e49a0", "f72c401a908b", "e4d63b721a90", "base"):
                with engine.begin() as conn:
                    cfg.attributes["connection"] = conn
                    command.downgrade(cfg, rev)

            with engine.connect() as conn:
                remaining = set(inspect(conn).get_table_names()) - {"alembic_version"}
                assert remaining == set()

            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
                assert set(inspect(conn).get_table_names()) - {
                    "alembic_version"
                } == set(Base.metadata.tables.keys())
        finally:
            engine.dispose()


def test_schema_convergence_across_upgrade_paths(tmp_path: Path) -> None:
    """Fresh head, 4.0->head, and 4.1->head converge to identical schemas on the active DB."""
    fingerprints: dict[str, dict[str, dict[str, Any]]] = {}
    paths = (
        ("fresh", ["head"]),
        ("from_4_0", ["e4d63b721a90", "head"]),
        ("from_4_1", ["g83c712e49a0", "head"]),
    )
    for label, steps in paths:
        with _ephemeral_db_target(tmp_path, prefix=f"bsm_conv_{label}") as target:
            cfg = _make_alembic_config(target.sync_url)
            engine = _create_sync_engine(target.sync_url)
            try:
                for step in steps:
                    with engine.begin() as conn:
                        cfg.attributes["connection"] = conn
                        command.upgrade(cfg, step)
                with engine.connect() as conn:
                    fingerprints[label] = _schema_fingerprint(conn)
            finally:
                engine.dispose()

    assert fingerprints["fresh"] == fingerprints["from_4_0"]
    assert fingerprints["fresh"] == fingerprints["from_4_1"]


def test_migrated_schema_matches_orm_metadata(tmp_path: Path) -> None:
    """Migrated schema must match Base.metadata tables, columns, PKs, FKs, and indexes."""
    with _ephemeral_db_target(tmp_path, prefix="bsm_meta") as target:
        cfg = _make_alembic_config(target.sync_url)
        engine = _create_sync_engine(target.sync_url)
        try:
            with engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")

            with engine.connect() as conn:
                insp = inspect(conn)
                actual_tables = set(insp.get_table_names()) - {"alembic_version"}
                expected_tables = set(Base.metadata.tables.keys())
                assert actual_tables == expected_tables

                for table_name, table in Base.metadata.tables.items():
                    actual_cols = {c["name"]: c for c in insp.get_columns(table_name)}
                    expected_cols = {c.name: c for c in table.columns}
                    assert set(actual_cols.keys()) == set(
                        expected_cols.keys()
                    ), f"Column mismatch in table {table_name}"

                    for col_name, orm_col in expected_cols.items():
                        assert bool(actual_cols[col_name]["nullable"]) == bool(
                            orm_col.nullable
                        ), f"Nullability mismatch on {table_name}.{col_name}"

                    actual_pk = set(
                        insp.get_pk_constraint(table_name).get("constrained_columns")
                        or ()
                    )
                    expected_pk = {c.name for c in table.primary_key.columns}
                    assert (
                        actual_pk == expected_pk
                    ), f"PK mismatch in table {table_name}"

                    actual_fks = {
                        (
                            tuple(fk["constrained_columns"]),
                            fk["referred_table"],
                            tuple(fk["referred_columns"]),
                        ): (fk.get("options") or {}).get("ondelete")
                        for fk in insp.get_foreign_keys(table_name)
                    }
                    for orm_fk in table.foreign_key_constraints:
                        key = (
                            tuple(c.name for c in orm_fk.columns),
                            orm_fk.referred_table.name,
                            tuple(el.column.name for el in orm_fk.elements),
                        )
                        assert (
                            key in actual_fks
                        ), f"Missing FK {key} in table {table_name}"
                        if orm_fk.ondelete:
                            assert (
                                actual_fks[key] or ""
                            ).upper() == orm_fk.ondelete.upper(), (
                                f"FK ondelete mismatch on {table_name} {key}"
                            )

                    actual_index_cols = {
                        tuple(idx["column_names"])
                        for idx in insp.get_indexes(table_name)
                    }
                    # Unique constraints also materialize as indexes on PostgreSQL/MariaDB.
                    for uq in insp.get_unique_constraints(table_name):
                        actual_index_cols.add(tuple(uq["column_names"]))
                    for orm_idx in table.indexes:
                        idx_cols = tuple(c.name for c in orm_idx.columns)
                        assert (
                            idx_cols in actual_index_cols
                        ), f"Missing index on {table_name}{idx_cols}"

                if target.dialect == "sqlite":
                    ctx = MigrationContext.configure(conn)
                    assert compare_metadata(ctx, Base.metadata) == []
        finally:
            engine.dispose()


def test_migration_scripts_and_models_dialect_safety_contracts() -> None:
    """Guard against #577-class PostgreSQL/MariaDB incompatibilities statically."""
    # 1. Inspect every migration file AST for raw Boolean server_defaults and backticks
    migration_files = sorted(_MIGRATIONS_DIR.glob("*.py"))
    assert migration_files, "Expected at least one Alembic migration file"

    for path in migration_files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue

            # Check sa.Column(..., sa.Boolean(), ..., server_default=...)
            func_name = (
                node.func.attr
                if isinstance(node.func, ast.Attribute)
                else getattr(node.func, "id", "")
            )
            if func_name == "Column":
                is_bool_col = any(
                    isinstance(arg, ast.Call)
                    and (
                        (
                            isinstance(arg.func, ast.Attribute)
                            and arg.func.attr == "Boolean"
                        )
                        or (isinstance(arg.func, ast.Name) and arg.func.id == "Boolean")
                    )
                    for arg in node.args
                )
                if is_bool_col:
                    for kw in node.keywords:
                        if kw.arg != "server_default":
                            continue
                        val = kw.value
                        # Disallow raw string/int constants like "0", "1", 0, 1
                        assert not isinstance(val, ast.Constant), (
                            f"{path.name}:{node.lineno}: Boolean column must use "
                            "sa.true()/sa.false() for server_default, not a literal"
                        )
                        # Disallow sa.text("0") / sa.text("1")
                        if (
                            isinstance(val, ast.Call)
                            and isinstance(val.func, ast.Attribute)
                            and val.func.attr == "text"
                            and val.args
                            and isinstance(val.args[0], ast.Constant)
                            and str(val.args[0].value).strip() in {"0", "1"}
                        ):
                            pytest.fail(
                                f"{path.name}:{node.lineno}: Boolean column uses "
                                f"sa.text({val.args[0].value!r}); use sa.true()/sa.false()"
                            )

            # Check sa.text("...") / text("...") for SQLite/MySQL backticks
            if func_name == "text" and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                    assert "`" not in arg0.value, (
                        f"{path.name}:{node.lineno}: raw SQL contains backtick "
                        "identifier quoting incompatible with PostgreSQL"
                    )

    # 2. Every ORM DateTime column with a timezone-aware Python default must declare timezone=True
    for table_name, table in Base.metadata.tables.items():
        for col in table.columns:
            if not isinstance(col.type, sa.DateTime):
                continue
            default = col.default
            if default is not None and callable(default.arg):
                try:
                    sample = default.arg(None)
                except TypeError:
                    sample = default.arg()
                if isinstance(sample, datetime) and sample.tzinfo is not None:
                    assert col.type.timezone is True, (
                        f"{table_name}.{col.name} has a timezone-aware Python default "
                        "but is not declared DateTime(timezone=True)"
                    )

    # 3. All UNIX epoch, uint32 WebAuthn sign_count, and lifetime playtime columns must be BigInteger
    required_bigint_cols = (
        ("registration_tokens", "expires"),
        ("player_server_stats", "total_playtime_seconds"),
        ("integration_tokens", "created_at"),
        ("integration_tokens", "expires_at"),
        ("integration_tokens", "last_used_at"),
        ("integration_tokens", "revoked_at"),
        ("login_sessions", "created_at"),
        ("login_sessions", "last_seen_at"),
        ("login_sessions", "expires_at"),
        ("login_sessions", "verified_at"),
        ("login_sessions", "revoked_at"),
        ("account_security", "pending_until"),
        ("auth_throttle", "window"),
        ("auth_security_events", "timestamp"),
        ("trusted_devices", "created_at"),
        ("trusted_devices", "last_used_at"),
        ("trusted_devices", "expires_at"),
        ("trusted_devices", "revoked_at"),
        ("passkey_credentials", "sign_count"),
        ("passkey_credentials", "created_at"),
        ("passkey_credentials", "last_used_at"),
        ("passkey_credentials", "revoked_at"),
        ("passkey_challenges", "created_at"),
        ("passkey_challenges", "expires_at"),
    )
    for table_name, col_name in required_bigint_cols:
        col = Base.metadata.tables[table_name].c[col_name]
        assert isinstance(col.type, sa.BigInteger), (
            f"{table_name}.{col_name} must use BigInteger to avoid int32/Year-2038 "
            f"overflow on PostgreSQL and MariaDB (found {col.type!r})"
        )


# ---------------------------------------------------------------------------
# Part B: All 33 ORM Tables Multi-DB Coverage (SQLite / PostgreSQL / MariaDB)
# ---------------------------------------------------------------------------


def test_all_orm_tables_are_covered_by_matrix() -> None:
    """Fail immediately if a new SQLAlchemy model is added without multi-DB coverage."""
    actual_tables = set(Base.metadata.tables.keys())
    missing = actual_tables - ALL_COVERED_TABLES
    extra = ALL_COVERED_TABLES - actual_tables
    assert not missing, f"Tables missing from ALL_COVERED_TABLES: {sorted(missing)}"
    assert not extra, f"Removed tables still in ALL_COVERED_TABLES: {sorted(extra)}"


async def test_all_tables_async_crud_defaults_and_timezones(db: Database) -> None:
    """Exercise async INSERT, ORM defaults, UTC DateTime, JSON, UPDATE, and DELETE on all 33 tables."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    later = now + timedelta(hours=2)
    epoch = int(now.timestamp())
    token_digest = hashlib.sha256(b"matrix-invite").hexdigest()
    cred_digest = hashlib.sha256(b"matrix-token").hexdigest()
    device_digest = hashlib.sha256(b"matrix-device").hexdigest()

    # Phase 1: INSERT parent and standalone rows + dependent rows across all 33 tables
    async with db.session_manager() as session:
        user = User(
            username="matrix_user",
            hashed_password="hashed-password",
            role="admin",
            full_name="Matrix Admin",
            email="admin@example.com",
        )
        server = Server(
            server_name="matrix_srv",
            custom={"region": "us-west"},
            last_player_activity_at=now,
        )
        plugin = Plugin(
            plugin_name="matrix_plugin",
            enabled=True,
            version="1.2.3",
            author="BSM",
        )
        plugin_setting = PluginSetting(
            plugin_name="matrix_plugin",
            settings={"nested": [1, 2, 3], "flag": True},
        )
        setting = Setting(key="matrix.setting", value={"enabled": True, "count": 5})
        reg_token = RegistrationToken(
            token_digest=token_digest,
            role="user",
            permission_mode="custom",
            permissions=["servers:read"],
            expires=epoch + 3600,
        )
        player_group = PlayerGroup(
            name="MatrixVIP",
            color="#3b82f6",
            description="VIP players",
            is_public=True,
        )
        diag_row = DiagnosticHistoryRow(
            id="d" * 32,
            instance_id="i" * 32,
            timestamp=float(epoch),
            subsystem="db",
            correlation_id="corr-1",
            owner="system",
            code="OK",
            outcome="success",
            operation_id="op-1",
            record={"latency_ms": 1.5},
        )
        schedule = Schedule(
            schedule_id="matrix-sched",
            configuration={
                "task": "backup:create",
                "targets": {"servers": ["matrix_srv"]},
            },
            state={"status": "waiting"},
        )
        exec_group = ExecutionGroup(
            group_id="g" * 32,
            schedule_id="matrix-sched",
            slot="schedule:matrix-sched:sig:2026-12-28T03:00:00+00:00",
            status="running",
            task_name="backup:create",
            options_snapshot={"full": True},
            created_at=now.isoformat(),
            started_at=now.isoformat(),
        )
        mp_source = MarketplaceSource(
            id="src-matrix-1",
            name="Matrix Catalog",
            source_type="github",
            location="owner/repo",
            cached_catalog=[{"id": "p1"}],
            last_synced_at=now,
        )

        session.add_all(
            [
                user,
                server,
                plugin,
                plugin_setting,
                setting,
                reg_token,
                player_group,
                diag_row,
                schedule,
                exec_group,
                mp_source,
            ]
        )
        await session.flush()

        # Child & identity-scoped rows
        player = Player(
            player_name="MatrixSteve",
            xuid="2535400000000099",
            alias="Steve",
            notes="Verified player",
            user_id=user.id,
            first_seen_at=now,
            last_seen_at=later,
            last_server="matrix_srv",
            custom={"rank": "gold"},
        )
        server_ban = ServerBan(
            server_id=server.id,
            player_name="BadPlayer",
            xuid="2535400000000088",
            reason="griefing",
            expires_at=later,
            banned_by_user_id=user.id,
            unban_schedule_id="matrix-sched",
        )
        audit_log = AuditLog(
            user_id=user.id,
            action="matrix.audit",
            details={"actor": "matrix_user"},
        )
        target_exec = TargetExecution(
            execution_id="e" * 32,
            group_id=exec_group.group_id,
            schedule_id="matrix-sched",
            target_key="servers:matrix_srv",
            target_payload={"server_name": "matrix_srv"},
            status="queued",
            idempotency_key="idem-matrix-1",
        )
        mp_install = MarketplaceInstallation(
            plugin_name="matrix_plugin",
            source_id=mp_source.id,
            source_name=mp_source.name,
            source_plugin_id="p1",
            installed_version="1.2.3",
            sha256="a" * 64,
        )

        # Access / auth / credential tables (access_revision id=1 is seeded by g83c712e49a0)
        access_rev = await session.get(AccessRevision, 1)
        assert access_rev is not None
        access_rev.revision += 1

        acct_srv_access = AccountServerAccess(
            owner_id=user.access_id, assigned_only=True
        )
        acct_perms = AccountPermissions(
            owner_id=user.access_id, mode="custom", permissions=["servers:read"]
        )
        srv_grant = ServerAccessGrant(
            owner_id=user.access_id,
            server_id=server.access_id,
            permissions=["server:start"],
        )
        int_token = IntegrationToken(
            id="t" * 32,
            owner_id=user.access_id,
            name="CI Token",
            digest=cred_digest,
            permissions=["servers:read"],
            server_ids=[server.access_id],
            created_at=epoch,
            expires_at=epoch + 3600,
        )
        login_sess = LoginSession(
            id="l" * 32,
            owner_id=user.access_id,
            name="Browser",
            user_agent="pytest",
            ip_address="127.0.0.1",
            created_at=epoch,
            last_seen_at=epoch,
            expires_at=epoch + 7200,
            verified_at=epoch,
        )
        acct_sec = AccountSecurity(
            owner_id=user.access_id,
            totp_secret="encrypted-secret",
            recovery_hashes=["h1", "h2"],
        )
        auth_throttle = AuthThrottle(key="login:127.0.0.1", window=epoch, attempts=2)
        auth_event = AuthSecurityEvent(
            id="a" * 32,
            owner_id=user.access_id,
            action="login.succeeded",
            timestamp=epoch,
            details={"method": "password"},
        )
        trusted_dev = TrustedDevice(
            id="v" * 32,
            owner_id=user.access_id,
            token_digest=device_digest,
            auth_revision=user.auth_revision,
            name="Laptop",
            user_agent="pytest",
            ip_address="127.0.0.1",
            created_at=epoch,
            last_used_at=epoch,
            expires_at=epoch + 86400,
        )
        passkey_cred = PasskeyCredential(
            id="p" * 32,
            owner_id=user.access_id,
            credential_id="cred-" + ("x" * 100),
            public_key="pub-key-b64",
            name="Security Key",
            transports=["usb", "nfc"],
            created_at=epoch,
        )
        passkey_chal = PasskeyChallenge(
            id="c" * 32,
            owner_id=user.access_id,
            purpose="authentication",
            challenge="chal-unique-1",
            rp_id="localhost",
            created_at=epoch,
            expires_at=epoch + 300,
        )

        session.add_all(
            [
                player,
                server_ban,
                audit_log,
                target_exec,
                mp_install,
                acct_srv_access,
                acct_perms,
                srv_grant,
                int_token,
                login_sess,
                acct_sec,
                auth_throttle,
                auth_event,
                trusted_dev,
                passkey_cred,
                passkey_chal,
            ]
        )
        await session.flush()

        # Player child tables
        player_sess = PlayerSession(
            player_id=player.id,
            server_name="matrix_srv",
            connected_at=now,
            disconnected_at=later,
            duration_seconds=7200,
            disconnect_reason="observed",
        )
        player_stats = PlayerServerStats(
            player_id=player.id,
            server_name="matrix_srv",
            total_sessions=3,
            total_playtime_seconds=7200,
            first_seen_at=now,
            last_seen_at=later,
        )
        name_hist = PlayerNameHistory(
            player_id=player.id,
            xuid=player.xuid,
            old_name="OldSteve",
            new_name="MatrixSteve",
        )
        mod_event = PlayerModerationEvent(
            player_id=player.id,
            xuid=player.xuid,
            player_name="MatrixSteve",
            server_name="matrix_srv",
            action="warn",
            reason="testing",
            expires_at=later,
            actor_user_id=user.id,
            actor_username="matrix_user",
        )
        group_member = PlayerGroupMember(
            group_id=player_group.id,
            player_id=player.id,
        )

        session.add_all([player_sess, player_stats, name_hist, mod_event, group_member])
        await session.commit()

        user_id = user.id
        user_access_id = user.access_id
        server_id = server.id
        server_access_id = server.access_id
        player_id = player.id
        group_id = player_group.id

    # Phase 2: Fresh session READ & UPDATE verification across all 33 tables
    async with db.session_manager() as session:
        # Verify every single one of the 33 tables has at least 1 row
        for table_name in sorted(ALL_COVERED_TABLES):
            count = (
                await session.execute(text(f"SELECT COUNT(*) FROM {table_name}"))
            ).scalar_one()
            assert count >= 1, f"Table {table_name} was not populated"

        # Spot-check defaults, UTC timestamps, booleans, and JSON round-trips
        u = await session.get(User, user_id)
        assert u is not None
        assert u.is_active is True
        assert u.theme == "default"
        u.full_name = "Updated Matrix Admin"

        s = await session.get(Server, server_id)
        assert s is not None
        assert s.autoupdate is False
        assert s.autostart is False
        assert _as_utc(s.last_player_activity_at) == now
        assert s.custom == {"region": "us-west"}

        ban = (
            await session.execute(
                select(ServerBan).where(ServerBan.server_id == server_id)
            )
        ).scalar_one()
        assert ban.banned_at is not None
        assert _as_utc(ban.expires_at) == later

        al = (
            await session.execute(select(AuditLog).where(AuditLog.user_id == user_id))
        ).scalar_one()
        assert al.timestamp is not None
        assert al.details == {"actor": "matrix_user"}

        ls = await session.get(LoginSession, "l" * 32)
        assert ls is not None
        assert ls.authentication_method == "unknown"
        assert ls.factor_verified is False

        p = await session.get(Player, player_id)
        assert p is not None
        assert _as_utc(p.first_seen_at) == now
        assert _as_utc(p.last_seen_at) == later
        assert p.custom == {"rank": "gold"}

        me = (
            await session.execute(
                select(PlayerModerationEvent).where(
                    PlayerModerationEvent.player_id == player_id
                )
            )
        ).scalar_one()
        assert me.status == "active"
        assert me.created_at is not None

        nh = (
            await session.execute(
                select(PlayerNameHistory).where(
                    PlayerNameHistory.player_id == player_id
                )
            )
        ).scalar_one()
        assert nh.source == "observed"
        assert nh.changed_at is not None

        ms = await session.get(MarketplaceSource, "src-matrix-1")
        assert ms is not None
        assert ms.enabled is True
        assert ms.allow_insecure is False
        assert ms.created_at is not None
        assert _as_utc(ms.last_synced_at) == now

        await session.commit()

    # Phase 3: Fresh session verify UPDATE persisted & DELETE cleanly
    async with db.session_manager() as session:
        u = await session.get(User, user_id)
        assert u is not None and u.full_name == "Updated Matrix Admin"

        # Clean up leaf rows first, then parents
        for model_cls in (
            PlayerGroupMember,
            PlayerModerationEvent,
            PlayerNameHistory,
            PlayerServerStats,
            PlayerSession,
            Player,
            PlayerGroup,
            TargetExecution,
            ExecutionGroup,
            Schedule,
            MarketplaceInstallation,
            MarketplaceSource,
            ServerBan,
            AuditLog,
            Server,
            User,
            Setting,
            PluginSetting,
            Plugin,
            RegistrationToken,
            DiagnosticHistoryRow,
            AccountServerAccess,
            AccountPermissions,
            ServerAccessGrant,
            IntegrationToken,
            LoginSession,
            AccountSecurity,
            AuthThrottle,
            AuthSecurityEvent,
            TrustedDevice,
            PasskeyCredential,
            PasskeyChallenge,
        ):
            await session.execute(delete(model_cls))
        await session.commit()

        assert await session.get(User, user_id) is None
        assert await session.get(Server, server_id) is None
        assert await session.get(PlayerGroup, group_id) is None
        assert (
            await session.get(ServerAccessGrant, (user_access_id, server_access_id))
            is None
        )


async def test_foreign_key_cascade_and_set_null_across_dialects(db: Database) -> None:
    """Verify DB-level ON DELETE CASCADE and ON DELETE SET NULL on migrated tables."""
    now = datetime.now(timezone.utc).replace(microsecond=0)

    async with db.session_manager() as session:
        user = User(username="fk_user", hashed_password="pw", role="admin")
        server = Server(server_name="fk_srv")
        group = PlayerGroup(name="fk_group")
        mp_source = MarketplaceSource(
            id="fk-src-1",
            name="FK Source",
            source_type="github",
            location="org/repo",
        )
        exec_group = ExecutionGroup(
            group_id="f" * 32,
            schedule_id="fk-sched",
            slot="slot-fk",
            status="running",
            created_at=now.isoformat(),
        )
        session.add_all([user, server, group, mp_source, exec_group])
        await session.flush()

        player = Player(
            player_name="fk_player", xuid="2535400000000777", user_id=user.id
        )
        ban = ServerBan(
            server_id=server.id,
            player_name="fk_player",
            xuid="2535400000000777",
            banned_by_user_id=user.id,
        )
        audit = AuditLog(user_id=user.id, action="fk.test", details={})
        mp_install = MarketplaceInstallation(
            plugin_name="fk_plugin",
            source_id=mp_source.id,
            source_plugin_id="fk_p1",
        )
        target_exec = TargetExecution(
            execution_id="x" * 32,
            group_id=exec_group.group_id,
            schedule_id="fk-sched",
            target_key="servers:fk_srv",
            status="queued",
            idempotency_key="fk-idem-1",
        )
        session.add_all([player, ban, audit, mp_install, target_exec])
        await session.flush()

        p_sess = PlayerSession(
            player_id=player.id, server_name="fk_srv", connected_at=now
        )
        p_stats = PlayerServerStats(player_id=player.id, server_name="fk_srv")
        p_hist = PlayerNameHistory(
            player_id=player.id, old_name="old", new_name="fk_player"
        )
        p_mod = PlayerModerationEvent(
            player_id=player.id,
            player_name="fk_player",
            action="kick",
            actor_user_id=user.id,
        )
        p_member = PlayerGroupMember(group_id=group.id, player_id=player.id)
        session.add_all([p_sess, p_stats, p_hist, p_mod, p_member])
        await session.commit()

        user_id = user.id
        server_id = server.id
        player_id = player.id
        ban_id = ban.id
        audit_id = audit.id
        mod_id = p_mod.id

    # 1. ON DELETE SET NULL: deleting User nulls FKs on audit_logs, players, server_bans, moderation
    async with db.session_manager() as session:
        await session.execute(delete(User).where(User.id == user_id))
        await session.execute(
            delete(MarketplaceSource).where(MarketplaceSource.id == "fk-src-1")
        )
        await session.commit()

    async with db.session_manager() as session:
        assert (await session.get(AuditLog, audit_id)).user_id is None
        assert (await session.get(Player, player_id)).user_id is None
        assert (await session.get(ServerBan, ban_id)).banned_by_user_id is None
        assert (await session.get(PlayerModerationEvent, mod_id)).actor_user_id is None
        assert (
            await session.get(MarketplaceInstallation, "fk_plugin")
        ).source_id is None

    # 2. ON DELETE CASCADE: deleting Server, Player, ExecutionGroup removes children
    async with db.session_manager() as session:
        await session.execute(delete(Server).where(Server.id == server_id))
        await session.execute(delete(Player).where(Player.id == player_id))
        await session.execute(
            delete(ExecutionGroup).where(ExecutionGroup.group_id == "f" * 32)
        )
        await session.commit()

    async with db.session_manager() as session:
        assert await session.get(ServerBan, ban_id) is None
        assert (
            await session.execute(
                select(PlayerSession).where(PlayerSession.player_id == player_id)
            )
        ).scalars().all() == []
        assert (
            await session.execute(
                select(PlayerServerStats).where(
                    PlayerServerStats.player_id == player_id
                )
            )
        ).scalars().all() == []
        assert (
            await session.execute(
                select(PlayerNameHistory).where(
                    PlayerNameHistory.player_id == player_id
                )
            )
        ).scalars().all() == []
        assert (
            await session.execute(
                select(PlayerGroupMember).where(
                    PlayerGroupMember.player_id == player_id
                )
            )
        ).scalars().all() == []
        assert await session.get(TargetExecution, "x" * 32) is None
        # Moderation event uses ON DELETE SET NULL on player_id
        mod_row = await session.get(PlayerModerationEvent, mod_id)
        assert mod_row is not None and mod_row.player_id is None


async def test_unique_constraints_enforced_across_dialects(db: Database) -> None:
    """Verify key unique constraints and unique indexes raise IntegrityError."""
    async with db.session_manager() as session:
        srv = Server(server_name="uq_srv")
        player = Player(player_name="uq_player", xuid="2535400000000555")
        session.add_all([srv, player])
        await session.flush()

        session.add(
            ServerBan(
                server_id=srv.id, player_name="uq_player", xuid="2535400000000555"
            )
        )
        session.add(PlayerServerStats(player_id=player.id, server_name="uq_srv"))
        session.add(
            RegistrationToken(
                token_digest="b" * 64, role="user", expires=int(time.time()) + 60
            )
        )
        session.add(
            PasskeyCredential(
                id="k" * 32,
                owner_id="o" * 32,
                credential_id="unique-cred-id",
                public_key="pub",
                name="Key 1",
                transports=[],
                created_at=1,
            )
        )
        await session.commit()
        srv_id = srv.id
        player_id = player.id

    duplicate_inserts = [
        ServerBan(server_id=srv_id, player_name="dup", xuid="2535400000000555"),
        PlayerServerStats(player_id=player_id, server_name="uq_srv"),
        RegistrationToken(
            token_digest="b" * 64, role="admin", expires=int(time.time()) + 60
        ),
        PasskeyCredential(
            id="m" * 32,
            owner_id="o" * 32,
            credential_id="unique-cred-id",
            public_key="pub2",
            name="Key 2",
            transports=[],
            created_at=2,
        ),
    ]

    for dup in duplicate_inserts:
        async with db.session_manager() as session:
            session.add(dup)
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()


async def test_bigint_post_2038_epochs_and_uint32_counters_across_dialects(
    db: Database,
) -> None:
    """Verify values > 2^31-1 persist cleanly across SQLite, PostgreSQL, and MariaDB."""
    post_2038 = 2_500_000_000  # Year 2049 (> signed int32 max 2,147,483,647)
    uint32_sign_count = 3_500_000_000  # Valid WebAuthn uint32 (> signed int32 max)
    large_playtime = 3_000_000_000

    async with db.session_manager() as session:
        player = Player(player_name="y2038_player", xuid="2535400000002038")
        session.add(player)
        await session.flush()

        session.add_all(
            [
                RegistrationToken(
                    token_digest="f" * 64, role="user", expires=post_2038
                ),
                PlayerServerStats(
                    player_id=player.id,
                    server_name="y2038_srv",
                    total_sessions=10,
                    total_playtime_seconds=large_playtime,
                ),
                IntegrationToken(
                    id="1" * 32,
                    owner_id="2" * 32,
                    name="Future Token",
                    digest="3" * 64,
                    permissions=["servers:read"],
                    created_at=post_2038,
                    expires_at=post_2038 + 3600,
                    last_used_at=post_2038 + 60,
                    revoked_at=post_2038 + 120,
                ),
                LoginSession(
                    id="4" * 32,
                    owner_id="2" * 32,
                    name="Future Session",
                    user_agent="pytest",
                    ip_address="127.0.0.1",
                    created_at=post_2038,
                    last_seen_at=post_2038 + 10,
                    expires_at=post_2038 + 7200,
                    verified_at=post_2038,
                    revoked_at=post_2038 + 20,
                ),
                AccountSecurity(
                    owner_id="2" * 32,
                    pending_until=post_2038 + 600,
                ),
                AuthThrottle(key="future:127.0.0.1", window=post_2038, attempts=1),
                AuthSecurityEvent(
                    id="5" * 32,
                    owner_id="2" * 32,
                    action="login.succeeded",
                    timestamp=post_2038,
                    details={},
                ),
                TrustedDevice(
                    id="6" * 32,
                    owner_id="2" * 32,
                    token_digest="7" * 64,
                    auth_revision=0,
                    name="Future Device",
                    user_agent="pytest",
                    ip_address="127.0.0.1",
                    created_at=post_2038,
                    last_used_at=post_2038 + 30,
                    expires_at=post_2038 + 86400,
                    revoked_at=post_2038 + 40,
                ),
                PasskeyCredential(
                    id="8" * 32,
                    owner_id="2" * 32,
                    credential_id="future-passkey-cred",
                    public_key="pub",
                    sign_count=uint32_sign_count,
                    name="Future Key",
                    transports=["internal"],
                    created_at=post_2038,
                    last_used_at=post_2038 + 50,
                    revoked_at=post_2038 + 60,
                ),
                PasskeyChallenge(
                    id="9" * 32,
                    owner_id="2" * 32,
                    purpose="authentication",
                    challenge="future-challenge-1",
                    rp_id="localhost",
                    created_at=post_2038,
                    expires_at=post_2038 + 300,
                ),
            ]
        )
        await session.commit()
        player_id = player.id

    async with db.session_manager() as session:
        reg = (
            await session.execute(
                select(RegistrationToken).where(
                    RegistrationToken.token_digest == "f" * 64
                )
            )
        ).scalar_one()
        assert reg.expires == post_2038

        stats = (
            await session.execute(
                select(PlayerServerStats).where(
                    PlayerServerStats.player_id == player_id
                )
            )
        ).scalar_one()
        assert stats.total_playtime_seconds == large_playtime

        pk = await session.get(PasskeyCredential, "8" * 32)
        assert pk is not None
        assert pk.sign_count == uint32_sign_count
        assert pk.created_at == post_2038

        ls = await session.get(LoginSession, "4" * 32)
        assert ls is not None and ls.expires_at == post_2038 + 7200

        td = await session.get(TrustedDevice, "6" * 32)
        assert td is not None and td.expires_at == post_2038 + 86400

        th = await session.get(AuthThrottle, "future:127.0.0.1")
        assert th is not None and th.window == post_2038
