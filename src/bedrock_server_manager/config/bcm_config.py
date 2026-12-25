# bedrock_server_manager/config/bcm_config.py
"""Resolve and persist bootstrap configuration in JSON."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from typing import Any, Dict

from platformdirs import user_config_dir
from pydantic import ValidationError

from ..error import ConfigurationError
from ..logging import log_operation_error
from .const import CONFIG_FILE_NAME, env_name, package_name
from .models import BootstrapConfig

logger = logging.getLogger(__name__)


_config_write_lock = threading.RLock()

_custom_config_dir: str | None = None
_custom_data_dir: str | None = None
_custom_log_level: str | None = None
_custom_console_log_level: str | None = None
_custom_db_url: str | None = None


def set_custom_config_dir(path: str | None) -> None:
    global _custom_config_dir
    _custom_config_dir = path


def set_custom_data_dir(path: str | None) -> None:
    global _custom_data_dir
    _custom_data_dir = path


def set_custom_db_url(url: str | None) -> None:
    global _custom_db_url
    _custom_db_url = url


def set_custom_log_level(level: str | int | None) -> None:
    global _custom_log_level
    if isinstance(level, int):
        level = logging.getLevelName(level)
    if level:
        _custom_log_level = level.upper()
    else:
        _custom_log_level = None


def set_custom_console_log_level(level: str | int | None) -> None:
    global _custom_console_log_level
    if isinstance(level, int):
        level = logging.getLevelName(level)
    if level:
        _custom_console_log_level = level.upper()
    else:
        _custom_console_log_level = None


def get_config_dir() -> str:
    """Return the cross-platform configuration directory path."""
    if _custom_config_dir:
        return _custom_config_dir
    env_config_dir = os.getenv(f"{env_name}_CONFIG_DIR")
    if env_config_dir:
        return env_config_dir
    return str(user_config_dir(package_name))


def get_config_path() -> str:
    """Return the full, platform-specific path to the configuration file."""
    from pathlib import Path

    with _config_write_lock:
        root = Path(get_config_dir())
        destination = root / "bootstrap" / CONFIG_FILE_NAME
        legacy_candidates = (
            root / CONFIG_FILE_NAME,
            root / "config" / CONFIG_FILE_NAME,
        )
        existing_legacies = [p for p in legacy_candidates if p.exists()]
        if existing_legacies:
            all_existing = existing_legacies + (
                [destination] if destination.exists() else []
            )
            first_bytes = all_existing[0].read_bytes()
            if any(p.read_bytes() != first_bytes for p in all_existing[1:]):
                raise ConfigurationError(
                    "Conflicting legacy and nested startup configuration files."
                )
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                os.replace(existing_legacies[0], destination)
                existing_legacies = existing_legacies[1:]
            for legacy in existing_legacies:
                legacy.unlink()
            try:
                (root / "config").rmdir()
            except OSError:
                pass
        return str(destination)


def _read_raw_config() -> Dict[str, Any]:
    """Reads the JSON configuration file without applying defaults or overrides."""
    from typing import cast

    config_path = get_config_path()
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if not isinstance(data, dict):
                    raise ConfigurationError(
                        "Startup configuration must be a JSON object."
                    )
                return cast(Dict[str, Any], data)
        except (json.JSONDecodeError, OSError) as e:
            log_operation_error(
                logger,
                "Failed to load configuration file at %s: %s",
                config_path,
                e,
                error=e,
            )
            raise ConfigurationError("Could not read startup configuration.") from e
    return {}


def _resolve_setting(
    name: str,
    cli_val: Any,
    env_var_name: str,
    config: Dict[str, Any],
    config_key: str,
    default_val: Any,
) -> Any:
    """Resolve a setting: CLI arg > env var > config file > default."""
    if cli_val is not None and cli_val != "":
        return cli_val

    env_val = os.getenv(env_var_name)
    if env_val is not None and env_val != "":
        return env_val

    if (
        config_key in config
        and config[config_key] is not None
        and config[config_key] != ""
    ):
        return config[config_key]

    return default_val


def _resolve_int_setting(
    env_var_name: str,
    config: Dict[str, Any],
    config_key: str,
    default_val: int,
) -> int:
    """Resolve an integer bootstrap setting: env var > config file > default."""
    env_val = os.getenv(env_var_name)
    if env_val is not None and env_val != "":
        try:
            return int(env_val)
        except ValueError as error:
            raise ConfigurationError(
                f"Invalid integer value for {env_var_name}."
            ) from error

    if config_key in config and config[config_key] is not None:
        val = config[config_key]
        if isinstance(val, bool) or not isinstance(val, int):
            raise ConfigurationError(f"Invalid integer value for '{config_key}'.")
        return val

    return default_val


def load_config() -> Dict[str, Any]:
    """Resolve bootstrap values from CLI, environment, file and defaults, in that order."""
    config = _read_raw_config()
    final_config = config.copy()

    config_dir = get_config_dir()
    os.makedirs(config_dir, exist_ok=True)

    final_config["data_dir"] = _resolve_setting(
        name="data_dir",
        cli_val=_custom_data_dir,
        env_var_name=f"{env_name}_DATA_DIR",
        config=config,
        config_key="data_dir",
        default_val=os.path.join(config_dir, "data"),
    )

    db_dir = os.path.join(config_dir, "db")
    os.makedirs(db_dir, exist_ok=True)
    default_db_path = os.path.join(db_dir, f"{package_name}.db")
    legacy_db_path = os.path.join(config_dir, f"{package_name}.db")
    # Resolve explicit selections before inspecting legacy defaults. Database files
    # may still be open in another process; moving a main file and its WAL here
    # cannot safely migrate a running SQLite database.
    selected_db_url = _resolve_setting(
        name="db_url",
        cli_val=_custom_db_url,
        env_var_name=f"{env_name}_DB_URL",
        config=config,
        config_key="db_url",
        default_val=None,
    )
    if selected_db_url is None:
        if os.path.exists(legacy_db_path):
            if os.path.exists(default_db_path):
                raise ConfigurationError(
                    "Both legacy and nested default SQLite databases exist. "
                    "Select the intended database with db_url or BSM_DB_URL; "
                    "neither file has been modified."
                )
            # Preserve upgrades in place, including WAL/SHM files and open handles.
            # New installations use the nested layout. Relocation is an explicit
            # administrative operation performed with BSM stopped.
            selected_db_url = f"sqlite:///{legacy_db_path}"
        else:
            selected_db_url = f"sqlite:///{default_db_path}"
    final_config["db_url"] = selected_db_url

    final_log_level = _resolve_setting(
        name="log_level",
        cli_val=_custom_log_level,
        env_var_name=f"{env_name}_LOG_LEVEL",
        config=config,
        config_key="logging_level",
        default_val="DEBUG",
    )
    if isinstance(final_log_level, str):
        final_log_level = final_log_level.upper()
    final_config["logging_level"] = final_log_level

    final_console_log_level = _resolve_setting(
        name="console_log_level",
        cli_val=_custom_console_log_level or _custom_log_level,
        env_var_name=f"{env_name}_CONSOLE_LOG_LEVEL",
        config=config,
        config_key="console_logging_level",
        default_val="INFO",
    )
    if isinstance(final_console_log_level, str):
        final_console_log_level = final_console_log_level.upper()
    final_config["console_logging_level"] = final_console_log_level

    final_config["log_keep"] = _resolve_int_setting(
        env_var_name=f"{env_name}_LOG_KEEP",
        config=config,
        config_key="log_keep",
        default_val=5,
    )
    final_config["log_max_bytes"] = _resolve_int_setting(
        env_var_name=f"{env_name}_LOG_MAX_BYTES",
        config=config,
        config_key="log_max_bytes",
        default_val=10 * 1024 * 1024,
    )
    final_config["log_backup_count"] = _resolve_int_setting(
        env_var_name=f"{env_name}_LOG_BACKUP_COUNT",
        config=config,
        config_key="log_backup_count",
        default_val=4,
    )

    try:
        return BootstrapConfig.model_validate(final_config).model_dump(mode="json")
    except ValidationError as error:
        raise ConfigurationError("Invalid startup configuration.") from error


def save_config(data: Dict[str, Any]):
    """Save the given data to the JSON configuration file.

    It ensures the configuration directory exists and writes the data with an indent
    for readability.

    :param data: The configuration data to save.
    """
    # Validate the raw file independently of CLI/environment overrides. Keep
    # absent fields absent so saving never freezes resolved default values.
    try:
        validated = BootstrapConfig.model_validate(
            {"data_dir": ".", "db_url": "sqlite://", **data}
        )
        raw = validated.model_dump(mode="json", include=set(data))
        encoded = json.dumps(raw, indent=4, allow_nan=False)
    except (ValidationError, ValueError, TypeError) as error:
        raise ConfigurationError("Invalid startup configuration.") from error
    temporary = None
    with _config_write_lock:
        try:
            os.makedirs(os.path.dirname(get_config_path()), exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=os.path.dirname(get_config_path()),
                prefix=".bsm-config-",
                delete=False,
            ) as file:
                temporary = file.name
                file.write(encoded)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, get_config_path())
        except OSError as error:
            log_operation_error(
                logger,
                "Failed to save configuration file at %s",
                get_config_path(),
                error=error,
            )
            raise ConfigurationError("Could not save startup configuration.") from error
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)


def get_config_value(key: str, default: Any = None) -> Any:
    """Read a dotted bootstrap key, returning the default when it is absent."""
    config = load_config()
    keys = key.split(".")
    value = config
    for k in keys:
        if isinstance(value, dict) and k in value:
            value = value[k]
        else:
            return default
    return value


def set_config_value(key: str, value: Any):
    """Persist one bootstrap key while preserving other explicit file values."""
    with _config_write_lock:
        config = _read_raw_config()
        parts = key.split(".")
        if not all(parts):
            raise ConfigurationError("Configuration key cannot be empty.")
        current = config
        for part in parts[:-1]:
            child = current.setdefault(part, {})
            if not isinstance(child, dict):
                raise ConfigurationError(
                    "Configuration path conflicts with an existing value."
                )
            current = child
        current[parts[-1]] = value
        save_config(config)


def get_explicit_logging_overrides() -> Dict[str, Any]:
    """Return logging settings explicitly configured via CLI, env vars, or JSON."""
    raw = _read_raw_config()
    overrides: Dict[str, Any] = {}
    if _custom_log_level:
        overrides["logging_level"] = _custom_log_level
    elif os.getenv(f"{env_name}_LOG_LEVEL"):
        overrides["logging_level"] = str(os.getenv(f"{env_name}_LOG_LEVEL")).upper()
    elif "logging_level" in raw and raw["logging_level"]:
        overrides["logging_level"] = str(raw["logging_level"]).upper()

    if _custom_console_log_level:
        overrides["console_logging_level"] = _custom_console_log_level
    elif _custom_log_level:
        overrides["console_logging_level"] = _custom_log_level
    elif os.getenv(f"{env_name}_CONSOLE_LOG_LEVEL"):
        overrides["console_logging_level"] = str(
            os.getenv(f"{env_name}_CONSOLE_LOG_LEVEL")
        ).upper()
    elif "console_logging_level" in raw and raw["console_logging_level"]:
        overrides["console_logging_level"] = str(raw["console_logging_level"]).upper()

    for key, env_key in (
        ("log_keep", f"{env_name}_LOG_KEEP"),
        ("log_max_bytes", f"{env_name}_LOG_MAX_BYTES"),
        ("log_backup_count", f"{env_name}_LOG_BACKUP_COUNT"),
    ):
        env_val = os.getenv(env_key)
        if env_val is not None and env_val != "":
            try:
                overrides[key] = int(env_val)
            except ValueError as error:
                raise ConfigurationError(
                    f"Invalid integer value for {env_key}."
                ) from error
        elif key in raw and raw[key] is not None:
            overrides[key] = raw[key]
    return overrides


def get_logging_config() -> Dict[str, Any]:
    """Return effective DB-free logging configuration from bootstrap config."""
    config = load_config()
    return {
        "logging_level": config["logging_level"],
        "console_logging_level": config["console_logging_level"],
        "log_keep": config["log_keep"],
        "log_max_bytes": config["log_max_bytes"],
        "log_backup_count": config["log_backup_count"],
    }


def update_logging_config(updates: Dict[str, Any]) -> Dict[str, Any]:
    """Persist logging settings to the DB-free bootstrap JSON and return effective values."""
    allowed = {
        "logging_level",
        "console_logging_level",
        "log_keep",
        "log_max_bytes",
        "log_backup_count",
    }
    unknown = set(updates) - allowed
    if unknown:
        raise ConfigurationError(
            f"Unsupported logging configuration keys: {', '.join(sorted(unknown))}"
        )
    with _config_write_lock:
        raw = _read_raw_config()
        for key, value in updates.items():
            if value is not None:
                raw[key] = value
        save_config(raw)
    return get_logging_config()
