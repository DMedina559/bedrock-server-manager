"""Private recovery metadata, verified retention, and mounted storage destinations."""

import hashlib
import json
import os
import tarfile
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from ...failures import classify_failure
from ...foundation.io import get_io_workers, resolve_io_workers, run_concurrent_tasks
from ..kernel.models import PREFIXES, ServerSettingsExport
from ..kernel.protocols import get_default_schedule_status_provider
from ..kernel.selection import server_entries
from .assurance import (
    copy_current,
    is_protected_until,
    maintain_assurance,
    parsed_time,
    readiness,
    remember_copy,
    timestamp_sort_key,
)

if TYPE_CHECKING:
    from ...credentials import BackupCredentials
    from ..kernel.spool import CaptureSpool

from ...credentials import atomic_json, private_directory
from ...error import BackupRestoreError
from ...events.builtin.backup import BackupActivity
from ...foundation.concurrency import check_cancellation, run_in_thread
from ...foundation.io import temporary_directory
from ...foundation.progress import report_stage
from ...models.common import CleanupResult
from ..kernel.archive import digest, safe_name
from ..kernel.models import (
    BackupHealth,
    BackupSummary,
    BackupVerification,
    RestoreFileChange,
    RestoreValueChange,
)
from ..kernel.work import tree_paths


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DirectoryDestination:
    """Copy unchanged archives to an administrator-configured mounted directory."""

    def __init__(self, directory: str):
        self.directory = Path(directory)

    def publish(
        self,
        source: Path,
        server_name: str,
        cancellation_event: threading.Event | None = None,
    ) -> None:
        safe_name(server_name)
        if Path(server_name).name != server_name or not self.directory.is_absolute():
            raise BackupRestoreError("Destination requires an absolute directory.")
        # The mount must already exist; never silently create a missing mount point.
        if not self.directory.is_dir():
            raise BackupRestoreError("Destination is unavailable.")
        root = private_directory(self.directory / server_name)
        if root.resolve() == source.parent.resolve():
            raise BackupRestoreError("Destination must differ from local storage.")
        target = root / source.name
        if target.exists():
            if target.is_symlink() or digest(target, cancellation_event) != digest(
                source, cancellation_event
            ):
                raise BackupRestoreError("Destination already has different content.")
            return
        descriptor, temporary = tempfile.mkstemp(prefix=".bsm-copy-", dir=root)
        try:

            source_hash = hashlib.sha256()
            with os.fdopen(descriptor, "wb") as output, source.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    check_cancellation(cancellation_event)
                    source_hash.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if digest(Path(temporary), cancellation_event) != source_hash.hexdigest():
                raise BackupRestoreError("Destination copy verification failed.")
            check_cancellation(cancellation_event)
            os.replace(temporary, target)
            from ...credentials import fsync_directory

            fsync_directory(root)
        finally:
            Path(temporary).unlink(missing_ok=True)


def _clean_metadata(identifier, metadata):
    """Validate allowlisted UI fields without trusting catalog integrity evidence."""
    if not isinstance(metadata, dict):
        raise ValueError("Invalid archive metadata")
    fields = {
        name: value
        for name, value in metadata.items()
        if name in BackupSummary.model_fields
        and name not in {"backup_id", "filename", "size", "encrypted", "manifest"}
    }
    BackupSummary(
        backup_id=identifier, filename=identifier, size=0, encrypted=False, **fields
    )
    for name in ("created_at", "protected_until"):
        value = metadata.get(name)
        if value is not None:
            datetime.fromisoformat(value)
    verification = metadata.get("verification", {})
    if verification.get("verified_at"):
        stamp = datetime.fromisoformat(verification["verified_at"])
        if stamp.tzinfo is None:
            raise ValueError("Verification timestamp needs a timezone")
    for copy in metadata.get("copies", {}).values():
        for name in ("completed_at", "next_retry_at"):
            if copy.get(name):
                stamp = datetime.fromisoformat(copy[name])
                if stamp.tzinfo is None:
                    raise ValueError("Copy timestamp needs a timezone")
    requirements = metadata.get("read_requirements")
    if requirements is not None and (
        not isinstance(requirements, dict)
        or any(
            type(requirements.get(name)) is not int or requirements[name] < 0
            for name in ("entries", "expanded_bytes", "metadata_bytes", "payload_bytes")
        )
    ):
        raise ValueError("Invalid reader requirements")
    result = dict(metadata)
    if result.get("created_at") is None:
        result.pop("created_at", None)
    return result


class BackupCatalog:
    """Store metadata separately from portable archives; never store file values or keys."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / ".catalog.json"

    def load(self) -> dict:
        if not self.path.exists():
            return {"version": 1, "archives": {}}
        if self.path.is_symlink():
            raise BackupRestoreError("Backup catalog must not be a symbolic link.")
        try:
            value = json.loads(self.path.read_bytes())
            if value.get("version") != 1 or not isinstance(value.get("archives"), dict):
                raise ValueError
            rejected = value.setdefault("invalid_archives", {})
            if not isinstance(rejected, dict):
                raise ValueError
            for identifier, metadata in list(value["archives"].items()):
                try:
                    value["archives"][identifier] = _clean_metadata(
                        identifier, metadata
                    )
                except (ValueError, TypeError, AttributeError):
                    rejected[identifier] = metadata
                    value["archives"][identifier] = {
                        "pinned": True,
                        "metadata_error": "Backup metadata requires attention; original metadata is preserved.",
                    }
            for name in ("drill", "schedule", "destinations"):
                if name in value and not isinstance(value[name], dict):
                    value.setdefault("invalid_metadata", {})[name] = value.pop(name)
            return cast(dict, value)
        except (ValueError, AttributeError):
            raise BackupRestoreError(
                "Backup catalog is unreadable; preserve it for recovery."
            ) from None

    def save(self, value: dict) -> None:
        private_directory(self.directory)
        atomic_json(self.path, value)

    def update(self, identifier: str, **metadata) -> None:
        value = self.load()
        value["archives"].setdefault(identifier, {}).update(metadata)
        self.save(value)


class ManagedBackups:
    """Additional workflows mixed into the server's unified backup service."""

    # Concrete implementation supplies these capabilities through UnifiedServerBackups.
    server: Any
    logger: Any
    if TYPE_CHECKING:

        def _directory(self) -> str:
            raise NotImplementedError

        def resolve_backup(self, identifier: str) -> Path:
            raise NotImplementedError

        def _password(self, path: Path, supplied: str | None) -> str | None:
            raise NotImplementedError

        def unpack_snapshot(
            self, path: Path, destination: Path, password: str | None = None
        ):
            raise NotImplementedError

        @property
        def credentials(self) -> BackupCredentials:
            raise NotImplementedError

        async def list_snapshots(self) -> list[BackupSummary]:
            raise NotImplementedError

        def _component_target(self, component, name: str) -> Path: ...

        def _safe_target(self, name: str) -> Path:
            raise NotImplementedError

        @staticmethod
        def _check_tree(
            source: Path, cancellation_event: threading.Event | None = None
        ) -> None:
            raise NotImplementedError

    async def _notify_backup(self, identifier, action, status, destination=None):
        if self.server.events is not None:
            try:
                await self.server.events.emit(
                    "backup_activity",
                    BackupActivity(
                        server_name=self.server.server_name,
                        backup_id=identifier,
                        action=action,
                        status=status,
                        destination=destination,
                    ).model_dump(),
                )
            except Exception:
                self.logger.warning(
                    "Backup observation could not be delivered.", exc_info=True
                )

    @property
    def catalog(self) -> BackupCatalog:
        return BackupCatalog(Path(self._directory()))

    def _record_verified(
        self,
        path,
        manifest,
        cancellation_event=None,
        *,
        verified=True,
        payload_bytes=None,
    ) -> None:
        from ..kernel.archive import manifest_requirements

        requirements = manifest_requirements(manifest)
        if payload_bytes is None:
            with tarfile.open(path, "r:") as archive:
                payload_bytes = archive.getmember("payload.tar.gz").size
        requirements["payload_bytes"] = payload_bytes
        self.catalog.update(
            path.name,
            verification={
                "status": "verified" if verified else "unverified",
                "verified_at": now() if verified else None,
                "error": None,
            },
            sha256=digest(path, cancellation_event),
            read_requirements=requirements,
            fingerprint=[path.stat().st_size, path.stat().st_mtime_ns],
            created_at=manifest.created_at.isoformat(),
            purpose=manifest.reason,
            capture_validated=True,
        )

    async def delete_snapshot(self, identifier):
        """Delete an unprotected local archive; external copies remain independent."""
        async with self.server.operation_lock:
            from .recovery import RestoreJournal

            await run_in_thread(RestoreJournal(self.server).ensure_clear)
            path = await run_in_thread(self.resolve_backup, identifier)
            value = await run_in_thread(self.catalog.load)
            record = value["archives"].get(path.name, {})
            if record.get("pinned") or is_protected_until(
                record.get("protected_until")
            ):
                raise BackupRestoreError(
                    "Unpin this backup and wait for its safety protection to expire before deleting it."
                )
            await run_in_thread(path.unlink)
            value["archives"].pop(path.name, None)
            await run_in_thread(self.catalog.save, value)
            await self._notify_backup(path.name, "delete", "completed")

    async def verify_snapshot(
        self, identifier, recovery_key=None, *, record_failure=True
    ):
        """Extract and authenticate in isolation, then validate restorable structures."""
        await report_stage("Verifying backup contents")
        async with self.server.operation_lock:
            path = await run_in_thread(self.resolve_backup, identifier)
            try:
                password = await run_in_thread(self._password, path, recovery_key)
                async with temporary_directory(
                    prefix=".bsm-verify-", parent=path.parent
                ) as directory:
                    staging = Path(directory)
                    from ..kernel.work import backup_worker

                    read_stats: dict[str, int] = {}
                    manifest = await backup_worker(
                        self.unpack_snapshot,
                        path,
                        staging,
                        password,
                        read_stats=read_stats,
                    )
                    await report_stage("Validating restorable backup structures")
                    await backup_worker(
                        self._validate_recovery_contents, staging, manifest
                    )
                await report_stage("Recording backup verification")
                await run_in_thread(
                    self._record_verified,
                    path,
                    manifest,
                    payload_bytes=read_stats["payload_bytes"],
                )
            except Exception:
                if record_failure:
                    try:
                        stat_result = await run_in_thread(path.stat)
                        await run_in_thread(
                            self.catalog.update,
                            identifier,
                            fingerprint=[stat_result.st_size, stat_result.st_mtime_ns],
                            verification={
                                "status": "failed",
                                "verified_at": now(),
                                "error": "Archive authentication or recovery validation failed.",
                            },
                        )
                    except Exception:
                        self.logger.warning(
                            "Could not persist backup verification failure for '%s'.",
                            identifier,
                            exc_info=True,
                        )
                    await self._notify_backup(identifier, "verify", "failed")
                raise
            await self._notify_backup(identifier, "verify", "completed")
            return BackupVerification(status="verified", verified_at=now())

    @staticmethod
    def _validate_recovery_contents(
        staging: Path, manifest: Any, spool: "CaptureSpool | None" = None
    ) -> None:

        def _has_staged_file(rel_path: str) -> bool:
            target = staging / rel_path
            if spool is not None and spool.has_file(target):
                return True
            return target.is_file()

        def _read_staged_bytes(rel_path: str) -> bytes:
            target = staging / rel_path
            if spool is not None:
                data = spool.read_bytes(target)
                if data is not None:
                    return data
            return target.read_bytes()

        if manifest.components["world"] == "included" and not any(
            _has_staged_file(f"world/{name}") for name in ("level.dat", "level.txt")
        ):
            raise BackupRestoreError("Backup world metadata is missing.")
        if manifest.components["server.properties"] == "included":
            from .unified import UnifiedServerBackups

            UnifiedServerBackups._read_world_text(
                _read_staged_bytes(PREFIXES["server.properties"]).decode("utf-8-sig")
            )
        for component in ("allowlist.json", "permissions.json"):
            if manifest.components[component] == "included" and not isinstance(
                json.loads(_read_staged_bytes(PREFIXES[component])), list
            ):
                raise BackupRestoreError("Invalid player access configuration.")
        if manifest.components["bsm_settings"] == "included":
            ServerSettingsExport.model_validate_json(
                _read_staged_bytes(PREFIXES["bsm_settings"])
            )

    async def annotate_snapshot(self, identifier, label=None, notes=None):
        async with self.server.operation_lock:
            await run_in_thread(self.resolve_backup, identifier)
            updates = {}
            if label is not None:
                if len(label) > 120:
                    raise BackupRestoreError(
                        "Backup labels are limited to 120 characters."
                    )
                updates["label"] = label
            if notes is not None:
                if len(notes) > 2000:
                    raise BackupRestoreError(
                        "Backup notes are limited to 2,000 characters."
                    )
                updates["notes"] = notes
            await run_in_thread(self.catalog.update, identifier, **updates)

    async def pin_snapshot(self, identifier: str, pinned: bool):
        async with self.server.operation_lock:
            await run_in_thread(self.resolve_backup, identifier)
            await run_in_thread(self.catalog.update, identifier, pinned=pinned)

    def destination_configs(self) -> dict:
        return {
            name: config.model_dump() if hasattr(config, "model_dump") else config
            for name, config in self.server.settings.get(
                "backups.destinations", {}
            ).items()
        }

    async def copy_snapshot(
        self, identifier: str, destination: str, *, automatic=False
    ):
        await report_stage("Copying backup to destination")
        async with self.server.operation_lock:
            configured = self.destination_configs()
            item = configured.get(destination)
            if not item or not item.get("enabled", True):
                raise BackupRestoreError("Backup destination is not enabled.")
            path = await run_in_thread(self.resolve_backup, identifier)
            value = await run_in_thread(self.catalog.load)
            copies = value["archives"].get(identifier, {}).get("copies", {})
            previous = copies.get(destination, {})
            attempts = previous.get("attempts", 0) if automatic else 0
            copies[destination] = {"status": "pending", "attempts": attempts + 1}
            await run_in_thread(self.catalog.update, identifier, copies=copies)

            try:
                await run_in_thread(
                    DirectoryDestination(item["path"]).publish,
                    path,
                    self.server.server_name,
                )
                await run_in_thread(remember_copy, self, identifier, destination, path)
                copies[destination] = {
                    "status": "completed",
                    "completed_at": now(),
                    "attempts": attempts + 1,
                }
            except Exception:
                copies[destination] = {
                    "status": "failed",
                    "attempts": attempts + 1,
                    "next_retry_at": (
                        datetime.now(timezone.utc)
                        + timedelta(seconds=min(3600, 60 * 2 ** (attempts + 1)))
                    ).isoformat(),
                    "error": "Destination copy failed; check availability and free space.",
                }
                await run_in_thread(self.catalog.update, identifier, copies=copies)
                await self._notify_backup(identifier, "copy", "failed", destination)
                raise BackupRestoreError(
                    "Local backup is safe, but its destination copy failed."
                ) from None
            await run_in_thread(self.catalog.update, identifier, copies=copies)
            await self._notify_backup(identifier, "copy", "completed", destination)

    async def backup_health(self) -> BackupHealth:
        summaries = await self.list_snapshots()
        value = await run_in_thread(self.catalog.load)
        entries = [value["archives"].get(item.backup_id, {}) for item in summaries]
        keys = await run_in_thread(self.credentials.metadata)
        known = {item["key_id"] for item in keys["keys"]}
        used = {item.key_id for item in summaries if item.encrypted and item.key_id}

        schedule_status = get_default_schedule_status_provider()
        assurance = await run_in_thread(readiness, self, summaries, value, known)
        created_stamps = [e["created_at"] for e in entries if e.get("created_at")]
        verified_stamps = [
            e["verification"]["verified_at"]
            for e in entries
            if e.get("verification", {}).get("status") == "verified"
            and e.get("verification", {}).get("verified_at")
        ]
        return BackupHealth(
            **assurance,
            schedule=(
                schedule_status(self, value) if schedule_status is not None else None
            ),
            count=len(summaries),
            total_bytes=sum(item.size for item in summaries),
            last_success_at=(
                max(created_stamps, key=timestamp_sort_key) if created_stamps else None
            ),
            last_verified_at=(
                max(verified_stamps, key=timestamp_sort_key)
                if verified_stamps
                else None
            ),
            last_failure_at=value.get("last_failure_at"),
            last_error=value.get("last_error"),
            unverified_count=sum(
                i.verification.status == "unverified" for i in summaries
            ),
            failed_count=sum(
                i.error is not None or i.verification.status == "failed"
                for i in summaries
            ),
            missing_key_ids=sorted(used - known),
            older_key_ids=sorted(used - {keys["active"]}),
            destination_failures=sum(
                copy.status not in ("completed", "pruned")
                for i in summaries
                for name, copy in i.copies.items()
                if name in self.destination_configs()
                and self.destination_configs()[name].get("enabled", True)
            ),
            verification_interval_hours=self.server.settings.get(
                "backups.verification_interval_hours", 0
            ),
        )

    async def maintain_backups(self):
        """Perform one bounded unit, leaving queued interactive work first in line."""
        if self.server.operation_lock.locked() or self.server.operation_lock.waiting:
            return

        if await maintain_assurance(self):
            return
        interval = self.server.settings.get("backups.verification_interval_hours", 0)
        # Listing releases its lock before any expensive work starts.
        summaries = await self.list_snapshots()
        for item in summaries:
            if (
                self.server.operation_lock.locked()
                or self.server.operation_lock.waiting
            ):
                return

            due = item.verification.verified_at is None or (
                datetime.now(timezone.utc) - parsed_time(item.verification.verified_at)
            ) >= timedelta(hours=interval)
            if interval and due:
                try:
                    await self.verify_snapshot(item.backup_id)
                except Exception:
                    self.logger.warning(
                        "Periodic backup verification needs attention for '%s'.",
                        item.filename,
                        exc_info=True,
                    )
                return
            dest_configs = self.destination_configs()
            if not dest_configs:
                continue
            catalog_state = await run_in_thread(self.catalog.load)
            for name, config in dest_configs.items():
                copy = item.copies.get(name)
                current = await run_in_thread(
                    copy_current,
                    self,
                    item.backup_id,
                    name,
                    config,
                    catalog_state,
                )
                due_copy = (
                    copy is None
                    or (copy.status == "completed" and not current)
                    or (
                        copy.status not in ("completed", "pruned")
                        and copy.attempts < 3
                        and (
                            copy.next_retry_at is None
                            or datetime.now(timezone.utc)
                            >= parsed_time(copy.next_retry_at)
                        )
                    )
                )
                if config.get("enabled", True) and due_copy:
                    try:
                        await self.copy_snapshot(item.backup_id, name, automatic=True)
                    except Exception:
                        self.logger.warning(
                            "Backup destination retry needs attention for '%s'.",
                            item.filename,
                            exc_info=True,
                        )
                    return

    async def prune_managed_snapshots(self) -> CleanupResult:
        async with self.server.operation_lock:
            from .recovery import RestoreJournal

            if await run_in_thread(RestoreJournal(self.server).path.exists):
                return CleanupResult(
                    retained=[i.filename for i in await self.list_snapshots()]
                )
            files = [i for i in await self.list_snapshots() if i.error is None]
            count = self.server.settings.get("retention.backups", 3)
            if count == 0:
                return CleanupResult(retained=[i.filename for i in files])
            value = await run_in_thread(self.catalog.load)
            metadata = value["archives"]
            ordered = sorted(
                files,
                key=lambda i: (
                    timestamp_sort_key(metadata.get(i.filename, {}).get("created_at")),
                    i.filename,
                ),
                reverse=True,
            )
            retained = {i.filename for i in ordered[:count]}
            retained.update(
                i.filename for i in ordered if i.verification.status == "failed"
            )
            moment = datetime.now(timezone.utc)
            retained.update(
                i.filename
                for i in ordered
                if i.pinned or is_protected_until(i.protected_until, moment)
            )
            for kind, setting in (
                ("day", "keep_daily"),
                ("week", "keep_weekly"),
                ("month", "keep_monthly"),
            ):
                buckets: set[str] = set()
                limit = self.server.settings.get("backups." + setting, 0)
                for item in ordered:
                    stamp = metadata.get(item.filename, {}).get("created_at")
                    if not stamp or len(buckets) >= limit:
                        continue
                    date = parsed_time(stamp)
                    bucket = date.strftime(
                        "%Y-%m-%d"
                        if kind == "day"
                        else "%G-%V" if kind == "week" else "%Y-%m"
                    )
                    if bucket not in buckets:
                        retained.add(item.filename)
                        buckets.add(bucket)
            budget = self.server.settings.get("backups.storage_budget_bytes", 0)
            if len(retained) == len(ordered) and (
                not budget or sum(i.size for i in ordered) <= budget
            ):
                return CleanupResult(retained=sorted(retained))
            # Require an unchanged validated capture or a verified recovery point
            # whose decryption key is available if encrypted.
            # Retention never initiates expensive full extraction implicitly.
            try:
                keyring_metadata = self.credentials.metadata()
                known_keys = {
                    item["key_id"]
                    for item in keyring_metadata.get("keys", [])
                    if isinstance(item, dict) and item.get("key_id")
                }
            except Exception:
                known_keys = set()
            usable = None
            for item in ordered:
                try:
                    if item.encrypted and item.key_id not in known_keys:
                        continue
                    record = metadata.get(item.filename, {})
                    trusted = (
                        item.verification.status == "verified"
                        or (
                            record.get("capture_validated", False)
                            and item.verification.status != "failed"
                        )
                    ) and record.get("sha256") == await run_in_thread(
                        lambda fn=item.filename: digest(self.resolve_backup(fn))
                    )
                    requirements = record.get("read_requirements", {})
                    within_limits = (
                        bool(requirements)
                        and requirements.get("entries", 1_000_001)
                        <= self.server.settings.get("backups.max_files", 1_000_000)
                        and max(
                            requirements.get("expanded_bytes", 1024**4 + 1),
                            requirements.get("payload_bytes", 1024**4 + 1),
                        )
                        <= self.server.settings.get(
                            "backups.max_expanded_bytes", 1024**4
                        )
                        and item.size
                        <= self.server.settings.get(
                            "backups.max_archive_bytes", 1024**4
                        )
                    )
                    if not trusted or not within_limits:
                        continue
                    usable = item.filename
                    retained.add(usable)
                    break
                except Exception:
                    retained.add(item.filename)
            if usable is None:
                return CleanupResult(retained=[i.filename for i in files])
            budget = self.server.settings.get("backups.storage_budget_bytes", 0)
            protected = {
                i.filename
                for i in ordered
                if i.pinned
                or i.verification.status == "failed"
                or is_protected_until(i.protected_until, moment)
            } | {usable}
            if budget:
                total = sum(i.size for i in ordered if i.filename in retained)
                for item in reversed(ordered):
                    if total <= budget:
                        break
                    if item.filename in retained and item.filename not in protected:
                        retained.remove(item.filename)
                        total -= item.size
            deleted, failures = [], {}
            for item in ordered:
                if item.filename in retained:
                    continue
                try:
                    await run_in_thread(
                        lambda fn=item.filename: self.resolve_backup(fn).unlink()
                    )
                    deleted.append(item.filename)
                    metadata.pop(item.filename, None)
                except OSError:

                    failures[item.filename] = classify_failure(
                        OSError("Backup could not be removed.")
                    ).error
            # Reload updates made by verification before removing deleted records.
            value = await run_in_thread(self.catalog.load)
            for filename in deleted:
                value["archives"].pop(filename, None)
            await run_in_thread(self.catalog.save, value)
            return CleanupResult(
                deleted=deleted, retained=sorted(retained), failures=failures
            )

    def restore_comparison(
        self,
        staging,
        targets,
        cancellation_event=None,
        *,
        manifest=None,
        hashes=None,
        max_workers: int | None = None,
    ):
        from .recovery import settings_export

        io_workers = (
            resolve_io_workers(max_workers)
            if max_workers is not None
            else get_io_workers(self.server.settings)
        )
        validated = (
            {staging / item.path: (item.size, item.sha256) for item in manifest.files}
            if manifest
            else {}
        )

        def checksum(path):
            check_cancellation(cancellation_event)
            if path in validated:
                return validated[path][1]
            cached = hashes.get(path) if hashes is not None else None
            metadata = path.stat()
            if cached is not None and cached[:2] == (
                metadata.st_size,
                metadata.st_mtime_ns,
            ):
                return cached[2]
            return digest(path, cancellation_event)

        changes: list[RestoreFileChange] = []
        settings: list[RestoreValueChange] = []
        counts: dict[str, int] = {"added": 0, "replaced": 0, "removed": 0}
        for component, name in targets.items():
            check_cancellation(cancellation_event)
            if component == "bsm_settings":
                before = settings_export(self.server).model_dump(mode="json")
                after = json.loads((staging / PREFIXES[component]).read_bytes())
                for key in ("autostart", "autoupdate", "target_version", "custom"):
                    if before.get(key) != after.get(key):
                        settings.append(
                            RestoreValueChange(
                                component=component,
                                key=key,
                                before=(
                                    "[redacted]"
                                    if key == "custom"
                                    else str(before.get(key))
                                ),
                                after=(
                                    "[redacted]"
                                    if key == "custom"
                                    else str(after.get(key))
                                ),
                            )
                        )
                continue
            source, target = staging / PREFIXES[component], self._component_target(
                component, name
            )
            if component == "server_directory":

                for entry in server_entries(target):
                    self._check_tree(entry, cancellation_event)
            elif target.exists():
                self._check_tree(target, cancellation_event)

            def files(root):
                if not root.exists():
                    return {}
                return (
                    {
                        p.relative_to(root).as_posix(): p
                        for p in tree_paths(root, cancellation_event)
                        if p != root
                        if component != "server_directory"
                        or not p.relative_to(root)
                        .parts[0]
                        .casefold()
                        .startswith(".bsm-")
                        if p.is_file()
                    }
                    if root.is_dir()
                    else {"": root}
                )

            old, new = files(target), files(source)
            overlapping = sorted(old.keys() & new.keys())
            replaced_map: dict[str, bool] = {}

            def _is_replaced(relative: str, abort_event) -> tuple[str, bool]:
                check_cancellation(cancellation_event)
                if abort_event.is_set():
                    raise InterruptedError("Restore comparison aborted.")
                old_path = old[relative]
                new_path = new[relative]
                old_meta = old_path.stat()
                new_info = validated.get(new_path)
                new_size = (
                    new_info[0] if new_info is not None else new_path.stat().st_size
                )
                if old_meta.st_size != new_size:
                    return relative, True
                cached = hashes.get(old_path) if hashes is not None else None
                if cached is not None and cached[:2] == (
                    old_meta.st_size,
                    old_meta.st_mtime_ns,
                ):
                    old_hash = cached[2]
                else:
                    old_hash = digest(old_path, cancellation_event)
                new_hash = new_info[1] if new_info is not None else checksum(new_path)
                return relative, old_hash != new_hash

            if overlapping:
                for relative, is_rep in run_concurrent_tasks(
                    overlapping,
                    _is_replaced,
                    max_workers=io_workers,
                    cancellation_event=cancellation_event,
                    thread_name_prefix="bsm-restore-diff",
                    collect_results=True,
                ):
                    replaced_map[relative] = is_rep

            for relative in sorted(old.keys() | new.keys()):
                check_cancellation(cancellation_event)
                action: Literal["added", "replaced", "removed"] | None = (
                    "added"
                    if relative not in old
                    else (
                        "removed"
                        if relative not in new
                        else ("replaced" if replaced_map.get(relative) else None)
                    )
                )
                if action:
                    counts[action] += 1
                    if len(changes) < 1000:
                        changes.append(
                            RestoreFileChange(
                                component=component,
                                path=name + ("/" + relative if relative else ""),
                                action=action,
                            )
                        )
            if component in ("permissions.json", "allowlist.json"):
                current_entries: Any
                try:
                    current_entries = (
                        json.loads(target.read_bytes()) if target.exists() else []
                    )
                except (ValueError, UnicodeError):
                    current_entries = None
                next_entries = json.loads(source.read_bytes())
                if current_entries != next_entries:
                    settings.append(
                        RestoreValueChange(
                            component=component,
                            key=(
                                "player access"
                                if component == "allowlist.json"
                                else "operator permissions"
                            ),
                            before=(
                                f"{len(current_entries)} entries (values hidden)"
                                if isinstance(current_entries, list)
                                else "Invalid current JSON (values hidden)"
                            ),
                            after=f"{len(next_entries)} entries (values hidden)",
                        )
                    )
            if component == "server.properties":

                def properties(path):
                    if not path.exists():
                        return {}
                    return dict(
                        line.split("=", 1)
                        for line in path.read_text(encoding="utf-8-sig").splitlines()
                        if "=" in line and not line.lstrip().startswith("#")
                    )

                before, after = properties(target), properties(source)
                public = {
                    "server-name",
                    "gamemode",
                    "difficulty",
                    "level-name",
                    "max-players",
                    "server-port",
                    "server-portv6",
                    "allow-cheats",
                    "online-mode",
                    "allow-list",
                    "view-distance",
                    "tick-distance",
                }
                for key in sorted(before.keys() | after.keys()):
                    if before.get(key) != after.get(key):
                        settings.append(
                            RestoreValueChange(
                                component=component,
                                key=key,
                                before=(
                                    before.get(key) if key in public else "[redacted]"
                                ),
                                after=after.get(key) if key in public else "[redacted]",
                            )
                        )
        return changes, counts, settings
