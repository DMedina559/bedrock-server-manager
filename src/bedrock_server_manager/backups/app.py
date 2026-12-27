"""Offline application-level backup and disaster recovery engine with full parity to server backups."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from securetar import SecureTarArchive, SecureTarHeader
from sqlalchemy.engine.url import make_url

from ..config.const import get_installed_version
from ..credentials import (
    BackupCredentials,
    atomic_bytes,
    atomic_json,
    copy_credentials_tree,
    fsync_directory,
    key_id,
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
    ARCHIVE_BUFFER_SIZE,
    COMPRESSION_LEVELS,
    MAX_BYTES,
    MAX_FILES,
    MAX_METADATA,
    BoundedTarInfo,
    _CancellableReader,
    add_json,
    digest,
    header,
    publish_archive,
    safe_name,
)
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
from .kernel.space import ensure_free_space

logger = logging.getLogger(__name__)

EXCLUDED_DIR_NAMES = frozenset(
    {
        "__pycache__",
        ".git",
        ".pytest_cache",
        ".mypy_cache",
        "runtime",
        "node_modules",
        "servers",
        "backups",
        "downloads",
        "content",
        "data",
        "logs",
    }
)
EXCLUDED_EXTENSIONS = frozenset({".pyc", ".pyo", ".pyd", ".tmp", ".log", ".lock"})


class ApplicationBackupError(BSMError):
    """Raised when an application backup or restore operation fails."""


class AppBackupCatalog:
    """Manages metadata, drill status, and index of application backup archives."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "catalog.json"

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"archives": {}}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            return (
                cast(dict[str, Any], loaded)
                if isinstance(loaded, dict)
                else {"archives": {}}
            )
        except Exception:
            return {"archives": {}}

    def save(self, data: dict[str, Any]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        atomic_json(self.path, data)

    def record_backup(self, summary: AppBackupSummary) -> None:
        data = self.load()
        archives = data.setdefault("archives", {})
        archives[summary.backup_id] = summary.model_dump(mode="json")
        self.save(data)

    def record_drill(
        self,
        backup_id: str,
        drill: AppDrillResult,
        *,
        filename: str | None = None,
    ) -> None:
        data = self.load()
        archives = data.setdefault("archives", {})
        target_key: str | None = backup_id if backup_id in archives else None
        if target_key is None and filename is not None:
            for key, entry in archives.items():
                if isinstance(entry, dict) and entry.get("filename") == filename:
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


def _compute_sha256(path: Path) -> str:
    return digest(path)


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


def _copy_tree_filtered(
    src: Path,
    dst: Path,
    excluded_dirs: frozenset[str] = EXCLUDED_DIR_NAMES,
) -> list[tuple[Path, str]]:
    """Copy directory recursively, excluding transient/runtime/server files and symlinks."""
    copied: list[tuple[Path, str]] = []
    if not src.exists() or not src.is_dir():
        return copied

    dst.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(src, followlinks=False):
        root_path = Path(root)
        dirs[:] = [
            d
            for d in dirs
            if d not in excluded_dirs
            and not d.startswith((".tmp", "tmp"))
            and not (root_path / d).is_symlink()
        ]

        rel_root = root_path.relative_to(src)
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
        target_dir.mkdir(parents=True, exist_ok=True)
        output_path = target_dir / f"bsm_app_backup_{timestamp_str}.bsmappbackup"
    else:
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
                excluded_from_cfg = EXCLUDED_DIR_NAMES | {
                    "credentials",
                    "plugins",
                    "db",
                }
                _copy_tree_filtered(
                    config_path, cfg_dst, excluded_dirs=excluded_from_cfg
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

        # Inventory and hash all files
        file_list: list[AppBackupFile] = []
        directories: list[str] = []
        for root, dirs, files in os.walk(content_dir):
            for d in dirs:
                rel_d = str((Path(root) / d).relative_to(content_dir)).replace(
                    "\\", "/"
                )
                directories.append(rel_d)
            for file in sorted(files):
                abs_path = Path(root) / file
                rel_path = str(abs_path.relative_to(content_dir)).replace("\\", "/")
                size = abs_path.stat().st_size
                sha256 = _compute_sha256(abs_path)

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

        # Package payload.tar.gz
        payload_tar = temp_dir / "payload.tar.gz"
        comp_level = COMPRESSION_LEVELS.get(compression, 6)
        with (
            payload_tar.open("wb") as payload_file,
            gzip.GzipFile(
                fileobj=payload_file, mode="wb", compresslevel=comp_level, mtime=0
            ) as gz,
            tarfile.open(fileobj=gz, mode="w|", bufsize=ARCHIVE_BUFFER_SIZE) as tar,
        ):
            add_json(tar, "manifest.json", manifest.model_dump(mode="json"))
            for d in manifest.directories:
                tar_info = tarfile.TarInfo(safe_name(d))
                tar_info.type = tarfile.DIRTYPE
                tar_info.mode = 0o700
                tar.addfile(tar_info)
            for entry in manifest.files:
                src_file = content_dir / safe_name(entry.path)
                t_info = tarfile.TarInfo(safe_name(entry.path))
                t_info.size = entry.size
                t_info.mode = 0o700 if entry.executable else 0o600
                with src_file.open("rb", buffering=0) as f_stream:
                    tar.addfile(t_info, f_stream)

        # Wrap in SecureTarArchive v3 with bsm.json container header
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_archive = output_path.parent / f".app-backup.{uuid4().hex}.tmp"
        try:
            with SecureTarArchive(
                temp_archive,
                "w",
                password=password,
                create_version=3,
                bufsize=ARCHIVE_BUFFER_SIZE,
            ) as archive:
                add_json(
                    archive.tar,
                    "bsm.json",
                    BackupHeader(
                        format="bsmbackup",
                        container_version=1,
                        encrypted=password is not None,
                        key_id=kid,
                    ).model_dump(),
                )
                info = tarfile.TarInfo("payload.tar.gz")
                info.size = payload_tar.stat().st_size
                info.mode = 0o600
                with payload_tar.open("rb", buffering=0) as source:
                    reader = _CancellableReader(source, buffer_size=ARCHIVE_BUFFER_SIZE)
                    if password is not None:
                        archive.import_tar(reader, info)
                    else:
                        archive.tar.addfile(info, reader)

            with temp_archive.open("r+b") as archive_fd:
                os.fsync(archive_fd.fileno())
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
        with SecureTarArchive(
            archive_path, "r", password=password if hdr.encrypted else None
        ) as archive:
            archive.tar.tarinfo = BoundedTarInfo
            members = []
            for _ in range(3):
                m = archive.tar.next()
                if m is None:
                    break
                members.append(m)

            if (
                len(members) != 2
                or members[1].name != "payload.tar.gz"
                or not members[1].isfile()
            ):
                raise ApplicationBackupError("Invalid outer container inventory.")

            if hdr.encrypted:
                encrypted_stream = archive.tar.extractfile(members[1])
                if encrypted_stream is None:
                    raise ApplicationBackupError("Missing encrypted payload stream.")
                with encrypted_stream:
                    encryption_header = SecureTarHeader.from_bytes(encrypted_stream)
                if encryption_header.version != 3:
                    raise ApplicationBackupError("Unsupported encryption format.")

            ensure_free_space(destination, members[1].size)

            source = (
                archive.extract_tar(members[1])
                if hdr.encrypted
                else archive.tar.extractfile(members[1])
            )
            if source is None:
                raise ApplicationBackupError("Missing payload stream in archive.")

            packed = destination / f".payload.{uuid4().hex}"
            dest_resolved = destination.resolve()
            try:
                copied_payload = 0
                with source as decrypted, open(packed, "wb") as output:
                    while chunk := decrypted.read(ARCHIVE_BUFFER_SIZE):
                        copied_payload += len(chunk)
                        if copied_payload > MAX_BYTES:
                            raise ApplicationBackupError(
                                "Application backup payload exceeds maximum allowed size."
                            )
                        output.write(chunk)

                with tarfile.open(
                    packed, mode="r:gz", tarinfo=BoundedTarInfo
                ) as payload_tar:
                    manifest_member = payload_tar.getmember("manifest.json")
                    if (
                        not manifest_member.isfile()
                        or manifest_member.size > MAX_METADATA
                    ):
                        raise ApplicationBackupError(
                            "Invalid or oversized manifest.json inside application backup."
                        )
                    f_stream = payload_tar.extractfile(manifest_member)
                    if f_stream is None:
                        raise ApplicationBackupError(
                            "Missing manifest.json inside application backup."
                        )
                    manifest = AppBackupManifest.model_validate_json(f_stream.read())

                    if materialize:
                        expected_files: dict[str, AppBackupFile] = {}
                        seen_manifest_folded: set[str] = set()
                        for entry in manifest.files:
                            clean_entry = safe_name(entry.path)
                            folded_entry = clean_entry.casefold()
                            if folded_entry in seen_manifest_folded:
                                raise ApplicationBackupError(
                                    f"Duplicate case-folded path in manifest: {entry.path!r}"
                                )
                            seen_manifest_folded.add(folded_entry)
                            expected_files[clean_entry] = entry

                        expected_dirs = {safe_name(d) for d in manifest.directories}
                        total_expected_bytes = sum(e.size for e in manifest.files)
                        if (
                            len(expected_files) > MAX_FILES
                            or total_expected_bytes > MAX_BYTES
                        ):
                            raise ApplicationBackupError(
                                "Application backup exceeds extraction limits."
                            )
                        ensure_free_space(destination, total_expected_bytes)

                        extracted_files = 0
                        extracted_bytes = 0
                        extracted_paths: set[str] = set()
                        extracted_folded: set[str] = set()
                        for member in payload_tar.getmembers():
                            if member.name == "manifest.json":
                                continue
                            clean_name = safe_name(member.name)
                            target_file = (dest_resolved / clean_name).resolve()
                            if not target_file.is_relative_to(dest_resolved):
                                raise ApplicationBackupError(
                                    f"Archive entry escapes destination: {member.name!r}"
                                )
                            if member.isdir():
                                if clean_name not in expected_dirs:
                                    raise ApplicationBackupError(
                                        f"Unexpected directory entry in archive: {clean_name!r}"
                                    )
                                target_file.mkdir(parents=True, exist_ok=True)
                                if os.name != "nt":
                                    target_file.chmod(0o700)
                            elif member.isreg():
                                expected_entry = expected_files.get(clean_name)
                                if expected_entry is None:
                                    raise ApplicationBackupError(
                                        f"Unexpected file entry in archive: {clean_name!r}"
                                    )
                                folded_name = clean_name.casefold()
                                if folded_name in extracted_folded:
                                    raise ApplicationBackupError(
                                        f"Duplicate case-folded file entry in archive: {clean_name!r}"
                                    )
                                extracted_folded.add(folded_name)
                                if member.size != expected_entry.size:
                                    raise ApplicationBackupError(
                                        f"File size mismatch for '{clean_name}': "
                                        f"expected {expected_entry.size}, got {member.size}."
                                    )
                                extracted_files += 1
                                if extracted_files > MAX_FILES:
                                    raise ApplicationBackupError(
                                        "Archive exceeds maximum file count."
                                    )
                                target_file.parent.mkdir(parents=True, exist_ok=True)
                                src = payload_tar.extractfile(member)
                                if src is None:
                                    raise ApplicationBackupError(
                                        f"Unable to extract '{clean_name}'."
                                    )
                                hasher = hashlib.sha256()
                                file_bytes = 0
                                with src, open(target_file, "wb") as dst:
                                    while chunk := src.read(ARCHIVE_BUFFER_SIZE):
                                        file_bytes += len(chunk)
                                        extracted_bytes += len(chunk)
                                        if extracted_bytes > MAX_BYTES:
                                            raise ApplicationBackupError(
                                                "Archive exceeds maximum uncompressed size."
                                            )
                                        hasher.update(chunk)
                                        dst.write(chunk)
                                if file_bytes != expected_entry.size:
                                    raise ApplicationBackupError(
                                        f"Extracted size mismatch for '{clean_name}'."
                                    )
                                if hasher.hexdigest() != expected_entry.sha256:
                                    raise ApplicationBackupError(
                                        f"Integrity check failed: checksum mismatch for '{clean_name}'."
                                    )
                                if os.name != "nt":
                                    target_file.chmod(
                                        0o700 if expected_entry.executable else 0o600
                                    )
                                extracted_paths.add(clean_name)
                            else:
                                raise ApplicationBackupError(
                                    f"Unsupported archive member type: {member.name!r}"
                                )

                        missing_files = set(expected_files) - extracted_paths
                        if missing_files:
                            raise ApplicationBackupError(
                                f"Archive is missing expected manifest files: {sorted(missing_files)[0]!r}"
                            )
                return manifest
            finally:
                if packed.is_file():
                    packed.unlink(missing_ok=True)
    except ApplicationBackupError:
        raise
    except Exception as error:
        raise ApplicationBackupError(
            f"Failed to unpack application backup: {error}"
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
                actual_hash = _compute_sha256(target)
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
            if _compute_sha256(target_file) != f_entry.sha256:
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

        if "config" in restore_components:
            src_cfg = temp_dir / APP_PREFIXES["config"]
            if src_cfg.is_dir():
                dst_cfg = Path(config_dir)
                for item in src_cfg.iterdir():
                    if item.name in excluded_from_cfg:
                        continue
                    _reject_symlinks(dst_cfg / item.name)

        if "credentials" in restore_components:
            src_creds = temp_dir / APP_PREFIXES["credentials"]
            if src_creds.is_dir():
                dst_creds = Path(config_dir) / "credentials"
                if dst_creds.is_symlink():
                    raise ApplicationBackupError(
                        f"Refusing to restore through symbolic link: {dst_creds}"
                    )
                for root, dirs, files in os.walk(src_creds, followlinks=False):
                    rel_root = Path(root).relative_to(src_creds)
                    target_dir = (
                        dst_creds if rel_root == Path(".") else dst_creds / rel_root
                    )
                    if target_dir.is_symlink():
                        raise ApplicationBackupError(
                            f"Refusing to restore through symbolic link: {target_dir}"
                        )
                    for name in dirs + files:
                        _reject_symlinks(target_dir / name)

        if "plugins" in restore_components:
            src_plugins = temp_dir / APP_PREFIXES["data"] / "plugins"
            if src_plugins.is_dir():
                dst_plugins = Path(data_dir) / "plugins"
                if dst_plugins.is_symlink():
                    raise ApplicationBackupError(
                        f"Refusing to restore through symbolic link: {dst_plugins}"
                    )
                for item in src_plugins.iterdir():
                    _reject_symlinks(dst_plugins / item.name)

        if "data" in restore_components:
            if (temp_dir / APP_PREFIXES["plugins"]).is_dir():
                _reject_symlinks(Path(config_dir) / "plugins")
            if (temp_dir / APP_PREFIXES["data"] / "themes").is_dir():
                _reject_symlinks(Path(data_dir) / "themes")

        target_db_path: Path | None = None
        database_instance: Database | None = None
        if "database" in restore_components:
            src_db_dir = temp_dir / APP_PREFIXES["database"]
            if src_db_dir.is_dir():
                database_instance = Database(db_url)
                sync_url = database_instance._get_sync_db_url()
                target_db_path = _sqlite_path_from_url(sync_url)
                if (
                    (src_db_dir / "database.sqlite3").is_file()
                    and target_db_path is not None
                    and (
                        target_db_path.is_symlink()
                        or target_db_path.parent.is_symlink()
                    )
                ):
                    raise ApplicationBackupError(
                        f"Refusing to restore database through symbolic link: {target_db_path}"
                    )

        # 1. Restore Config
        if "config" in restore_components:
            src_cfg = temp_dir / APP_PREFIXES["config"]
            if src_cfg.is_dir():
                dst_cfg = Path(config_dir)
                dst_cfg.mkdir(parents=True, exist_ok=True)
                for item in src_cfg.iterdir():
                    if item.name in excluded_from_cfg:
                        continue
                    dst_item = dst_cfg / item.name
                    if item.is_dir():
                        shutil.copytree(item, dst_item, dirs_exist_ok=True)
                    else:
                        shutil.copy2(item, dst_item)

        # 2. Restore Credentials
        if "credentials" in restore_components:
            src_creds = temp_dir / APP_PREFIXES["credentials"]
            if src_creds.is_dir():
                dst_creds = Path(config_dir) / "credentials"
                private_directory(dst_creds)
                for root, dirs, files in os.walk(src_creds, followlinks=False):
                    root_path = Path(root)
                    rel_root = root_path.relative_to(src_creds)
                    target_dir = (
                        dst_creds if rel_root == Path(".") else dst_creds / rel_root
                    )
                    private_directory(target_dir)
                    for dirname in dirs:
                        private_directory(target_dir / dirname)
                    for filename in files:
                        src_file = root_path / filename
                        if src_file.is_file():
                            atomic_bytes(target_dir / filename, src_file.read_bytes())

        # 3. Restore Plugins (user-installed plugin modules -> data_dir/plugins)
        if "plugins" in restore_components:
            src_plugins = temp_dir / APP_PREFIXES["data"] / "plugins"
            if src_plugins.is_dir():
                dst_plugins = Path(data_dir) / "plugins"
                dst_plugins.mkdir(parents=True, exist_ok=True)
                for item in src_plugins.iterdir():
                    dst_item = dst_plugins / item.name
                    if item.is_dir():
                        shutil.copytree(item, dst_item, dirs_exist_ok=True)
                    else:
                        shutil.copy2(item, dst_item)

        # 4. Restore Plugin Data & Themes (runtime plugin data -> config_dir/plugins, themes -> data_dir/themes)
        if "data" in restore_components:
            src_plugin_data = temp_dir / APP_PREFIXES["plugins"]
            if src_plugin_data.is_dir():
                dst_plugin_data = Path(config_dir) / "plugins"
                dst_plugin_data.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src_plugin_data, dst_plugin_data, dirs_exist_ok=True)

            src_themes = temp_dir / APP_PREFIXES["data"] / "themes"
            if src_themes.is_dir():
                dst_themes = Path(data_dir) / "themes"
                dst_themes.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src_themes, dst_themes, dirs_exist_ok=True)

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
                        / f".{target_db_path.name}.{uuid4().hex}.restore"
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
                        with staged_db.open("r+b") as staged_fd:
                            os.fsync(staged_fd.fileno())
                        for sidecar in ("-wal", "-shm", "-journal"):
                            sidecar_path = Path(f"{target_db_path}{sidecar}")
                            sidecar_path.unlink(missing_ok=True)
                        os.replace(staged_db, target_db_path)
                        fsync_directory(target_db_path.parent)
                    except Exception as replace_exc:
                        if rollback_db is not None and rollback_db.is_file():
                            rollback_stage = (
                                target_db_path.parent
                                / f".{target_db_path.name}.{uuid4().hex}.rollback"
                            )
                            try:
                                shutil.copy2(rollback_db, rollback_stage)
                                with rollback_stage.open("r+b") as rb_fd:
                                    os.fsync(rb_fd.fileno())
                                os.replace(rollback_stage, target_db_path)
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
        cat_data = catalog.load().get("archives", {})

        for candidate in sorted(s_dir.iterdir()):
            if not candidate.is_file():
                continue
            if not candidate.name.endswith(".bsmappbackup"):
                continue

            resolved = str(candidate.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)

            try:
                hdr = header(candidate)
                manifest: AppBackupManifest | None = None
                # Check catalog cache first
                for c_rec in cat_data.values():
                    if c_rec.get("filename") == candidate.name and c_rec.get(
                        "manifest"
                    ):
                        try:
                            manifest = AppBackupManifest.model_validate_json(
                                json.dumps(c_rec["manifest"])
                            )
                        except Exception:
                            manifest = None
                        break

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

    results.sort(
        key=lambda item: (
            item[2].created_at if item[2] else datetime.min.replace(tzinfo=timezone.utc)
        ),
        reverse=True,
    )
    return results
