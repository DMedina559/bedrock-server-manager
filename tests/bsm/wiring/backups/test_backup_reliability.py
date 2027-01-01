"""Recover real process interruptions and validate backup scheduling boundaries."""

import asyncio
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bsm_test_utils import assert_trees_equal, build_tree_inventory

from bedrock_server_manager.backups.kernel.models import (
    BASE_COMPONENTS,
    PACK_COMPONENTS,
)
from bedrock_server_manager.backups.server.recovery import RestoreJournal
from bedrock_server_manager.scheduler.runner import activation
from bedrock_server_manager.state.settings import ScheduledTask


def _try_symlink(
    link: Path, target: Path, *, target_is_directory: bool = False
) -> bool:
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
        return True
    except (OSError, NotImplementedError):
        return False


@pytest.mark.parametrize("stage", ["all_files", "commit"])
async def test_process_killed_during_restore_is_recovered(tmp_path, stage):
    root = tmp_path / "server"
    root.mkdir()
    (root / "server.properties").write_text("original")
    (root / "behavior_packs").mkdir()
    (root / "behavior_packs" / "pack.json").write_text("original pack")
    script = """
import sys
from pathlib import Path
from types import SimpleNamespace
from bedrock_server_manager.backups.server.recovery import RestoreJournal
root = Path(sys.argv[1])
server = SimpleNamespace(paths=SimpleNamespace(server_dir=str(root)), server_name="test")
journal = RestoreJournal(server)
journal.begin(["server.properties", "behavior_packs"], False)
stage = sys.argv[2]
if stage != "begin":
    replacement = root / "replacement"
    replacement.write_text("replacement")
    journal.replace(0, replacement)
if stage in ("all_files", "commit"):
    replacement = root / "replacement-pack"
    replacement.mkdir()
    (replacement / "pack.json").write_text("replacement pack")
    journal.replace(1, replacement)
if stage == "commit":
    journal.commit()
print("ready", flush=True)
sys.stdin.read()
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(root), stage],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = await asyncio.wait_for(
            asyncio.to_thread(process.stdout.readline), timeout=20
        )
        if ready != "ready\n":
            raise AssertionError(process.stderr.read())
        process.kill()
        await asyncio.to_thread(process.wait, 10)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()
    server = SimpleNamespace(
        paths=SimpleNamespace(server_dir=str(root)),
        server_name="test",
        is_running=AsyncMock(return_value=False),
    )
    # A new recovery owner sees only persisted state from the terminated process.
    await RestoreJournal(server).recover()
    assert (root / "server.properties").read_text() == (
        "replacement" if stage == "commit" else "original"
    )
    assert (root / "behavior_packs" / "pack.json").read_text() == (
        "replacement pack" if stage == "commit" else "original pack"
    )
    assert not (root / ".bsm-restore").exists()
    await RestoreJournal(server).recover()


async def test_pack_capture_dry_run_and_restore(populated_server):
    server = populated_server
    root = Path(server.paths.server_dir)
    originals = {}
    for name in PACK_COMPONENTS:
        (root / name).mkdir(exist_ok=True)
        (root / name / "manifest.json").write_text('{"pack":"original"}')
        (root / name / "empty").mkdir()
        originals[name] = build_tree_inventory(root / name)
    snapshot = await server.backups.create_snapshot(
        components=list(BASE_COMPONENTS + PACK_COMPONENTS)
    )
    assert snapshot.manifest.format_version == 1
    assert all(
        snapshot.manifest.components[name] == "included" for name in PACK_COMPONENTS
    )
    for name in PACK_COMPONENTS:
        (root / name / "manifest.json").write_text('{"pack":"changed"}')
    plan = await server.backups.plan_restore(
        snapshot.backup_id, list(PACK_COMPONENTS), dry_run=True
    )
    assert plan.dry_run and plan.checked_files == 4 and plan.sufficient_space
    assert all(
        (root / name / "manifest.json").read_text() == '{"pack":"changed"}'
        for name in PACK_COMPONENTS
    )
    await server.backups.restore_snapshot(
        snapshot.backup_id, plan.components, plan.token
    )
    for name, original in originals.items():
        assert_trees_equal(original, root / name)


async def test_old_manifests_remain_readable(populated_server, tmp_path):
    from bedrock_server_manager.backups.kernel.archive import unpack, write_archive
    from bedrock_server_manager.backups.kernel.models import BASE_COMPONENTS, PREFIXES

    server = populated_server
    snapshot = await server.backups.create_snapshot()
    staging = tmp_path / "contents"
    staging.mkdir()
    manifest = unpack(server.backups.resolve_backup(snapshot.backup_id), staging)
    old = manifest.model_copy(
        update={
            "format_version": 1,
            "files": [
                item for item in manifest.files if item.component in BASE_COMPONENTS
            ],
            "directories": [
                name
                for name in manifest.directories
                if any(
                    name == PREFIXES[c] or name.startswith(PREFIXES[c] + "/")
                    for c in BASE_COMPONENTS
                )
            ],
            "components": {key: manifest.components[key] for key in BASE_COMPONENTS},
        }
    )
    target = tmp_path / "old.bsmbackup"
    write_archive(staging, target, old, None, None)
    destination = tmp_path / "read-old"
    destination.mkdir()
    assert unpack(target, destination).format_version == 1


async def test_schedules_catch_up_once_and_survive_restart(
    app_context, populated_server, monkeypatch
):
    backups = populated_server.backups
    name = populated_server.server_name
    service = app_context.scheduler
    activated = datetime(2026, 10, 19, 2, tzinfo=timezone.utc)
    config = ScheduledTask(
        task="backup:create",
        targets={"servers": [name]},
        time="03:00",
        timezone="UTC",
    ).model_dump()
    monkeypatch.setattr(
        service.repository, "_activation", lambda cfg: activation(cfg, activated)
    )
    await service.repository.save("job", config)

    from bedrock_server_manager.scheduler.targets import ServerTargetModel

    async def _drain_scheduler(timeout: float = 5.0) -> None:
        async with asyncio.timeout(timeout):
            while service.coordinator.active_count > 0:
                await asyncio.sleep(0.01)

    async def execute(*, target=None, options=None, execution_context=None):
        await backups.create_snapshot(
            purpose="scheduled", _schedule_slot=execution_context["idempotency_key"]
        )

    async def reconcile(server, key):
        value = backups.catalog.load()
        return any(
            item.get("schedule_slot") == key
            and (backups.catalog.directory / filename).is_file()
            for filename, item in value["archives"].items()
        )

    service.tasks.register(
        "test:backup_reconcile",
        execute,
        target_model=ServerTargetModel,
        with_context=True,
        requires_server_lock=False,
        reconcile_handler=reconcile,
    )
    config = dict(config, task="test:backup_reconcile")
    await service.repository.save("job", config)

    await service.tick_once(now=activated)
    await _drain_scheduler()
    assert len(await backups.list_snapshots()) == 0

    await service.tick_once(now=activated + timedelta(hours=3))
    await _drain_scheduler()
    assert len(await backups.list_snapshots()) == 1

    await service.tick_once(now=activated + timedelta(hours=4))
    await _drain_scheduler()
    summaries = await backups.list_snapshots()
    assert len(summaries) == 1 and summaries[0].purpose == "scheduled"

    # Publication preceded a manager interruption: mark target interrupted and reconcile.
    groups = await service.repository.list_execution_groups("job")
    group = await service.repository.get_execution_group(groups[0]["group_id"])
    exec_id = group["targets"][0]["execution_id"]
    await service.repository.complete_target_execution(
        exec_id,
        lease=None,
        status="interrupted",
        finished_at=(activated + timedelta(hours=4)).isoformat(),
        error="simulated interruption",
    )
    updated_group = await service.repository.get_execution_group(groups[0]["group_id"])
    await service._reconcile_recovered_targets(updated_group["targets"])
    await service.tick_once(now=activated + timedelta(hours=5))
    await _drain_scheduler()
    assert len(await backups.list_snapshots()) == 1


async def test_metadata_edits_do_not_rewrite_archive(populated_server):
    from bedrock_server_manager.backups.kernel.archive import digest

    backups = populated_server.backups
    snapshot = await backups.create_snapshot()
    before = digest(backups.resolve_backup(snapshot.backup_id))
    await backups.annotate_snapshot(
        snapshot.backup_id, "Before upgrade", "Recovery checkpoint"
    )
    item = (await backups.list_snapshots())[0]
    assert item.label == "Before upgrade" and item.notes == "Recovery checkpoint"
    assert digest(backups.resolve_backup(snapshot.backup_id)) == before


async def test_capacity_reports_both_filesystems_and_blocks_before_stop(
    populated_server, monkeypatch
):
    from bedrock_server_manager.backups.kernel import space
    from bedrock_server_manager.error import BackupRestoreError

    server = populated_server
    snapshot = await server.backups.create_snapshot()
    server_root = Path(server.paths.server_dir)
    plan = await server.backups.plan_restore(snapshot.backup_id, ["server.properties"])

    class Anchor:
        def __init__(self, device):
            self.device = device

        def stat(self):
            return SimpleNamespace(st_dev=self.device)

    monkeypatch.setattr(
        space, "existing_parent", lambda path: Anchor(1 if path == server_root else 2)
    )
    monkeypatch.setattr(
        space.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(free=0 if path.device == 2 else 10**12),
    )
    volumes = space.restore_capacity(
        server.backups, snapshot.manifest, plan.destinations
    )
    assert len(volumes) == 2 and not all(v.sufficient for v in volumes)
    assert next(v for v in volumes if "backups" in v.roles).sufficient is False
    # The archive volume is checked before extracting any restore-plan contents.
    with pytest.raises(BackupRestoreError, match="Insufficient space"):
        await server.backups.plan_restore(snapshot.backup_id, ["server.properties"])
    stop = AsyncMock()
    with pytest.raises(BackupRestoreError, match="Insufficient space"):
        await server.backups.restore_snapshot(
            snapshot.backup_id, plan.components, plan.token, stop_server=stop
        )
    stop.assert_not_called()


async def test_maintenance_yields_to_interactive_work(populated_server, monkeypatch):
    backups = populated_server.backups
    await backups.create_snapshot()
    verify = AsyncMock()
    monkeypatch.setattr(backups, "verify_snapshot", verify)
    async with populated_server.operation_lock:
        await backups.maintain_backups()
    verify.assert_not_called()


async def test_scheduled_failures_have_bounded_retries(
    app_context, populated_server, monkeypatch
):
    backups = populated_server.backups
    name = populated_server.server_name
    service = app_context.scheduler
    activated = datetime(2026, 10, 19, 2, tzinfo=timezone.utc)
    config = ScheduledTask(
        task="backup:create",
        targets={"servers": [name]},
        time="03:00",
        timezone="UTC",
        catch_up=False,
    ).model_dump()
    monkeypatch.setattr(
        service.repository, "_activation", lambda cfg: activation(cfg, activated)
    )
    await service.repository.save("job", config)
    create = AsyncMock(side_effect=OSError("Disk unavailable"))
    monkeypatch.setattr(backups, "create_snapshot", create)

    from bedrock_server_manager.scheduler.targets import ServerTargetModel

    async def _drain_scheduler(timeout: float = 5.0) -> None:
        async with asyncio.timeout(timeout):
            while service.coordinator.active_count > 0:
                await asyncio.sleep(0.01)

    async def execute(*, target=None, options=None, execution_context=None):
        await backups.create_snapshot(
            purpose="scheduled", _schedule_slot=execution_context["idempotency_key"]
        )

    service.tasks.register(
        "test:backup_fail_cap",
        execute,
        target_model=ServerTargetModel,
        with_context=True,
        requires_server_lock=False,
    )
    config = dict(config, task="test:backup_fail_cap")
    await service.repository.save("job", config)

    await service.tick_once(now=activated)
    await _drain_scheduler()
    await service.tick_once(now=activated + timedelta(hours=1))
    await _drain_scheduler()
    for _ in range(4):
        groups = await service.repository.list_execution_groups("job")
        group = await service.repository.get_execution_group(groups[0]["group_id"])
        next_retry = group["targets"][0].get("next_retry_at")
        if next_retry is None:
            break
        retry_dt = datetime.fromisoformat(next_retry)
        await service.tick_once(now=retry_dt + timedelta(seconds=5))
        await _drain_scheduler()
    assert create.await_count == 3
    groups = await service.repository.list_execution_groups("job")
    assert groups[0]["status"] == "failed"


async def test_scheduled_capture_uses_backup_hooks(
    app_context, populated_server, monkeypatch
):
    from bedrock_server_manager.api.backup_restore import create_server_backup
    from bedrock_server_manager.models.backup_restore import CreateSnapshotRequest

    name = populated_server.server_name
    service = app_context.scheduler
    activated = datetime(2026, 10, 19, 2, tzinfo=timezone.utc)
    config = ScheduledTask(
        task="backup:create",
        targets={"servers": [name]},
        time="03:00",
        timezone="UTC",
    ).model_dump()
    monkeypatch.setattr(
        service.repository, "_activation", lambda cfg: activation(cfg, activated)
    )
    await service.repository.save("job", config)
    seen = []

    async def before(**data):
        seen.append(data["request"].purpose)

    app_context.events.subscribe("before_backup", before, owner="application")

    from bedrock_server_manager.scheduler.targets import ServerTargetModel

    async def _drain_scheduler(timeout: float = 5.0) -> None:
        async with asyncio.timeout(timeout):
            while service.coordinator.active_count > 0:
                await asyncio.sleep(0.01)

    async def execute(*, target=None, options=None, execution_context=None):
        await create_server_backup(
            CreateSnapshotRequest(
                server_name=name,
                purpose="scheduled",
                schedule_slot=execution_context["idempotency_key"],
            ),
            app_context=app_context,
        )

    service.tasks.register(
        "test:backup_hooks",
        execute,
        target_model=ServerTargetModel,
        with_context=True,
        requires_server_lock=False,
    )
    config = dict(config, task="test:backup_hooks")
    await service.repository.save("job", config)

    await service.tick_once(now=activated)
    await _drain_scheduler()
    await service.tick_once(now=activated + timedelta(hours=1))
    await _drain_scheduler()
    assert seen == ["scheduled"]


async def test_prune_skips_encrypted_snapshot_with_missing_key(
    populated_server, monkeypatch
):
    backups = populated_server.backups
    # Create an unencrypted snapshot (usable without any key)
    await populated_server.settings.set("backups.encryption", False)
    unencrypted = await backups.create_snapshot()
    # Create a newer encrypted snapshot whose key we will subsequently drop from metadata
    backups.credentials.rotate()
    await populated_server.settings.set("backups.encryption", True)
    encrypted = await backups.create_snapshot()
    assert encrypted.key_id is not None

    await populated_server.settings.set("retention.backups", 1)
    backups.credentials.path.unlink()

    # Even with retention.backups=1, the usable unencrypted snapshot must be retained
    result = await backups.prune_managed_snapshots()
    remaining_names = {s.filename for s in await backups.list_snapshots()}
    assert unencrypted.filename in remaining_names
    assert unencrypted.filename in result.retained


def test_restore_journal_rollback_handles_missing_parent_dir(populated_server):
    import json

    from bedrock_server_manager.backups.server.recovery import RestoreJournal

    journal = RestoreJournal(populated_server)
    journal.begin(["nonexistent_subdir/file.txt"], restore_settings=False)
    data = json.loads(journal.record.read_text(encoding="utf-8"))
    data["entries"] = [
        {
            "target": "nonexistent_subdir/file.txt",
            "existed": False,
            "backup": None,
            "started": True,
            "rolled_back": False,
        }
    ]
    journal._rollback_files(data)
    assert not (journal.root / "nonexistent_subdir" / "file.txt").exists()


def test_app_backup_restore_rejects_destination_symlink_and_unpack_checks_hash(
    tmp_path, monkeypatch
):
    import gzip
    import io
    import tarfile

    from bedrock_server_manager.backups.app import (
        ApplicationBackupError,
        create_app_backup,
        restore_app_backup,
        unpack_app_archive,
    )

    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir()
    data_dir.mkdir()
    cfg_file = config_dir / "settings.json"
    cfg_file.write_text('{"ok": true}', encoding="utf-8")
    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    archive_path = tmp_path / "app.bsmappbackup"

    monkeypatch.setattr(
        "bedrock_server_manager.backups.app.check_bsm_offline",
        lambda *args, **kwargs: (True, None),
    )

    create_app_backup(
        config_dir=str(config_dir),
        data_dir=str(data_dir),
        db_url=db_url,
        output_path=archive_path,
        components={"config"},
        encrypt=False,
    )

    # Replace destination file with a symlink; restore must refuse
    outside_target = tmp_path / "outside.json"
    outside_target.write_text("untouched", encoding="utf-8")
    cfg_file.unlink()
    if _try_symlink(cfg_file, outside_target):
        with pytest.raises(ApplicationBackupError, match="symbolic link"):
            restore_app_backup(
                archive_path=archive_path,
                config_dir=str(config_dir),
                data_dir=str(data_dir),
                db_url=db_url,
                components={"config"},
            )
        assert outside_target.read_text(encoding="utf-8") == "untouched"

    # Tamper with payload file bytes (same length, different content) and verify unpack catches SHA-256 mismatch
    tampered_archive = tmp_path / "tampered.bsmappbackup"
    with tarfile.open(archive_path, "r") as src_outer:
        bsm_member = src_outer.getmember("bsm.json")
        bsm_bytes = src_outer.extractfile(bsm_member).read()
        payload_member = src_outer.getmember("payload.tar.gz")
        payload_bytes = src_outer.extractfile(payload_member).read()

    rebuilt_payload = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(payload_bytes), mode="r:gz") as src_inner,
        gzip.GzipFile(fileobj=rebuilt_payload, mode="wb", mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w|") as dst_inner,
    ):
        for member in src_inner.getmembers():
            data = src_inner.extractfile(member).read() if member.isreg() else b""
            if member.name.endswith("settings.json"):
                data = b'{"ok": 1234}'  # same 12-byte length, different hash
                member.size = len(data)
            dst_inner.addfile(member, io.BytesIO(data) if member.isreg() else None)

    rebuilt_payload_bytes = rebuilt_payload.getvalue()
    with tarfile.open(tampered_archive, "w") as dst_outer:
        bsm_info = tarfile.TarInfo("bsm.json")
        bsm_info.size = len(bsm_bytes)
        dst_outer.addfile(bsm_info, io.BytesIO(bsm_bytes))
        payload_info = tarfile.TarInfo("payload.tar.gz")
        payload_info.size = len(rebuilt_payload_bytes)
        dst_outer.addfile(payload_info, io.BytesIO(rebuilt_payload_bytes))

    with pytest.raises(ApplicationBackupError, match="checksum mismatch"):
        unpack_app_archive(tampered_archive, tmp_path / "unpack_out", materialize=True)


async def test_prune_allows_pruning_encrypted_only_catalog_when_key_present(
    populated_server,
):
    backups = populated_server.backups
    backups.credentials.rotate()
    await populated_server.settings.set("backups.encryption", True)
    first = await backups.create_snapshot()
    second = await backups.create_snapshot()
    assert first.key_id is not None and second.key_id is not None

    await populated_server.settings.set("retention.backups", 1)
    result = await backups.prune_managed_snapshots()
    assert first.filename in result.deleted
    assert second.filename in result.retained


def test_app_restore_preflight_sqlite_wal_rollback_and_empty_components(
    tmp_path, monkeypatch
):
    import shutil
    import sqlite3

    from bedrock_server_manager.backups import app as app_backup_module
    from bedrock_server_manager.backups.app import (
        ApplicationBackupError,
        create_app_backup,
        restore_app_backup,
    )

    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir()
    data_dir.mkdir()
    cfg_file = config_dir / "settings.json"
    cfg_file.write_text('{"v": 1}', encoding="utf-8")
    themes_dir = data_dir / "themes"
    themes_dir.mkdir()
    (themes_dir / "theme.css").write_text("body {}", encoding="utf-8")

    db_path = tmp_path / "app.db"
    db_url = f"sqlite:///{db_path}"
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)")
    conn.execute("INSERT INTO items (val) VALUES ('from_backup')")
    conn.commit()
    conn.close()

    archive_path = tmp_path / "full.bsmappbackup"
    monkeypatch.setattr(
        "bedrock_server_manager.backups.app.check_bsm_offline",
        lambda *args, **kwargs: (True, None),
    )

    # H11: empty component set rejected at boundary
    with pytest.raises(ApplicationBackupError, match="At least one component"):
        create_app_backup(
            config_dir=str(config_dir),
            data_dir=str(data_dir),
            db_url=db_url,
            output_path=archive_path,
            components=set(),
            encrypt=False,
        )

    create_app_backup(
        config_dir=str(config_dir),
        data_dir=str(data_dir),
        db_url=db_url,
        output_path=archive_path,
        components={"config", "data", "database"},
        encrypt=False,
    )

    with pytest.raises(ApplicationBackupError, match="At least one component"):
        restore_app_backup(
            archive_path=archive_path,
            config_dir=str(config_dir),
            data_dir=str(data_dir),
            db_url=db_url,
            components=set(),
        )

    # H05: symlink in later component ('data') must abort before modifying earlier ('config')
    cfg_file.write_text('{"v": 2}', encoding="utf-8")
    outside = tmp_path / "outside.css"
    outside.write_text("outside", encoding="utf-8")
    (themes_dir / "theme.css").unlink()
    if _try_symlink(themes_dir / "theme.css", outside):
        with pytest.raises(ApplicationBackupError, match="symbolic link"):
            restore_app_backup(
                archive_path=archive_path,
                config_dir=str(config_dir),
                data_dir=str(data_dir),
                db_url=db_url,
                components={"config", "data"},
            )
        assert cfg_file.read_text(encoding="utf-8") == '{"v": 2}'
        (themes_dir / "theme.css").unlink()

    # H03: WAL committed data must survive a failed os.replace during database restore
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("INSERT INTO items (val) VALUES ('committed_in_wal')")
    conn.commit()
    conn.close()

    real_replace = app_backup_module.os.replace
    fail_once = {"failed": False}

    def flaky_replace(src, dst):
        if not fail_once["failed"] and Path(dst) == db_path:
            fail_once["failed"] = True
            raise PermissionError("simulated locked target")
        return real_replace(src, dst)

    monkeypatch.setattr(app_backup_module.os, "replace", flaky_replace)
    with pytest.raises(PermissionError, match="simulated locked target"):
        restore_app_backup(
            archive_path=archive_path,
            config_dir=str(config_dir),
            data_dir=str(data_dir),
            db_url=db_url,
            components={"database"},
        )

    verify_conn = sqlite3.connect(db_path)
    rows = [r[0] for r in verify_conn.execute("SELECT val FROM items ORDER BY id")]
    verify_conn.close()
    assert "committed_in_wal" in rows

    # H05: symlinked config_dir root is rejected even when restoring only 'data'
    real_cfg = tmp_path / "real_cfg"
    real_cfg.mkdir()
    symlink_cfg = tmp_path / "symlink_cfg"
    if _try_symlink(symlink_cfg, real_cfg, target_is_directory=True):
        with pytest.raises(ApplicationBackupError, match="symbolic link"):
            restore_app_backup(
                archive_path=archive_path,
                config_dir=str(symlink_cfg),
                data_dir=str(data_dir),
                db_url=db_url,
                components={"data"},
            )

    # H03: persistent os.replace failure with genuine uncheckpointed WAL data preserves snapshot
    wal_src = tmp_path / "wal_src.db"
    wal_conn = sqlite3.connect(wal_src)
    wal_conn.execute("PRAGMA journal_mode=WAL")
    wal_conn.execute("PRAGMA wal_autocheckpoint=0")
    wal_conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)")
    wal_conn.commit()
    wal_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    wal_conn.execute("INSERT INTO items (val) VALUES ('committed_only_in_wal')")
    wal_conn.commit()

    crash_db = tmp_path / "crash_target.db"
    shutil.copy2(wal_src, crash_db)
    shutil.copy2(Path(f"{wal_src}-wal"), Path(f"{crash_db}-wal"))
    if Path(f"{wal_src}-shm").exists():
        shutil.copy2(Path(f"{wal_src}-shm"), Path(f"{crash_db}-shm"))
    wal_conn.close()
    assert Path(f"{crash_db}-wal").stat().st_size > 0

    def always_fail_replace(src, dst):
        if Path(dst) == crash_db:
            raise PermissionError("persistent lock on target")
        return real_replace(src, dst)

    monkeypatch.setattr(app_backup_module.os, "replace", always_fail_replace)
    with pytest.raises(
        ApplicationBackupError, match="Pre-restore SQLite snapshot preserved at:"
    ) as exc_info:
        restore_app_backup(
            archive_path=archive_path,
            config_dir=str(config_dir),
            data_dir=str(data_dir),
            db_url=f"sqlite:///{crash_db}",
            components={"database"},
        )

    preserved_path = Path(
        str(exc_info.value).split("Pre-restore SQLite snapshot preserved at: ", 1)[1]
    )
    assert preserved_path.is_file()
    preserved_conn = sqlite3.connect(preserved_path)
    preserved_rows = [
        r[0] for r in preserved_conn.execute("SELECT val FROM items ORDER BY id")
    ]
    preserved_conn.close()
    assert "committed_only_in_wal" in preserved_rows


def test_app_backup_catalog_symlinks_db_permissions_and_clean_empty_restore(
    tmp_path, monkeypatch
):
    import os
    import sqlite3

    from bedrock_server_manager.backups.app import (
        AppBackupCatalog,
        ApplicationBackupError,
        create_app_backup,
        drill_app_backup,
        restore_app_backup,
    )

    monkeypatch.setattr(
        "bedrock_server_manager.backups.app.check_bsm_offline",
        lambda *args, **kwargs: (True, None),
    )

    # 1. AppBackupCatalog rejects symlinked catalog.json
    cat_dir = tmp_path / "cat"
    cat_dir.mkdir()
    outside_json = tmp_path / "outside_cat.json"
    outside_json.write_text('{"archives": {}}', encoding="utf-8")
    if _try_symlink(cat_dir / "catalog.json", outside_json):
        catalog = AppBackupCatalog(cat_dir)
        with pytest.raises(ApplicationBackupError, match="symbolic link"):
            catalog.load()
        with pytest.raises(ApplicationBackupError, match="symbolic link"):
            catalog.save({"archives": {}})

    # 2. Clean restore of initially-empty directories & private DB permissions
    config_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    config_dir.mkdir()
    data_dir.mkdir()
    db_path = tmp_path / "secure.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO t (name) VALUES ('clean')")
    conn.commit()
    conn.close()

    archive_path = tmp_path / "empty_dirs.bsmappbackup"
    create_app_backup(
        config_dir=str(config_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{db_path}",
        output_path=archive_path,
        components={"config", "plugins", "data", "database"},
        encrypt=False,
    )

    # Requesting an absent component ('credentials') fails explicitly
    with pytest.raises(ApplicationBackupError, match="not present in backup archive"):
        restore_app_backup(
            archive_path=archive_path,
            config_dir=str(config_dir),
            data_dir=str(data_dir),
            db_url=f"sqlite:///{db_path}",
            components={"credentials"},
        )

    # Add post-backup files in plugins/themes/config; restore must retire them cleanly
    (config_dir / "stale.json").write_text("{}", encoding="utf-8")
    (data_dir / "plugins").mkdir()
    (data_dir / "plugins" / "rogue.py").write_text("x = 1", encoding="utf-8")
    (data_dir / "themes").mkdir()
    (data_dir / "themes" / "rogue.css").write_text("body {}", encoding="utf-8")
    if os.name != "nt":
        db_path.chmod(0o644)

    restore_app_backup(
        archive_path=archive_path,
        config_dir=str(config_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{db_path}",
    )
    assert not (config_dir / "stale.json").exists()
    assert not (data_dir / "plugins").exists()
    assert not (data_dir / "themes").exists()
    if os.name != "nt":
        assert db_path.stat().st_mode & 0o777 == 0o600

    # Shared root (config_dir == data_dir): restoring 'plugins' + 'data' must not clobber restored plugins
    shared_root = tmp_path / "shared"
    (shared_root / "plugins").mkdir(parents=True)
    (shared_root / "plugins" / "kept.py").write_text("ok = True", encoding="utf-8")
    shared_archive = tmp_path / "shared.bsmappbackup"
    create_app_backup(
        config_dir=str(shared_root),
        data_dir=str(shared_root),
        db_url=f"sqlite:///{db_path}",
        output_path=shared_archive,
        components={"plugins", "data"},
        encrypt=False,
    )
    (shared_root / "plugins" / "extra.py").write_text("bad = True", encoding="utf-8")
    restore_app_backup(
        archive_path=shared_archive,
        config_dir=str(shared_root),
        data_dir=str(shared_root),
        db_url=f"sqlite:///{db_path}",
        components={"plugins", "data"},
    )
    assert (shared_root / "plugins" / "kept.py").is_file()
    assert not (shared_root / "plugins" / "extra.py").exists()

    # Custom --output into an existing directory (e.g. Docker /data bind mount) must not chmod 0700 the parent mount
    mount_dir = tmp_path / "mounted_data"
    mount_dir.mkdir()
    if os.name != "nt":
        mount_dir.chmod(0o755)
    mounted_archive = mount_dir / "smoke.bsmappbackup"
    create_app_backup(
        config_dir=str(config_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{db_path}",
        output_path=mounted_archive,
        components={"config"},
        encrypt=False,
    )
    drill_res = drill_app_backup(
        mounted_archive,
        config_dir=str(config_dir),
        data_dir=str(data_dir),
        db_url=f"sqlite:///{db_path}",
    )
    assert drill_res.status == "passed"
    if os.name != "nt":
        assert mount_dir.stat().st_mode & 0o777 == 0o755
        assert (mount_dir / "catalog.json").stat().st_mode & 0o777 == 0o600
        fresh_cat_dir = tmp_path / "fresh_catalog_dir"
        AppBackupCatalog(fresh_cat_dir).save({"archives": {}})
        assert fresh_cat_dir.stat().st_mode & 0o777 == 0o700
