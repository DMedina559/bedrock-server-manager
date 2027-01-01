"""Offline application-level backup and disaster recovery engine with full parity to server backups."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from sqlalchemy.engine.url import make_url

from ..config.const import get_installed_version
from ..credentials import (
    BackupCredentials,
    atomic_bytes,
    atomic_json,
    copy_credentials_tree,
    fsync_directory,
    key_id,
    locked_credential_file,
    private_directory,
    protect,
)
from ..db.backup import (
    backup_database,
    get_current_db_revision,
    restore_database,
)
from ..db.database import Database
from ..error import BSMError, ConfigurationError
from ..foundation.concurrency import run_async
from .kernel.archive import (
    COMPRESSION_LEVELS,
    digest,
    header,
    publish_archive,
    safe_name,
    write_archive,
)
from .kernel.archive import unpack as kernel_unpack
from .kernel.models import (
    APP_COMPONENTS,
    APP_PREFIXES,
    AppBackupFile,
    AppBackupManifest,
    AppBackupSummary,
    AppComponent,
    AppDrillResult,
    BackupHeader,
)
from .kernel.protocols import OfflineChecker, get_default_offline_checker

logger = logging.getLogger(__name__)

EXCLUDED_CACHE_DIR_NAMES = frozenset(
    {
        "__pycache__",
        ".git",
        ".pytest_cache",
        ".mypy_cache",
        "node_modules",
    }
)
EXCLUDED_ROOT_DIR_NAMES = frozenset(
    {
        "runtime",
        "servers",
        "backups",
        "downloads",
        "content",
        "data",
        "logs",
    }
)
EXCLUDED_DIR_NAMES = EXCLUDED_CACHE_DIR_NAMES | EXCLUDED_ROOT_DIR_NAMES
EXCLUDED_EXTENSIONS = frozenset({".pyc", ".pyo", ".pyd", ".tmp", ".log", ".lock"})


class ApplicationBackupError(BSMError):
    """Raised when an application backup or restore operation fails."""


_CATALOG_LOCK = threading.RLock()


class AppBackupCatalog:
    """Manages metadata, drill status, and index of application backup archives."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "catalog.json"
        self._lock_path = directory / ".catalog.lock"

    def _ensure_safe_catalog_paths(self) -> None:
        if self.directory.is_symlink():
            raise ApplicationBackupError(
                f"Application backup directory must not be a symbolic link: {self.directory}"
            )
        if self.path.is_symlink():
            raise ApplicationBackupError(
                f"Application backup catalog must not be a symbolic link: {self.path}"
            )
        if self._lock_path.is_symlink():
            raise ApplicationBackupError(
                f"Application backup catalog lock must not be a symbolic link: {self._lock_path}"
            )

    def _ensure_directory(self) -> None:
        self._ensure_safe_catalog_paths()
        if not self.directory.exists():
            private_directory(self.directory)

    def load(self) -> dict[str, Any]:
        self._ensure_safe_catalog_paths()
        if not self.path.exists() or not self.path.is_file():
            return {"archives": {}}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                logger.warning(
                    "Invalid application backup catalog '%s'; ignoring cached entries.",
                    self.path,
                )
                return {"archives": {}}
            archives = loaded.get("archives")
            if not isinstance(archives, dict):
                logger.warning(
                    "Malformed 'archives' mapping in catalog '%s'; ignoring cached entries.",
                    self.path,
                )
                return {"archives": {}}
            return cast(dict[str, Any], loaded)
        except Exception:
            logger.warning(
                "Could not parse application backup catalog '%s'; ignoring cached entries.",
                self.path,
            )
            return {"archives": {}}

    def save(self, data: dict[str, Any]) -> None:
        self._ensure_directory()
        atomic_json(self.path, data)

    def record_backup(self, summary: AppBackupSummary) -> None:
        with _CATALOG_LOCK:
            self._ensure_directory()
            with locked_credential_file(
                self._lock_path, busy_message="Application backup catalog is busy."
            ):
                data = self.load()
                archives = data.get("archives")
                if not isinstance(archives, dict):
                    archives = {}
                    data["archives"] = archives
                # Remove any stale catalog entry that previously pointed to the same filename.
                stale_keys = [
                    key
                    for key, rec in archives.items()
                    if key != summary.backup_id
                    and isinstance(rec, dict)
                    and rec.get("filename") == summary.filename
                ]
                for key in stale_keys:
                    archives.pop(key, None)
                archives[summary.backup_id] = summary.model_dump(mode="json")
                self.save(data)

    def record_drill(
        self,
        backup_id: str,
        drill: AppDrillResult,
        *,
        filename: str | None = None,
    ) -> None:
        with _CATALOG_LOCK:
            self._ensure_directory()
            with locked_credential_file(
                self._lock_path, busy_message="Application backup catalog is busy."
            ):
                data = self.load()
                archives = data.setdefault("archives", {})
                target_key: str | None = backup_id if backup_id in archives else None
                if target_key is None and filename is not None:
                    for key, entry in archives.items():
                        if (
                            isinstance(entry, dict)
                            and entry.get("filename") == filename
                        ):
                            target_key = key
                            break
                if target_key is not None:
                    archives[target_key]["drill"] = drill.model_dump(mode="json")
                self.save(data)


check_bsm_offline: OfflineChecker | None = None


def assert_bsm_offline(
    config_dir: str,
    data_dir: str,
    db_url: str,
    *,
    offline_checker: OfflineChecker | None = None,
) -> None:
    """Ensure BSM is offline; raise ApplicationBackupError if running."""
    checker = (
        offline_checker
        if offline_checker is not None
        else (
            check_bsm_offline
            if check_bsm_offline is not None
            else get_default_offline_checker()
        )
    )
    if checker is None:
        raise ApplicationBackupError(
            "Offline process verification is unavailable; pass an explicit "
            "offline_checker or register the host offline checker before running "
            "application backup or restore operations."
        )
    res = checker(config_dir, data_dir, db_url)
    if asyncio.iscoroutine(res):
        is_offline, pid = run_async(res)
    else:
        is_offline, pid = res
    if not is_offline:
        raise ApplicationBackupError(
            f"Bedrock Server Manager is currently running (PID {pid}). "
            "Application backup and restore operations require BSM to be stopped first.\n"
            "Please stop BSM using 'bsm web stop' (or stop the system service) and retry."
        )


def _sqlite_path_from_url(sync_url: str) -> Path | None:
    if not sync_url.startswith("sqlite:"):
        return None

    db_path = make_url(sync_url).database
    if not db_path or db_path == ":memory:":
        return None
    return Path(db_path)


def _backup_sqlite_file(src_path: Path, dst_path: Path) -> None:
    """Create a WAL-consistent SQLite backup copy using sqlite3.Connection.backup."""

    with (
        closing(sqlite3.connect(str(src_path))) as src_conn,
        closing(sqlite3.connect(str(dst_path))) as dst_conn,
    ):
        src_conn.backup(dst_conn)


def _raise_walk_error(error: OSError) -> None:
    raise ApplicationBackupError(
        f"Failed to scan directory during application backup/restore: {error}"
    ) from error


def _copy_tree_filtered(
    src: Path,
    dst: Path,
    excluded_dirs: frozenset[str] = EXCLUDED_CACHE_DIR_NAMES,
    *,
    root_excluded_dirs: frozenset[str] = frozenset(),
) -> list[tuple[Path, str]]:
    """Copy directory recursively, excluding transient/runtime/server files and symlinks."""
    copied: list[tuple[Path, str]] = []
    if not src.exists() or not src.is_dir():
        return copied

    dst.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(src, followlinks=False, onerror=_raise_walk_error):
        root_path = Path(root)
        rel_root = root_path.relative_to(src)
        is_root = rel_root == Path(".")
        dirs[:] = [
            d
            for d in dirs
            if d not in excluded_dirs
            and not (is_root and d in root_excluded_dirs)
            and not d.startswith(".tmp")
            and not (root_path / d).is_symlink()
        ]

        target_dir = dst / rel_root
        target_dir.mkdir(parents=True, exist_ok=True)

        for filename in files:
            if any(
                filename.endswith(ext) for ext in EXCLUDED_EXTENSIONS
            ) or filename.startswith(".tmp"):
                continue
            src_file = root_path / filename
            if src_file.is_symlink() or not src_file.is_file():
                continue
            dst_file = target_dir / filename
            shutil.copy2(src_file, dst_file)
            rel_file = str(rel_root / filename).replace("\\", "/")
            copied.append((dst_file, rel_file))

    return copied


def get_default_backups_dir(config_dir: str, data_dir: str) -> Path:
    """Resolve the default directory for application backup archives."""
    from ..config import bcm_config

    custom_backup = bcm_config.get_config_value("paths.backups")
    if custom_backup:
        return Path(custom_backup) / "application"
    return Path(data_dir) / "backups" / "application"


def resolve_backup_password(
    config_dir: str,
    hdr: BackupHeader,
    supplied_key: str | None = None,
) -> str | None:
    """Resolve encryption password from local keyring or supplied recovery key."""
    if not hdr.encrypted:
        return None
    if supplied_key:
        return supplied_key
    if not hdr.key_id:
        raise ApplicationBackupError("Encrypted backup has no key identifier.")

    credentials = BackupCredentials(config_dir)
    try:
        record = credentials.get(hdr.key_id)
        return record.secret.get_secret_value()
    except ConfigurationError as error:
        raise ApplicationBackupError(
            f"This backup is encrypted with key '{hdr.key_id}', which is not available in the local keyring.\n"
            "This backup requires a recovery key."
        ) from error


def create_app_backup(
    config_dir: str,
    data_dir: str,
    db_url: str,
    output_path: Path | None = None,
    components: set[AppComponent] | None = None,
    encrypt: bool = True,
    recovery_key: str | None = None,
    compression: str = "balanced",
    *,
    offline_checker: OfflineChecker | None = None,
) -> tuple[Path, AppBackupManifest]:
    """Create a complete, offline application backup archive with SecureTar encryption and component parity."""
    assert_bsm_offline(config_dir, data_dir, db_url, offline_checker=offline_checker)

    if compression not in COMPRESSION_LEVELS:
        raise ApplicationBackupError(
            f"Unsupported backup compression mode: {compression!r}."
        )

    if components is None:
        selected_components: set[AppComponent] = set(APP_COMPONENTS)
    else:
        if not components:
            raise ApplicationBackupError("At least one component must be selected.")
        invalid = sorted(set(components) - set(APP_COMPONENTS))
        if invalid:
            raise ApplicationBackupError(
                f"Unknown backup component(s): {', '.join(invalid)}."
            )
        selected_components = set(components)

    now = datetime.now(timezone.utc)
    capture_started = now
    timestamp_str = now.strftime("%Y%m%d_%H%M%S")

    if output_path is None:
        target_dir = get_default_backups_dir(config_dir, data_dir)
        if target_dir.is_symlink():
            raise ApplicationBackupError(
                f"Refusing to write backup through symbolic link: {target_dir}"
            )
        private_directory(target_dir)
        output_path = (
            target_dir
            / f"bsm_app_backup_{timestamp_str}_{uuid4().hex[:8]}.bsmappbackup"
        )
    else:
        if output_path.parent.is_symlink():
            raise ApplicationBackupError(
                f"Refusing to write backup through symbolic link: {output_path.parent}"
            )
        output_path.parent.mkdir(parents=True, exist_ok=True)

    # Resolve encryption credentials
    credentials = BackupCredentials(config_dir)
    password: str | None = None
    kid: str | None = None

    if recovery_key:
        password = recovery_key
        kid = key_id(recovery_key)
    elif encrypt:
        try:
            active_key = credentials.get()
            password = active_key.secret.get_secret_value()
            kid = active_key.key_id
        except ConfigurationError as exc:
            raise ApplicationBackupError(
                "Backup encryption is enabled, but no active backup key is available. "
                "Provide a recovery key or explicitly disable encryption."
            ) from exc

    alembic_rev: str | None = None

    with tempfile.TemporaryDirectory(prefix="bsm-app-backup-") as temp_dir_str:
        temp_dir = private_directory(Path(temp_dir_str))
        content_dir = temp_dir / "contents"
        content_dir.mkdir(parents=True, exist_ok=True)

        # 1. Database
        if "database" in selected_components:
            db_content_dir = content_dir / APP_PREFIXES["database"]
            db_content_dir.mkdir(parents=True, exist_ok=True)
            database_instance = Database(db_url)
            database_instance.initialize()
            try:
                alembic_rev = run_async(
                    get_current_db_revision(database_instance.engine)
                )

                json_dump_path = db_content_dir / "db_data.json"
                run_async(backup_database(database_instance, str(json_dump_path)))

                sync_url = database_instance._get_sync_db_url()
                raw_db_path = _sqlite_path_from_url(sync_url)
            finally:
                database_instance.close()
            if raw_db_path is not None and raw_db_path.is_file():
                _backup_sqlite_file(raw_db_path, db_content_dir / "database.sqlite3")

        # 2. Config directory
        if "config" in selected_components:
            config_path = Path(config_dir)
            if config_path.exists():
                cfg_dst = content_dir / APP_PREFIXES["config"]
                # Exclude directories managed by dedicated components (credentials, database, plugin data)
                excluded_from_cfg = EXCLUDED_ROOT_DIR_NAMES | {
                    "credentials",
                    "plugins",
                    "db",
                }
                _copy_tree_filtered(
                    config_path,
                    cfg_dst,
                    excluded_dirs=EXCLUDED_CACHE_DIR_NAMES,
                    root_excluded_dirs=excluded_from_cfg,
                )

        # 3. Credentials
        if "credentials" in selected_components:
            creds_path = Path(config_dir) / "credentials"
            if creds_path.is_dir():
                creds_dst = content_dir / APP_PREFIXES["credentials"]
                copy_credentials_tree(creds_path, creds_dst)

        # 4. Plugins (user-installed plugin modules in data_dir/plugins -> data/plugins in archive)
        data_plugins_dir = Path(data_dir) / "plugins"
        if "plugins" in selected_components:
            if data_plugins_dir.exists() and data_plugins_dir.is_dir():
                plugins_dst = content_dir / APP_PREFIXES["data"] / "plugins"
                _copy_tree_filtered(data_plugins_dir, plugins_dst)

        # 5. Plugin Data & Themes (runtime plugin data in config_dir/plugins -> plugins/ in archive, and themes in data_dir/themes -> data/themes in archive)
        if "data" in selected_components:
            cfg_plugins_dir = Path(config_dir) / "plugins"
            if (
                cfg_plugins_dir.exists()
                and cfg_plugins_dir.is_dir()
                and (
                    not data_plugins_dir.exists()
                    or cfg_plugins_dir.resolve() != data_plugins_dir.resolve()
                )
            ):
                data_plugins_dst = content_dir / APP_PREFIXES["plugins"]
                _copy_tree_filtered(cfg_plugins_dir, data_plugins_dst)

            themes_dir = Path(data_dir) / "themes"
            if themes_dir.exists() and themes_dir.is_dir():
                themes_dst = content_dir / APP_PREFIXES["data"] / "themes"
                _copy_tree_filtered(themes_dir, themes_dst)

            name_history_file = Path(data_dir) / "player_name_history.json"
            if name_history_file.is_file() and not name_history_file.is_symlink():
                dst_data_root = content_dir / APP_PREFIXES["data"]
                dst_data_root.mkdir(parents=True, exist_ok=True)
                shutil.copy2(
                    name_history_file, dst_data_root / "player_name_history.json"
                )

        # Inventory and hash all files
        file_list: list[AppBackupFile] = []
        directories: list[str] = []
        for root, dirs, files in os.walk(
            content_dir, followlinks=False, onerror=_raise_walk_error
        ):
            for d in dirs:
                rel_d = str((Path(root) / d).relative_to(content_dir)).replace(
                    "\\", "/"
                )
                directories.append(rel_d)
            for file in sorted(files):
                abs_path = Path(root) / file
                rel_path = str(abs_path.relative_to(content_dir)).replace("\\", "/")
                size = abs_path.stat().st_size
                sha256 = digest(abs_path)

                # Determine component association from path prefix
                comp: AppComponent = "config"
                if rel_path == "data/plugins" or rel_path.startswith("data/plugins/"):
                    comp = "plugins"
                elif rel_path == "plugins" or rel_path.startswith("plugins/"):
                    comp = "data"
                elif rel_path == "data" or rel_path.startswith("data/"):
                    comp = "data"
                elif rel_path == "credentials" or rel_path.startswith("credentials/"):
                    comp = "credentials"
                elif rel_path == "database" or rel_path.startswith("database/"):
                    comp = "database"
                elif rel_path == "config" or rel_path.startswith("config/"):
                    comp = "config"

                file_list.append(
                    AppBackupFile(
                        path=rel_path,
                        component=comp,
                        size=size,
                        executable=bool(abs_path.stat().st_mode & stat.S_IXUSR)
                        and abs_path.suffix != ".json",
                        sha256=sha256,
                    )
                )

        manifest_warnings: list[str] = []
        if password is None and any(
            entry.component == "credentials" for entry in file_list
        ):
            warning_msg = "Application backup is unencrypted and contains host or plugin credentials."
            manifest_warnings.append(warning_msg)
            logger.warning("%s Archive: %s", warning_msg, output_path)

        manifest = AppBackupManifest(
            backup_id=uuid4(),
            created_at=now,
            capture_started_at=capture_started,
            capture_finished_at=datetime.now(timezone.utc),
            bsm_version=get_installed_version() or "unknown",
            alembic_version=alembic_rev,
            database_type="sqlite" if db_url.startswith("sqlite") else "external",
            components={
                c: "included" if c in selected_components else "absent"
                for c in APP_COMPONENTS
            },
            files=file_list,
            directories=sorted(directories),
            warnings=manifest_warnings,
        )

        # Package and wrap via shared SecureTar v3 kernel
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.is_symlink():
            raise ApplicationBackupError(
                f"Refusing to write backup through symbolic link: {output_path}"
            )
        temp_archive = output_path.parent / f".app-backup.{uuid4().hex}.tmp"
        try:
            write_archive(
                content_dir,
                temp_archive,
                manifest,
                password,
                kid,
                compression=compression,
            )
            publish_archive(temp_archive, output_path)
        finally:
            temp_archive.unlink(missing_ok=True)

    # Record in catalog
    catalog = AppBackupCatalog(output_path.parent)
    catalog.record_backup(
        AppBackupSummary(
            backup_id=str(manifest.backup_id),
            filename=output_path.name,
            created_at=manifest.created_at.isoformat(),
            size=output_path.stat().st_size,
            encrypted=password is not None,
            key_id=kid,
            components=manifest.components,
            manifest=manifest,
        )
    )

    return output_path, manifest


def unpack_app_archive(
    archive_path: Path,
    destination: Path,
    password: str | None = None,
    materialize: bool = True,
) -> AppBackupManifest:
    """Authenticate and extract a SecureTar v3 application backup archive."""
    if not archive_path.is_file():
        raise ApplicationBackupError(f"Backup archive not found: {archive_path}")

    hdr = header(archive_path)
    if hdr.encrypted and not password:
        raise ApplicationBackupError(
            f"This backup is encrypted (key_id: {hdr.key_id or 'unknown'}) and requires a recovery key."
        )

    try:
        private_directory(destination)
        return kernel_unpack(
            archive_path,
            destination,
            password if hdr.encrypted else None,
            materialize=materialize,
            manifest_model=AppBackupManifest,
        )
    except ApplicationBackupError:
        raise
    except Exception as error:
        cause = error.__cause__
        detail = f"{error}: {str(cause).lower()}" if cause is not None else str(error)
        raise ApplicationBackupError(
            f"Failed to unpack application backup: {detail}"
        ) from error


def inspect_app_backup(
    archive_path: Path,
    config_dir: str | None = None,
    recovery_key: str | None = None,
) -> tuple[BackupHeader, AppBackupManifest]:
    """Inspect backup header and manifest without full extraction."""
    hdr = header(archive_path)
    password: str | None = None
    if hdr.encrypted:
        if recovery_key:
            password = recovery_key
        elif config_dir:
            password = resolve_backup_password(config_dir, hdr)

    with tempfile.TemporaryDirectory(prefix="bsm-app-inspect-") as temp_dir:
        manifest = unpack_app_archive(
            archive_path,
            Path(temp_dir),
            password=password,
            materialize=False,
        )
    return hdr, manifest


def drill_app_backup(
    archive_path: Path,
    config_dir: str,
    data_dir: str,
    db_url: str,
    recovery_key: str | None = None,
) -> AppDrillResult:
    """Execute an isolated recovery drill verifying archive integrity and component syntax."""
    started_perf = time.perf_counter()
    started_iso = datetime.now(timezone.utc).isoformat()
    hdr = header(archive_path)
    password = resolve_backup_password(config_dir, hdr, recovery_key)

    with tempfile.TemporaryDirectory(prefix="bsm-app-drill-") as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        try:
            manifest = unpack_app_archive(
                archive_path,
                temp_dir,
                password=password,
                materialize=True,
            )

            checked_files = 0
            # 1. Verify every file hash
            for f_entry in manifest.files:
                target = temp_dir / safe_name(f_entry.path)
                if not target.is_file():
                    raise ApplicationBackupError(
                        f"Drill failed: missing file '{f_entry.path}'"
                    )
                actual_hash = digest(target)
                if actual_hash != f_entry.sha256:
                    raise ApplicationBackupError(
                        f"Drill failed: hash mismatch on '{f_entry.path}'"
                    )
                checked_files += 1

            # 2. Verify database component syntax
            if manifest.components.get("database") == "included":
                json_db = temp_dir / APP_PREFIXES["database"] / "db_data.json"
                if json_db.is_file():
                    db_dict = json.loads(json_db.read_text(encoding="utf-8"))
                    if not isinstance(db_dict, dict):
                        raise ApplicationBackupError(
                            "Drill failed: db_data.json is not a valid JSON object."
                        )

            # 3. Verify config component syntax
            if manifest.components.get("config") == "included":
                cfg_dir = temp_dir / APP_PREFIXES["config"]
                if cfg_dir.is_dir():
                    for json_f in cfg_dir.glob("**/*.json"):
                        json.loads(json_f.read_text(encoding="utf-8"))

            duration_ms = (time.perf_counter() - started_perf) * 1000
            result = AppDrillResult(
                backup_id=str(manifest.backup_id),
                checked_at=started_iso,
                status="passed",
                checked_files=checked_files,
                checked_components=[
                    c for c, s in manifest.components.items() if s == "included"
                ],
                duration_ms=round(duration_ms, 2),
            )
        except Exception as e:
            duration_ms = (time.perf_counter() - started_perf) * 1000
            failed_id = (
                str(manifest.backup_id) if "manifest" in locals() else archive_path.stem
            )
            result = AppDrillResult(
                backup_id=failed_id,
                checked_at=started_iso,
                status="failed",
                checked_files=0,
                checked_components=[],
                duration_ms=round(duration_ms, 2),
                error=str(e),
            )

    # Save drill in catalog
    catalog = AppBackupCatalog(archive_path.parent)
    catalog.record_drill(result.backup_id, result, filename=archive_path.name)
    return result


def _reject_symlinks(path: Path) -> None:
    """Reject symbolic links in restore destinations before overwriting."""
    if path.is_symlink():
        raise ApplicationBackupError(
            f"Refusing to restore through symbolic link: {path}"
        )
    if path.is_dir():
        for root, dirs, files in os.walk(path, followlinks=False):
            root_path = Path(root)
            for name in dirs + files:
                candidate = root_path / name
                if candidate.is_symlink():
                    raise ApplicationBackupError(
                        f"Refusing to restore through symbolic link: {candidate}"
                    )


def restore_app_backup(
    archive_path: Path,
    config_dir: str,
    data_dir: str,
    db_url: str,
    components: set[AppComponent] | None = None,
    recovery_key: str | None = None,
    *,
    offline_checker: OfflineChecker | None = None,
) -> AppBackupManifest:
    """Selectively restore an application backup while BSM is offline."""
    assert_bsm_offline(config_dir, data_dir, db_url, offline_checker=offline_checker)

    hdr = header(archive_path)
    password = resolve_backup_password(config_dir, hdr, recovery_key)

    with tempfile.TemporaryDirectory(prefix="bsm-app-restore-") as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        manifest = unpack_app_archive(
            archive_path,
            temp_dir,
            password=password,
            materialize=True,
        )

        # Determine target components to restore
        if components is None:
            restore_components: set[AppComponent] = {
                c for c, s in manifest.components.items() if s == "included"
            }
        else:
            if not components:
                raise ApplicationBackupError("At least one component must be selected.")
            invalid = sorted(set(components) - set(APP_COMPONENTS))
            if invalid:
                raise ApplicationBackupError(
                    f"Unknown restore component(s): {', '.join(invalid)}."
                )
            missing = sorted(
                c for c in components if manifest.components.get(c) != "included"
            )
            if missing:
                raise ApplicationBackupError(
                    f"Requested component(s) not present in backup archive: {', '.join(missing)}."
                )
            restore_components = set(components)

        # Check integrity of target files (deliberate staged-file readback verification)
        for f_entry in manifest.files:
            if f_entry.component not in restore_components:
                continue
            target_file = temp_dir / safe_name(f_entry.path)
            if not target_file.is_file():
                raise ApplicationBackupError(
                    f"Integrity check failed: missing file '{f_entry.path}'."
                )
            if digest(target_file) != f_entry.sha256:
                raise ApplicationBackupError(
                    f"Integrity check failed: checksum mismatch for '{f_entry.path}'."
                )

        # Preflight all selected destinations (including configured roots) for symlinks before writing any files
        excluded_from_cfg = EXCLUDED_DIR_NAMES | {
            "credentials",
            "plugins",
            "db",
        }
        if restore_components & {"config", "credentials", "data"}:
            dst_cfg_root = Path(config_dir)
            if dst_cfg_root.is_symlink():
                raise ApplicationBackupError(
                    f"Refusing to restore through symbolic link: {dst_cfg_root}"
                )
        if restore_components & {"plugins", "data"}:
            dst_data_root = Path(data_dir)
            if dst_data_root.is_symlink():
                raise ApplicationBackupError(
                    f"Refusing to restore through symbolic link: {dst_data_root}"
                )

        same_cfg_and_data_root = Path(config_dir).resolve() == Path(data_dir).resolve()
        if same_cfg_and_data_root:
            archive_has_plugin_code = (
                temp_dir / APP_PREFIXES["data"] / "plugins"
            ).is_dir()
            archive_has_plugin_data = (temp_dir / APP_PREFIXES["plugins"]).is_dir()
            if (
                "plugins" in restore_components
                and "data" in restore_components
                and archive_has_plugin_code
                and archive_has_plugin_data
            ):
                raise ApplicationBackupError(
                    "Cannot restore separate plugin code and plugin data trees into a single "
                    "shared config/data directory. Specify separate config_dir and data_dir paths."
                )
            shared_plugins_dir = Path(config_dir) / "plugins"
            if shared_plugins_dir.is_dir() and any(shared_plugins_dir.iterdir()):
                if (
                    "data" in restore_components
                    and "plugins" not in restore_components
                    and archive_has_plugin_data
                ):
                    raise ApplicationBackupError(
                        "Cannot restore plugin data into a shared config/data directory that "
                        "already contains entries under 'plugins/'. Specify separate config_dir "
                        "and data_dir paths to avoid overwriting installed plugins."
                    )
                if (
                    "plugins" in restore_components
                    and "data" not in restore_components
                    and archive_has_plugin_code
                ):
                    raise ApplicationBackupError(
                        "Cannot restore plugin code into a shared config/data directory that "
                        "already contains entries under 'plugins/'. Specify separate config_dir "
                        "and data_dir paths to avoid overwriting plugin data."
                    )

        if "config" in restore_components:
            dst_cfg = Path(config_dir)
            src_cfg = temp_dir / APP_PREFIXES["config"]
            checked_cfg_names: set[str] = set()
            if src_cfg.is_dir():
                for item in src_cfg.iterdir():
                    if item.name in excluded_from_cfg:
                        continue
                    checked_cfg_names.add(item.name)
                    _reject_symlinks(dst_cfg / item.name)
            if dst_cfg.is_dir():
                for existing in dst_cfg.iterdir():
                    if (
                        existing.name in excluded_from_cfg
                        or existing.name in checked_cfg_names
                    ):
                        continue
                    _reject_symlinks(existing)

        if "credentials" in restore_components:
            _reject_symlinks(Path(config_dir) / "credentials")

        if "plugins" in restore_components:
            _reject_symlinks(Path(data_dir) / "plugins")

        if "data" in restore_components:
            if (
                not same_cfg_and_data_root
                or (temp_dir / APP_PREFIXES["plugins"]).is_dir()
            ):
                _reject_symlinks(Path(config_dir) / "plugins")
            _reject_symlinks(Path(data_dir) / "themes")

        target_db_path: Path | None = None
        database_instance: Database | None = None
        if "database" in restore_components:
            src_db_dir = temp_dir / APP_PREFIXES["database"]
            if src_db_dir.is_dir():
                database_instance = Database(db_url)
                sync_url = database_instance._get_sync_db_url()
                target_db_path = _sqlite_path_from_url(sync_url)
                if target_db_path is not None and (
                    (src_db_dir / "database.sqlite3").is_file()
                    or (src_db_dir / "db_data.json").is_file()
                ):
                    for candidate in (
                        target_db_path,
                        Path(f"{target_db_path}-wal"),
                        Path(f"{target_db_path}-shm"),
                        Path(f"{target_db_path}-journal"),
                        *target_db_path.parents,
                    ):
                        if candidate.is_symlink():
                            raise ApplicationBackupError(
                                f"Refusing to restore database through symbolic link: {candidate}"
                            )

        token = uuid4().hex
        swaps: list[tuple[Path, Path | None]] = []

        def _remove_path(path: Path) -> None:
            if path.is_symlink() or path.is_file():
                path.unlink(missing_ok=True)
            elif path.is_dir():
                shutil.rmtree(path)

        def _swap_in(staged: Path, target: Path) -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            backup: Path | None = None
            if target.exists() or target.is_symlink():
                backup = target.parent / f".{target.name}.{token}.bak"
                os.replace(target, backup)
            try:
                os.replace(staged, target)
            except BaseException:
                if backup is not None and (backup.exists() or backup.is_symlink()):
                    os.replace(backup, target)
                raise
            # Record swap immediately so rollback still reverts target if fsync fails.
            swaps.append((target, backup))
            fsync_directory(target.parent)

        def _retire_stale(target: Path) -> None:
            if not (target.exists() or target.is_symlink()):
                return
            backup = target.parent / f".{target.name}.{token}.bak"
            os.replace(target, backup)
            swaps.append((target, backup))
            fsync_directory(target.parent)

        def _stage_tree_copy(
            src: Path, dst_parent: Path, name: str, *, private: bool = False
        ) -> Path:
            dst_parent.mkdir(parents=True, exist_ok=True)
            staged = dst_parent / f".{name}.{token}.new"
            if private:
                private_directory(staged)
                for root, dirs, files in os.walk(
                    src, followlinks=False, onerror=_raise_walk_error
                ):
                    root_path = Path(root)
                    rel_root = root_path.relative_to(src)
                    target_dir = staged if rel_root == Path(".") else staged / rel_root
                    private_directory(target_dir)
                    for dirname in dirs:
                        private_directory(target_dir / dirname)
                    for filename in files:
                        src_file = root_path / filename
                        if src_file.is_file():
                            atomic_bytes(target_dir / filename, src_file.read_bytes())
            else:
                shutil.copytree(src, staged)
            return staged

        def _rollback_swaps() -> None:
            for target, backup in reversed(swaps):
                try:
                    _remove_path(target)
                    if backup is not None and (backup.exists() or backup.is_symlink()):
                        os.replace(backup, target)
                        fsync_directory(target.parent)
                except Exception:
                    logger.error(
                        "Failed to roll back restored target %s (backup: %s)",
                        target,
                        backup,
                        exc_info=True,
                    )

        try:
            # 1. Restore Config (clean replacement for non-excluded entries)
            if "config" in restore_components:
                src_cfg = temp_dir / APP_PREFIXES["config"]
                dst_cfg = Path(config_dir)
                if src_cfg.is_dir():
                    dst_cfg.mkdir(parents=True, exist_ok=True)
                    src_names = {
                        item.name
                        for item in src_cfg.iterdir()
                        if item.name not in excluded_from_cfg
                    }
                    for existing in list(dst_cfg.iterdir()):
                        if (
                            existing.name in excluded_from_cfg
                            or existing.name in src_names
                            or existing.name.endswith(f".{token}.bak")
                            or existing.name.endswith(f".{token}.new")
                        ):
                            continue
                        _retire_stale(existing)
                    for item in src_cfg.iterdir():
                        if item.name in excluded_from_cfg:
                            continue
                        dst_item = dst_cfg / item.name
                        if item.is_dir():
                            staged = _stage_tree_copy(item, dst_cfg, item.name)
                        else:
                            staged = dst_cfg / f".{item.name}.{token}.new"
                            shutil.copy2(item, staged)
                        try:
                            _swap_in(staged, dst_item)
                        except BaseException:
                            _remove_path(staged)
                            raise
                elif dst_cfg.is_dir():
                    for existing in list(dst_cfg.iterdir()):
                        if (
                            existing.name in excluded_from_cfg
                            or existing.name.endswith(f".{token}.bak")
                            or existing.name.endswith(f".{token}.new")
                        ):
                            continue
                        _retire_stale(existing)

            # 2. Restore Credentials (clean replacement)
            if "credentials" in restore_components:
                src_creds = temp_dir / APP_PREFIXES["credentials"]
                dst_creds = Path(config_dir) / "credentials"
                if src_creds.is_dir():
                    staged_creds = _stage_tree_copy(
                        src_creds, Path(config_dir), "credentials", private=True
                    )
                    try:
                        _swap_in(staged_creds, dst_creds)
                    except BaseException:
                        _remove_path(staged_creds)
                        raise
                else:
                    _retire_stale(dst_creds)

            # 3. Restore Plugins (user-installed plugin modules -> data_dir/plugins)
            if "plugins" in restore_components:
                src_plugins = temp_dir / APP_PREFIXES["data"] / "plugins"
                dst_plugins = Path(data_dir) / "plugins"
                if src_plugins.is_dir():
                    staged_plugins = _stage_tree_copy(
                        src_plugins, Path(data_dir), "plugins"
                    )
                    try:
                        _swap_in(staged_plugins, dst_plugins)
                    except BaseException:
                        _remove_path(staged_plugins)
                        raise
                else:
                    _retire_stale(dst_plugins)

            # 4. Restore Plugin Data & Themes (clean replacement)
            if "data" in restore_components:
                src_plugin_data = temp_dir / APP_PREFIXES["plugins"]
                dst_plugin_data = Path(config_dir) / "plugins"
                if src_plugin_data.is_dir():
                    staged_plugin_data = _stage_tree_copy(
                        src_plugin_data, Path(config_dir), "plugins"
                    )
                    try:
                        _swap_in(staged_plugin_data, dst_plugin_data)
                    except BaseException:
                        _remove_path(staged_plugin_data)
                        raise
                elif not same_cfg_and_data_root:
                    _retire_stale(dst_plugin_data)

                src_themes = temp_dir / APP_PREFIXES["data"] / "themes"
                dst_themes = Path(data_dir) / "themes"
                if src_themes.is_dir():
                    staged_themes = _stage_tree_copy(
                        src_themes, Path(data_dir), "themes"
                    )
                    try:
                        _swap_in(staged_themes, dst_themes)
                    except BaseException:
                        _remove_path(staged_themes)
                        raise
                else:
                    _retire_stale(dst_themes)

                src_name_history = (
                    temp_dir / APP_PREFIXES["data"] / "player_name_history.json"
                )
                dst_name_history = Path(data_dir) / "player_name_history.json"
                if src_name_history.is_file():
                    Path(data_dir).mkdir(parents=True, exist_ok=True)
                    staged_history = (
                        Path(data_dir) / f".player_name_history.json.{token}.new"
                    )
                    shutil.copy2(src_name_history, staged_history)
                    try:
                        _swap_in(staged_history, dst_name_history)
                    except BaseException:
                        _remove_path(staged_history)
                        raise
                else:
                    _retire_stale(dst_name_history)

            # 5. Restore Database
            if "database" in restore_components and database_instance is not None:
                src_db_dir = temp_dir / APP_PREFIXES["database"]
                if src_db_dir.is_dir():
                    raw_sqlite = src_db_dir / "database.sqlite3"
                    json_dump = src_db_dir / "db_data.json"

                    if raw_sqlite.is_file() and target_db_path is not None:
                        target_db_path.parent.mkdir(parents=True, exist_ok=True)
                        staged_db = (
                            target_db_path.parent
                            / f".{target_db_path.name}.{token}.restore"
                        )
                        rollback_db: Path | None = None
                        if target_db_path.is_file():
                            rb_fd_num, rb_path_str = tempfile.mkstemp(
                                prefix=f".{target_db_path.name}.",
                                suffix=".pre-restore.sqlite3",
                                dir=target_db_path.parent,
                            )
                            os.close(rb_fd_num)
                            rollback_db = Path(rb_path_str)
                            protect(rollback_db)
                            _backup_sqlite_file(target_db_path, rollback_db)
                            with rollback_db.open("r+b") as rb_init_fd:
                                os.fsync(rb_init_fd.fileno())
                            fsync_directory(target_db_path.parent)
                        preserve_rollback = False
                        try:
                            shutil.copy2(raw_sqlite, staged_db)
                            protect(staged_db)
                            with staged_db.open("r+b") as staged_fd:
                                os.fsync(staged_fd.fileno())
                            os.replace(staged_db, target_db_path)
                            for sidecar in ("-wal", "-shm", "-journal"):
                                sidecar_path = Path(f"{target_db_path}{sidecar}")
                                sidecar_path.unlink(missing_ok=True)
                            fsync_directory(target_db_path.parent)
                        except Exception as replace_exc:
                            if rollback_db is not None and rollback_db.is_file():
                                rollback_stage = (
                                    target_db_path.parent
                                    / f".{target_db_path.name}.{token}.rollback"
                                )
                                try:
                                    shutil.copy2(rollback_db, rollback_stage)
                                    protect(rollback_stage)
                                    with rollback_stage.open("r+b") as rb_fd:
                                        os.fsync(rb_fd.fileno())
                                    os.replace(rollback_stage, target_db_path)
                                    for sidecar in ("-wal", "-shm", "-journal"):
                                        Path(f"{target_db_path}{sidecar}").unlink(
                                            missing_ok=True
                                        )
                                    fsync_directory(target_db_path.parent)
                                except Exception as rollback_exc:
                                    preserve_rollback = True
                                    logger.error(
                                        "Failed to restore pre-restore SQLite snapshot for %s; "
                                        "recoverable pre-restore snapshot preserved at %s",
                                        target_db_path,
                                        rollback_db,
                                        exc_info=rollback_exc,
                                    )
                                    raise ApplicationBackupError(
                                        f"Database restore failed ({replace_exc}) and automatic rollback also failed ({rollback_exc}). "
                                        f"Pre-restore SQLite snapshot preserved at: {rollback_db}"
                                    ) from replace_exc
                                finally:
                                    rollback_stage.unlink(missing_ok=True)
                            raise
                        finally:
                            staged_db.unlink(missing_ok=True)
                            if rollback_db is not None and not preserve_rollback:
                                rollback_db.unlink(missing_ok=True)
                    elif json_dump.is_file():
                        database_instance.initialize()
                        try:
                            content = json_dump.read_text(encoding="utf-8")
                            backup_data = json.loads(content)
                            run_async(restore_database(database_instance, backup_data))
                        finally:
                            database_instance.close()
        except BaseException:
            _rollback_swaps()
            raise
        else:
            for _, backup in swaps:
                if backup is not None:
                    _remove_path(backup)

    return manifest


def list_app_backups(
    search_dirs: list[Path],
    config_dir: str | None = None,
) -> list[tuple[Path, BackupHeader, AppBackupManifest | None]]:
    """Scan directories for application backups, reading headers and catalog metadata."""
    results: list[tuple[Path, BackupHeader, AppBackupManifest | None]] = []
    seen: set[str] = set()

    for s_dir in search_dirs:
        if not s_dir.exists() or not s_dir.is_dir():
            continue

        catalog = AppBackupCatalog(s_dir)
        raw_archives = catalog.load().get("archives")
        cat_by_filename: dict[str, dict[str, Any]] = {}
        if isinstance(raw_archives, dict):
            for c_rec in raw_archives.values():
                if not isinstance(c_rec, dict):
                    continue
                fname = c_rec.get("filename")
                if isinstance(fname, str) and fname:
                    cat_by_filename[fname] = c_rec

        for candidate in sorted(s_dir.iterdir()):
            if candidate.is_symlink() or not candidate.is_file():
                continue
            if not candidate.name.endswith(".bsmappbackup"):
                continue

            resolved = str(candidate.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)

            try:
                hdr = header(candidate)
                file_size = candidate.stat().st_size
                manifest: AppBackupManifest | None = None
                c_rec = cat_by_filename.get(candidate.name)
                if (
                    isinstance(c_rec, dict)
                    and c_rec.get("manifest") is not None
                    and c_rec.get("size") == file_size
                ):
                    try:
                        manifest = AppBackupManifest.model_validate_json(
                            json.dumps(c_rec["manifest"])
                        )
                    except Exception:
                        manifest = None

                if manifest is None and (not hdr.encrypted or config_dir):
                    try:
                        _, manifest = inspect_app_backup(
                            candidate, config_dir=config_dir
                        )
                    except Exception:
                        manifest = None

                results.append((candidate, hdr, manifest))
            except Exception:
                continue

    def _sort_created_at(
        item: tuple[Path, BackupHeader, AppBackupManifest | None],
    ) -> datetime:
        manifest_obj = item[2]
        if manifest_obj is None:
            return datetime.min.replace(tzinfo=timezone.utc)
        dt = manifest_obj.created_at
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    results.sort(
        key=_sort_created_at,
        reverse=True,
    )
    return results
