import json
import os
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from bedrock_server_manager.config import bcm_config


@pytest.fixture
def clean_env(monkeypatch):
    """Ensure environment variables don't bleed into bcm_config tests."""
    monkeypatch.delenv("BSM_DATA_DIR", raising=False)
    monkeypatch.delenv("BSM_DB_URL", raising=False)
    monkeypatch.delenv("BSM_CONFIG_DIR", raising=False)
    monkeypatch.delenv("BSM_LOG_LEVEL", raising=False)
    monkeypatch.delenv("BSM_CONSOLE_LOG_LEVEL", raising=False)
    monkeypatch.delenv("BSM_LOG_KEEP", raising=False)
    monkeypatch.delenv("BSM_LOG_MAX_BYTES", raising=False)
    monkeypatch.delenv("BSM_LOG_BACKUP_COUNT", raising=False)

    # Also clean up the module-level globals so they don't bleed across tests
    bcm_config.set_custom_config_dir(None)
    bcm_config.set_custom_data_dir(None)
    bcm_config.set_custom_db_url(None)
    bcm_config.set_custom_log_level(None)
    bcm_config.set_custom_console_log_level(None)
    yield
    bcm_config.set_custom_config_dir(None)
    bcm_config.set_custom_data_dir(None)
    bcm_config.set_custom_db_url(None)
    bcm_config.set_custom_log_level(None)
    bcm_config.set_custom_console_log_level(None)


def test_get_config_dir_and_path(isolated_bcm_config, monkeypatch):
    """Test get_config_dir priority (CLI override, env var, default) and get_config_path."""
    expected = os.path.join(
        str(isolated_bcm_config), "bootstrap", "bedrock_server_manager.json"
    )
    assert bcm_config.get_config_path() == expected

    bcm_config.set_custom_config_dir("/cli/config")
    assert bcm_config.get_config_dir() == "/cli/config"
    bcm_config.set_custom_config_dir(None)

    monkeypatch.setenv("BSM_CONFIG_DIR", "/env/config")
    assert bcm_config.get_config_dir() == "/env/config"
    monkeypatch.delenv("BSM_CONFIG_DIR", raising=False)

    mock_user_config_dir = MagicMock(return_value="/default/config")
    monkeypatch.setattr(
        "bedrock_server_manager.config.bcm_config.user_config_dir", mock_user_config_dir
    )
    assert bcm_config.get_config_dir() == "/default/config"


def test_load_config_priority(clean_env, monkeypatch, tmp_path):
    """Test priority order: 1. CLI Override, 2. Env Var, 3. Config File, 4. Default"""
    mock_config_dir = tmp_path / "mock_config"
    mock_config_dir.mkdir()

    bcm_config.set_custom_config_dir(str(mock_config_dir))

    # The tests use "bedrock_server_manager.json" matching the original file name string
    config_file = mock_config_dir / "bedrock_server_manager.json"
    with open(config_file, "w") as f:
        json.dump(
            {
                "data_dir": "/file/data",
                "db_url": "sqlite:////file/db.sqlite",
                "logging_level": "WARNING",
            },
            f,
        )

    # Test Config File Only
    config = bcm_config.load_config()
    assert config["data_dir"] == "/file/data"
    assert config["db_url"] == "sqlite:////file/db.sqlite"
    assert config["logging_level"] == "WARNING"

    # Test Env Var overrides Config File
    monkeypatch.setenv("BSM_DATA_DIR", "/env/data")
    monkeypatch.setenv("BSM_DB_URL", "sqlite:////env/db.sqlite")
    monkeypatch.setenv("BSM_LOG_LEVEL", "error")

    config = bcm_config.load_config()
    assert config["data_dir"] == "/env/data"
    assert config["db_url"] == "sqlite:////env/db.sqlite"
    assert config["logging_level"] == "ERROR"

    # Test CLI Override overrides Env Var
    bcm_config.set_custom_data_dir("/cli/data")
    bcm_config.set_custom_log_level("debug")
    bcm_config.set_custom_db_url("sqlite:////cli/db.sqlite")

    config = bcm_config.load_config()
    assert config["data_dir"] == "/cli/data"
    assert config["db_url"] == "sqlite:////cli/db.sqlite"
    assert config["logging_level"] == "DEBUG"


def test_load_config_defaults(clean_env, monkeypatch, tmp_path):
    """Test load_config creates defaults if file is missing and env vars are not set."""
    mock_config_dir = tmp_path / "mock_config"
    mock_config_dir.mkdir()

    bcm_config.set_custom_config_dir(str(mock_config_dir))

    config = bcm_config.load_config()

    assert "data_dir" in config
    assert "db_url" in config
    assert "logging_level" in config
    assert config["data_dir"] == os.path.join(str(mock_config_dir), "data")
    assert (
        config["db_url"]
        == f"sqlite:///{os.path.join(str(mock_config_dir), 'db', 'bedrock-server-manager.db')}"
    )
    assert config["logging_level"] == "DEBUG"
    assert config["console_logging_level"] == "INFO"
    assert config["log_keep"] == 5
    assert config["log_max_bytes"] == 10 * 1024 * 1024
    assert config["log_backup_count"] == 4
    # Ensure config file is not implicitly written by load_config
    assert not os.path.exists(
        os.path.join(str(mock_config_dir), "bootstrap", "bedrock_server_manager.json")
    )


def test_load_config_invalid_json(clean_env, tmp_path, caplog):
    """Test load_config handles invalid JSON gracefully."""
    mock_config_dir = tmp_path / "mock_config"
    mock_config_dir.mkdir()

    bcm_config.set_custom_config_dir(str(mock_config_dir))

    config_file = mock_config_dir / "bedrock_server_manager.json"
    with open(config_file, "w") as f:
        f.write("{invalid json}")

    from bedrock_server_manager.error import ConfigurationError

    with pytest.raises(ConfigurationError):
        bcm_config.load_config()
    with pytest.raises(ConfigurationError):
        bcm_config.set_config_value("logging_level", "DEBUG")
    assert Path(bcm_config.get_config_path()).read_text() == "{invalid json}"
    assert "Failed to load configuration file" in caplog.text


def test_set_and_get_config_value(isolated_bcm_config):
    """Test set_config_value and get_config_value for nested and top-level keys."""
    # Top level
    bcm_config.set_config_value("test_key", "test_value")
    assert bcm_config.get_config_value("test_key") == "test_value"

    # Nested key
    bcm_config.set_config_value("nested", {"key": "val"})
    assert bcm_config.get_config_value("nested.key") == "val"

    # Default value
    assert bcm_config.get_config_value("nonexistent", "default") == "default"
    assert bcm_config.get_config_value("nested.nonexistent", "default") == "default"


def test_save_config_creates_dir(clean_env, tmp_path):
    """Test save_config successfully creates directory if it doesn't exist."""
    new_dir = tmp_path / "new_dir"

    bcm_config.set_custom_config_dir(str(new_dir))
    bcm_config.save_config({"key": "value"})

    assert new_dir.exists()
    assert (new_dir / "bootstrap" / "bedrock_server_manager.json").exists()


def test_save_config_error(isolated_bcm_config, monkeypatch, caplog):
    """Test save_config logs an error on failure."""

    def mock_makedirs(*args, **kwargs):
        raise OSError("Permission denied")

    monkeypatch.setattr("os.makedirs", mock_makedirs)
    from bedrock_server_manager.error import ConfigurationError

    with pytest.raises(ConfigurationError):
        bcm_config.save_config({"key": "value"})

    assert "Failed to save configuration file" in caplog.text


async def test_needs_setup(app_context):
    """Test needs_setup correctly identifies if admin users exist."""
    from sqlalchemy import delete

    from bedrock_server_manager.db.models import User

    app_context._needs_setup = None  # Reset cache

    async with app_context.db.session_manager() as db:
        await db.execute(delete(User))
        await db.commit()

    assert app_context.needs_setup is True

    app_context._needs_setup = None  # Reset cache

    async with app_context.db.session_manager() as db:
        db.add(User(username="test", hashed_password="pw", role="admin"))
        await db.commit()

    assert app_context.needs_setup is False


def test_invalid_save_and_replace_failure_preserve_existing_file(
    isolated_bcm_config, monkeypatch
):
    from bedrock_server_manager.error import ConfigurationError

    bcm_config.save_config({"custom": "valid"})
    path = Path(bcm_config.get_config_path())
    before = path.read_bytes()
    for data in (
        {"logging_level": "BAD"},
        {"db_url": "invalid"},
        {"custom": float("nan")},
        {"custom": object()},
    ):
        with pytest.raises(ConfigurationError):
            bcm_config.save_config(data)
        assert path.read_bytes() == before

    with monkeypatch.context() as mp:
        mp.setattr(
            bcm_config.os,
            "replace",
            lambda *args: (_ for _ in ()).throw(OSError("fail")),
        )
        with pytest.raises(ConfigurationError):
            bcm_config.save_config({"custom": "new"})
    assert path.read_bytes() == before
    assert not list(path.parent.glob(".bsm-config-*"))

    bcm_config.set_config_value("extension.nested.value", 42)
    assert bcm_config.get_config_value("extension.nested.value") == 42


def test_bootstrap_migration_preserves_unknown_files(isolated_bcm_config):
    root = Path(isolated_bcm_config)
    bootstrap_file = root / "bootstrap" / "bedrock_server_manager.json"
    if bootstrap_file.exists():
        bootstrap_file.unlink()
    legacy_file = root / "bedrock_server_manager.json"
    legacy_payload = {"data_dir": str(root / "legacy_data"), "logging_level": "DEBUG"}
    legacy_file.write_text(json.dumps(legacy_payload), encoding="utf-8")

    unknown = root / "custom.json"
    unknown.write_text("keep", encoding="utf-8")

    migrated = Path(bcm_config.get_config_path())
    assert migrated == bootstrap_file
    assert migrated.is_file()
    assert json.loads(migrated.read_text(encoding="utf-8")) == legacy_payload
    assert not legacy_file.exists()
    assert unknown.read_text(encoding="utf-8") == "keep"
    assert bcm_config.get_config_path() == str(migrated)


def test_bootstrap_migration_rejects_conflicts(isolated_bcm_config):
    from bedrock_server_manager.error import ConfigurationError

    root = Path(isolated_bcm_config)
    (root / "bedrock_server_manager.json").write_text("{}")
    with pytest.raises(ConfigurationError, match="Conflicting"):
        bcm_config.get_config_path()
    assert (root / "bedrock_server_manager.json").exists()


@pytest.mark.parametrize("driver", ["sqlite", "sqlite+aiosqlite"])
@pytest.mark.parametrize("source", ["cli", "env", "file"])
def test_explicit_database_selection_never_moves_files(
    clean_env, tmp_path, monkeypatch, driver, source
):
    bcm_config.set_custom_config_dir(str(tmp_path))
    legacy = tmp_path / "bedrock-server-manager.db"
    nested = tmp_path / "db" / legacy.name
    nested.parent.mkdir()
    # Neither validity nor user/server counts authorize touching an explicit DB.
    legacy.write_bytes(b"legacy database")
    nested.write_bytes(b"nested database")
    wal = Path(f"{legacy}-wal")
    wal.write_bytes(b"pending writes")
    url = f"{driver}:///{legacy}"
    if source == "cli":
        bcm_config.set_custom_db_url(url)
    elif source == "env":
        monkeypatch.setenv("BSM_DB_URL", url)
    else:
        bcm_config.save_config({"db_url": url})

    assert bcm_config.load_config()["db_url"] == url
    assert legacy.read_bytes() == b"legacy database"
    assert nested.read_bytes() == b"nested database"
    assert wal.read_bytes() == b"pending writes"


def test_legacy_default_preserves_live_database_and_wal(clean_env, tmp_path):
    import sqlite3

    bcm_config.set_custom_config_dir(str(tmp_path))
    legacy = tmp_path / "bedrock-server-manager.db"
    with closing(sqlite3.connect(legacy)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE settings (value TEXT)")
        db.execute("INSERT INTO settings VALUES ('retained')")
        db.commit()
        wal = Path(f"{legacy}-wal")
        before = wal.read_bytes()
        assert bcm_config.load_config()["db_url"] == f"sqlite:///{legacy}"
        assert wal.read_bytes() == before
        assert db.execute("SELECT value FROM settings").fetchone() == ("retained",)
    assert not (tmp_path / "db" / legacy.name).exists()


@pytest.mark.parametrize("invalid", [False, True])
def test_conflicting_default_databases_are_never_deleted(clean_env, tmp_path, invalid):
    import sqlite3

    from bedrock_server_manager.error import ConfigurationError

    bcm_config.set_custom_config_dir(str(tmp_path))
    legacy = tmp_path / "bedrock-server-manager.db"
    nested = tmp_path / "db" / legacy.name
    nested.parent.mkdir()
    for path in (legacy, nested):
        if invalid:
            path.write_bytes(b"unreadable database")
        else:
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE settings (value TEXT)")
                db.execute("INSERT INTO settings VALUES (?)", (path.name,))
                db.commit()
    before = {p: p.read_bytes() for p in (legacy, nested)}
    with pytest.raises(ConfigurationError, match="Both legacy and nested"):
        bcm_config.load_config()
    assert {p: p.read_bytes() for p in before} == before


def test_logging_bootstrap_config_roundtrip_and_env_overrides(
    clean_env, monkeypatch, tmp_path
):
    from bedrock_server_manager.error import ConfigurationError

    bcm_config.set_custom_config_dir(str(tmp_path))

    defaults = bcm_config.get_logging_config()
    assert defaults == {
        "logging_level": "DEBUG",
        "console_logging_level": "INFO",
        "log_keep": 5,
        "log_max_bytes": 10 * 1024 * 1024,
        "log_backup_count": 4,
    }

    updated = bcm_config.update_logging_config(
        {
            "logging_level": "warning",
            "console_logging_level": "error",
            "log_keep": 12,
            "log_max_bytes": 2 * 1024 * 1024,
            "log_backup_count": 6,
        }
    )
    assert updated == {
        "logging_level": "WARNING",
        "console_logging_level": "ERROR",
        "log_keep": 12,
        "log_max_bytes": 2 * 1024 * 1024,
        "log_backup_count": 6,
    }

    # Environment overrides take precedence over saved bootstrap JSON.
    monkeypatch.setenv("BSM_CONSOLE_LOG_LEVEL", "debug")
    monkeypatch.setenv("BSM_LOG_KEEP", "20")
    env_cfg = bcm_config.get_logging_config()
    assert env_cfg["console_logging_level"] == "DEBUG"
    assert env_cfg["log_keep"] == 20

    with pytest.raises(ConfigurationError):
        bcm_config.update_logging_config({"unsupported_key": 1})
