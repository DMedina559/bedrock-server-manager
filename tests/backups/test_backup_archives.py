"""Archive validation and offline recovery exercise the actual portable format."""

import io
import tarfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from bedrock_server_manager.__main__ import create_cli_app
from bedrock_server_manager.backups.kernel.archive import safe_name
from bedrock_server_manager.error import BackupRestoreError
from bedrock_server_manager.plugins.host.files import (
    read_plugin_json,
    write_plugin_json,
)


def test_portable_paths_reject_unsafe_names():
    for name in (
        "../escape",
        "/absolute",
        "C:/absolute",
        "world\\escape",
        "world/CON.txt",
        "world/thing.",
        "world/a:b",
        "world//file",
        "world/./file",
    ):
        with pytest.raises(BackupRestoreError):
            safe_name(name)


async def test_offline_encrypted_extraction_requires_no_database(
    populated_server, tmp_path
):
    key = populated_server.backups.credentials.rotate()
    snapshot = await populated_server.backups.create_snapshot(encrypted=True)
    source = Path(populated_server.backups.server_backup_directory) / snapshot.filename
    destination = tmp_path / "offline"
    result = CliRunner().invoke(
        create_cli_app(),
        [
            "--db-url",
            "unavailable://",
            "backup",
            "extract",
            str(source),
            str(destination),
            "--recovery-key",
        ],
        input=key.secret.get_secret_value() + "\n",
    )
    assert result.exit_code == 0, result.output
    assert (destination / "world" / "level.dat").exists()
    assert (destination / "manifest.json").exists()
    assert not (destination / "credentials").exists()


async def test_corrupt_encrypted_backup_does_not_restore(populated_server):
    server = populated_server
    server.backups.credentials.rotate()
    snapshot = await server.backups.create_snapshot(encrypted=True)
    path = Path(server.backups.server_backup_directory) / snapshot.filename
    with tarfile.open(path) as source:
        first, payload = source.getmembers()
        metadata = source.extractfile(first).read()
        content = bytearray(source.extractfile(payload).read())
    content[-1] ^= 1
    with tarfile.open(path, "w") as archive:
        first.size = len(metadata)
        archive.addfile(first, io.BytesIO(metadata))
        payload.size = len(content)
        archive.addfile(payload, io.BytesIO(content))
    properties = Path(server.paths.server_properties_path).read_bytes()
    with pytest.raises(BackupRestoreError):
        await server.backups.plan_restore(snapshot.backup_id, ["server.properties"])
    assert Path(server.paths.server_properties_path).read_bytes() == properties


async def test_archive_inventory_rejects_extra_file(populated_server):

    server = populated_server
    snapshot = await server.backups.create_snapshot()
    path = Path(server.backups.server_backup_directory) / snapshot.filename
    with tarfile.open(path) as outer:
        metadata = outer.extractfile("bsm.json").read()
        compressed = outer.extractfile("payload.tar.gz").read()
    output = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(compressed), mode="r:gz") as source,
        tarfile.open(fileobj=output, mode="w:gz") as target,
    ):
        for member in source:
            target.addfile(
                member, source.extractfile(member) if member.isfile() else None
            )
        extra = tarfile.TarInfo("server-config/undeclared-secret")
        extra.size = 1
        target.addfile(extra, io.BytesIO(b"x"))
    with tarfile.open(path, "w") as outer:
        for name, content in (
            ("bsm.json", metadata),
            ("payload.tar.gz", output.getvalue()),
        ):
            member = tarfile.TarInfo(name)
            member.size = len(content)
            outer.addfile(member, io.BytesIO(content))
    with pytest.raises(BackupRestoreError):
        await server.backups.inspect_snapshot(snapshot.backup_id)


def test_plugin_files_are_owner_scoped(tmp_path):
    write_plugin_json(str(tmp_path), "first", "settings.json", {"value": 1})
    assert (tmp_path / "plugins" / "first" / "settings.json").is_file()
    assert read_plugin_json(str(tmp_path), "first", "settings.json") == {"value": 1}
    write_plugin_json(
        str(tmp_path), "first", "shared.json", {"shared": True}, scope="public"
    )
    assert (tmp_path / "plugins" / "public" / "shared.json").is_file()
    assert read_plugin_json(str(tmp_path), "second", "shared.json", scope="public") == {
        "shared": True
    }
    with pytest.raises(BackupRestoreError):
        read_plugin_json(str(tmp_path), "first", "../second/settings.json")
    with pytest.raises(BackupRestoreError):
        read_plugin_json(str(tmp_path), "first", "../../../credentials/backup.key")


async def test_restore_preview_redacts_secrets_and_retains_safety_backup(
    populated_server,
):
    server = populated_server
    properties = Path(server.paths.server_properties_path)
    properties.write_text(
        properties.read_text() + "\nserver-name=original\nprivate-token=old-secret\n"
    )
    snapshot = await server.backups.create_snapshot()
    properties.write_text(
        properties.read_text()
        .replace("server-name=original", "server-name=changed")
        .replace("old-secret", "new-secret")
    )
    plan = await server.backups.plan_restore(snapshot.backup_id, ["server.properties"])
    assert plan.change_counts["replaced"] == 1
    assert "old-secret" not in plan.model_dump_json()
    assert "new-secret" not in plan.model_dump_json()
    assert any(
        change.key == "server-name" and change.before == "changed"
        for change in plan.setting_changes
    )
    before = properties.read_bytes()
    result = await server.backups.restore_snapshot(
        snapshot.backup_id, ["server.properties"], plan.token
    )
    safety = next(
        item
        for item in await server.backups.list_snapshots()
        if item.backup_id == result.safety_backup_id
    )
    assert safety.purpose == "pre_restore" and safety.protected_until
    undo = await server.backups.plan_restore(safety.backup_id, ["server.properties"])
    await server.backups.restore_snapshot(
        safety.backup_id, ["server.properties"], undo.token
    )
    assert properties.read_bytes() == before


async def test_verification_failure_and_recovery_key_health(populated_server):
    server = populated_server
    await server.settings.set("backups.verify_after_create", True)
    original = server.backups.credentials.rotate()
    archive = await server.backups.create_snapshot(encrypted=True)
    server.backups.credentials.rotate()
    health = await server.backups.backup_health()
    assert health.older_key_ids == [original.key_id]
    assert not health.missing_key_ids
    with pytest.raises(BackupRestoreError):
        await server.backups.verify_snapshot(
            archive.backup_id, "wrong", record_failure=False
        )
    assert (await server.backups.list_snapshots())[0].verification.status == "verified"
    path = server.backups.resolve_backup(archive.backup_id)
    path.write_bytes(b"corrupt")
    with pytest.raises(BackupRestoreError):
        await server.backups.verify_snapshot(archive.backup_id)
    assert (await server.backups.backup_health()).failed_count == 1


async def test_destination_copy_preserves_encryption_and_retries(
    populated_server, tmp_path
):
    server = populated_server
    server.backups.credentials.rotate()
    destination = tmp_path / "remote"
    await server.settings.set(
        "backups.destinations", {"nas": {"path": str(destination), "enabled": True}}
    )
    archive = await server.backups.create_snapshot(encrypted=True)
    assert server.backups.resolve_backup(archive.backup_id).is_file()
    assert (await server.backups.list_snapshots())[0].copies["nas"].status == "failed"
    destination.mkdir()
    await server.backups.copy_snapshot(archive.backup_id, "nas")
    copied = destination / server.server_name / archive.filename
    assert (
        copied.read_bytes()
        == server.backups.resolve_backup(archive.backup_id).read_bytes()
    )
    assert (await server.backups.list_snapshots())[0].copies[
        "nas"
    ].status == "completed"
    copied.write_bytes(b"different content")
    with pytest.raises(BackupRestoreError):
        await server.backups.copy_snapshot(archive.backup_id, "nas")
    assert copied.read_bytes() == b"different content"


async def test_pins_safety_windows_and_last_usable_backup_survive_budget(
    populated_server,
):
    server = populated_server
    await server.settings.set("retention.backups", 0)
    first = await server.backups.create_snapshot()
    await server.backups.pin_snapshot(first.backup_id, True)
    second = await server.backups.create_snapshot(purpose="pre_restore")
    third = await server.backups.create_snapshot()
    server.backups.resolve_backup(third.backup_id).write_bytes(b"bad archive")
    await server.settings.set("retention.backups", 1)
    await server.settings.set("backups.storage_budget_bytes", 1)
    await server.backups.prune_snapshots()
    assert {i.backup_id for i in await server.backups.list_snapshots()} == {
        first.backup_id,
        second.backup_id,
        third.backup_id,
    }


async def test_disk_exhaustion_never_replaces_destination(
    populated_server, monkeypatch
):
    from collections import namedtuple

    import bedrock_server_manager.backups.server.unified as module

    server = populated_server
    archive = await server.backups.create_snapshot()
    properties = Path(server.paths.server_properties_path)
    properties.write_text(properties.read_text() + "\nserver-name=keep\n")
    before = properties.read_bytes()
    plan = await server.backups.plan_restore(archive.backup_id, ["server.properties"])
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(module.shutil, "disk_usage", lambda _: usage(100, 100, 0))
    with pytest.raises(BackupRestoreError, match="Insufficient space"):
        await server.backups.restore_snapshot(
            archive.backup_id, ["server.properties"], plan.token
        )
    assert properties.read_bytes() == before
    assert not (Path(server.paths.server_dir) / ".bsm-restore").exists()


async def test_prepare_new_server_remaps_ports_without_restoring_source(
    populated_server, app_context, dummy_server_zip, tmp_path, monkeypatch
):
    from bedrock_server_manager.api import install
    from bedrock_server_manager.api.backup_restore import prepare_backup_copy
    from bedrock_server_manager.models.backup_restore import (
        PrepareBackupCopyRequest,
    )

    server = populated_server
    snapshot = await server.backups.create_snapshot()
    original = Path(server.paths.server_properties_path).read_bytes()
    production_install = install.install_new_server
    archive = dummy_server_zip(target_dir=tmp_path)

    async def local_install(request, *, app_context):
        return await production_install(
            request.model_copy(
                update={"target_version": "CUSTOM", "server_zip_path": str(archive)}
            ),
            app_context=app_context,
        )

    monkeypatch.setattr(install, "install_new_server", local_install)
    prepared = await prepare_backup_copy(
        PrepareBackupCopyRequest(
            server_name=server.server_name,
            backup_id=snapshot.backup_id,
            target_server="recovered",
            server_port=19142,
            server_portv6=19143,
        ),
        app_context=app_context,
    )
    target = app_context.get_server("recovered")
    assert not await target.is_running()
    assert Path(server.paths.server_properties_path).read_bytes() == original
    inspected = await target.backups.inspect_snapshot(prepared.backup_id)
    assert inspected.manifest.source_server == server.server_name
    plan = await target.backups.plan_restore(
        prepared.backup_id, ["world", "server.properties", "bsm_settings"]
    )
    await target.backups.restore_snapshot(
        prepared.backup_id, plan.components, plan.token
    )
    assert "server-port=19142" in Path(target.paths.server_properties_path).read_text()
    assert (
        "server-portv6=19143" in Path(target.paths.server_properties_path).read_text()
    )
    assert not target.configuration.snapshot().autostart
    assert (
        Path(target.paths.server_dir) / "worlds" / "Bedrock level" / "level.dat"
    ).is_file() or any((Path(target.paths.server_dir) / "worlds").rglob("level.dat"))


async def test_periodic_verification_detects_corrupt_archive(populated_server):
    server = populated_server
    snapshot = await server.backups.create_snapshot()
    catalog = server.backups.catalog
    catalog.update(
        snapshot.backup_id,
        verification={"status": "verified", "verified_at": "2000-01-01T00:00:00+00:00"},
    )
    server.backups.resolve_backup(snapshot.backup_id).write_bytes(b"corrupt archive")
    await server.backups.maintain_backups()
    assert (await server.backups.backup_health()).failed_count == 1


async def test_locked_file_failure_preserves_restore_data(
    populated_server, monkeypatch
):
    from bedrock_server_manager.backups.server.recovery import RestoreJournal

    server = populated_server
    snapshot = await server.backups.create_snapshot()
    path = Path(server.paths.server_properties_path)
    path.write_text(path.read_text() + "\nserver-name=preserve\n")
    before = path.read_bytes()
    plan = await server.backups.plan_restore(snapshot.backup_id, ["server.properties"])

    def locked(*args):
        raise PermissionError("File is locked by another process")

    monkeypatch.setattr(RestoreJournal, "replace", locked)
    with pytest.raises(PermissionError):
        await server.backups.restore_snapshot(
            snapshot.backup_id, ["server.properties"], plan.token
        )
    assert path.read_bytes() == before
    assert not (Path(server.paths.server_dir) / ".bsm-restore").exists()
    assert any(
        item.purpose == "pre_restore" for item in await server.backups.list_snapshots()
    )


async def test_safety_backup_does_not_block_repair_of_damaged_configuration(
    populated_server,
):
    server = populated_server
    snapshot = await server.backups.create_snapshot()
    properties = Path(server.paths.server_properties_path)
    properties.write_text("damaged configuration without a world name")
    plan = await server.backups.plan_restore(snapshot.backup_id, ["server.properties"])
    result = await server.backups.restore_snapshot(
        snapshot.backup_id, plan.components, plan.token
    )
    assert "level-name=" in properties.read_text()
    safety = next(
        item
        for item in await server.backups.list_snapshots()
        if item.backup_id == result.safety_backup_id
    )
    assert safety.pinned
    assert safety.verification.status == "failed"
    inspected = await server.backups.inspect_snapshot(safety.backup_id)
    assert inspected.manifest.components["server.properties"] == "included"


async def test_safety_archive_preserves_replaced_inactive_world(populated_server):
    import shutil

    server = populated_server
    root = Path(server.paths.server_dir)
    properties = Path(server.paths.server_properties_path)
    active = await server.get_world_name()
    original_properties = properties.read_text()
    other = "OtherWorld"
    shutil.copytree(root / "worlds" / active, root / "worlds" / other)
    properties.write_text(
        original_properties.replace(f"level-name={active}", f"level-name={other}")
    )
    snapshot = await server.backups.create_snapshot()
    properties.write_text(original_properties)
    old_active = (root / "worlds" / active / "level.dat").read_bytes()
    replaced = root / "worlds" / other / "level.dat"
    replaced.write_bytes(b"newer inactive world")
    plan = await server.backups.plan_restore(
        snapshot.backup_id, ["world", "server.properties"]
    )
    restored = await server.backups.restore_snapshot(
        snapshot.backup_id, plan.components, plan.token
    )
    undo = await server.backups.plan_restore(
        restored.safety_backup_id, ["world", "server.properties"]
    )
    assert undo.destinations["world"] == "worlds/OtherWorld"
    await server.backups.restore_snapshot(
        restored.safety_backup_id, undo.components, undo.token
    )
    assert replaced.read_bytes() == b"newer inactive world"
    assert (root / "worlds" / active / "level.dat").read_bytes() == old_active
    assert properties.read_text() == original_properties


async def test_safety_metadata_failure_after_commit_reports_restored_data(
    populated_server, monkeypatch
):
    from bedrock_server_manager.backups.server.catalog import BackupCatalog

    server = populated_server
    await server.settings.set("backups.verify_after_create", True)
    snapshot = await server.backups.create_snapshot()
    properties = Path(server.paths.server_properties_path)
    original = properties.read_bytes()
    properties.write_text(properties.read_text() + "\nserver-name=changed\n")
    plan = await server.backups.plan_restore(snapshot.backup_id, ["server.properties"])
    update = BackupCatalog.update

    def fail_unpin(self, identifier, **metadata):
        if metadata.get("pinned") is False:
            raise OSError("Metadata disk is full")
        return update(self, identifier, **metadata)

    monkeypatch.setattr(BackupCatalog, "update", fail_unpin)
    result = await server.backups.restore_snapshot(
        snapshot.backup_id, plan.components, plan.token
    )
    assert result.committed and result.cleanup_warning
    assert properties.read_bytes() == original
    assert next(
        item
        for item in await server.backups.list_snapshots()
        if item.backup_id == result.safety_backup_id
    ).pinned


@pytest.mark.parametrize("encrypted", [False, True])
async def test_capture_and_restore_flush_writable_file_handles(
    populated_server, monkeypatch, encrypted
):
    """Enforce Windows' writable-descriptor requirement even on POSIX runners."""
    import os
    import stat

    server = populated_server
    if encrypted:
        server.backups.credentials.rotate()
    original_fsync = os.fsync
    flushed = []

    def windows_fsync(descriptor):
        if stat.S_ISREG(os.fstat(descriptor).st_mode):
            # A zero-byte write leaves content unchanged and rejects read-only FDs.
            os.write(descriptor, b"")
            flushed.append(descriptor)
        return original_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", windows_fsync)
    snapshot = await server.backups.create_snapshot(encrypted=encrypted)
    properties = Path(server.paths.server_properties_path)
    original = properties.read_bytes()
    properties.write_text(properties.read_text() + "\nserver-name=changed\n")
    plan = await server.backups.plan_restore(snapshot.backup_id, ["server.properties"])
    result = await server.backups.restore_snapshot(
        snapshot.backup_id, plan.components, plan.token
    )
    assert result.committed and result.safety_backup_id
    assert properties.read_bytes() == original
    assert len(flushed) >= 3


async def test_compression_profiles_preserve_recovery(populated_server):
    server = populated_server
    for compression in ("fast", "balanced", "small"):
        await server.settings.set("backups.compression", compression)
        backup = await server.backups.create_snapshot(mode="world")
        verified = await server.backups.verify_snapshot(backup.backup_id)
        assert verified.status == "verified"
        inspected = await server.backups.inspect_snapshot(backup.backup_id)
        assert inspected.manifest.mode == "world"
        assert "Compressing backup" in backup.stage_durations_ms
        assert "Recording archive integrity" in backup.stage_durations_ms


async def test_live_world_backup_benchmark(
    populated_server, tmp_path, dummy_server_args
):
    import asyncio

    import bsm_test_utils

    server = populated_server
    world_name = await server.get_world_name()
    server_dir = Path(server.paths.server_dir)
    world_dir = server_dir / "worlds" / world_name
    spec = bsm_test_utils.DatasetSpec(
        world_name=world_name,
        file_count=12,
        total_bytes=64 * 1024,
        component_weights={"worlds": 1},
        empty_dir_count=0,
        profile="seeded-random",
    )
    bsm_test_utils.create_server_dataset(server_dir, spec=spec)
    dummy_server_args(server, "--startup-delay-ms=0", "--save-files-from-disk")
    await server.start()

    archives = {}
    backup_ids = {}

    async def backup_world(_source, index):
        snapshot = await server.backups.create_snapshot(mode="world", encrypted=False)
        archive = Path(server.backups.server_backup_directory) / snapshot.filename
        archives[index] = archive
        backup_ids[index] = snapshot.backup_id
        return archive

    async def extract_world(index):
        destination = tmp_path / f"restored-{index}"
        await asyncio.to_thread(
            server.backups.unpack_snapshot, archives[index], destination
        )
        return destination / "world"

    result = await bsm_test_utils.measure_async_backup_restore(
        world_dir, backup_world, extract_world
    )
    manifest = (await server.backups.inspect_snapshot(backup_ids[0])).manifest
    assert manifest.capture_method == "live"
    assert result.runs[0].verified
    assert result.source_bytes >= spec.total_bytes


def test_multithreaded_spool_only_capture_skips_staging_materialization(
    tmp_path, monkeypatch
):
    import hashlib

    from bedrock_server_manager.backups.kernel import staging as backup_staging
    from bedrock_server_manager.backups.kernel.spool import CaptureSpool
    from bedrock_server_manager.backups.server import unified as backup_server

    monkeypatch.setattr(backup_staging, "SMALL_FILE_BUFFER_LIMIT", 4096)

    source = tmp_path / "src_world"
    (source / "empty_dir").mkdir(parents=True)
    (source / "nested" / "deep").mkdir(parents=True)

    expected: dict[str, bytes] = {
        "empty.bin": b"",
        "level.dat": b"header-bytes",
        "large.ldb": b"L" * 16384,
        "nested/deep/large2.ldb": bytes(range(256)) * 40,
    }
    for i in range(40):
        expected[f"nested/tile_{i:02d}.json"] = f'{{"tile": {i}}}'.encode("utf-8")

    for rel, payload in expected.items():
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    staging = tmp_path / "staging"
    staging.mkdir()
    target = staging / "world"

    with CaptureSpool(tmp_path / "captured.bin") as spool:
        backup_server.copy_source(
            source,
            target,
            spool=spool,
            materialize=False,
            max_workers=4,
        )
        assert not target.exists()
        assert (target / "empty_dir") in spool.directories
        assert (target / "nested" / "deep") in spool.directories

        for rel, payload in expected.items():
            virtual = target / rel
            assert spool.has_file(virtual)
            assert spool.read_bytes(virtual) == payload
            size, sha256, _ = spool.metadata[virtual]
            assert size == len(payload)
            assert sha256 == hashlib.sha256(payload).hexdigest()

        files, dirs = backup_server.inventory(
            staging, {"world": "included"}, spool=spool
        )
        assert "world" in dirs
        assert "world/empty_dir" in dirs
        assert "world/nested/deep" in dirs
        assert len(files) == len(expected)
        by_path = {item.path: item for item in files}
        for rel, payload in expected.items():
            entry = by_path[f"world/{rel}"]
            assert entry.size == len(payload)
            assert entry.sha256 == hashlib.sha256(payload).hexdigest()


@pytest.mark.parametrize("materialize", [False, True])
def test_multithreaded_copy_source_size_limits_truncates_small_and_large_files(
    tmp_path, monkeypatch, materialize
):
    import hashlib

    from bedrock_server_manager.backups.kernel import staging as backup_staging
    from bedrock_server_manager.backups.kernel.spool import CaptureSpool
    from bedrock_server_manager.backups.server import unified as backup_server

    monkeypatch.setattr(backup_staging, "SMALL_FILE_BUFFER_LIMIT", 4096)

    source = tmp_path / "world"
    source.mkdir()
    small = source / "level.dat"
    large = source / "big.ldb"
    full = source / "untouched.txt"
    small.write_bytes(b"0123456789ABCDEF")
    large.write_bytes(b"A" * 10000 + b"B" * 5000)
    full.write_bytes(b"keep-all")

    target = tmp_path / "out" / "world"
    limits = {small: 6, large: 9000}

    with CaptureSpool(tmp_path / "captured.bin") as spool:
        backup_server.copy_source(
            source,
            target,
            spool=spool,
            materialize=materialize,
            max_workers=4,
            size_limits=limits,
        )
        assert spool.read_bytes(target / "level.dat") == b"012345"
        assert spool.read_bytes(target / "big.ldb") == b"A" * 9000
        assert spool.read_bytes(target / "untouched.txt") == b"keep-all"
        assert (
            spool.metadata[target / "big.ldb"][1]
            == hashlib.sha256(b"A" * 9000).hexdigest()
        )
        if materialize:
            assert (target / "level.dat").read_bytes() == b"012345"
            assert (target / "big.ldb").read_bytes() == b"A" * 9000
        else:
            assert not target.exists()

    with CaptureSpool(tmp_path / "captured_short.bin") as spool:
        with pytest.raises(BackupRestoreError, match="missing or shorter"):
            backup_server.copy_source(
                source,
                tmp_path / "out2" / "world",
                spool=spool,
                materialize=materialize,
                max_workers=2,
                size_limits={small: 999},
            )


def test_multithreaded_copy_source_cancellation_and_error_propagation(
    tmp_path, monkeypatch
):
    import threading

    from bedrock_server_manager.backups.kernel.spool import CaptureSpool
    from bedrock_server_manager.backups.server import unified as backup_server

    source = tmp_path / "many"
    source.mkdir()
    for i in range(40):
        (source / f"f{i:02d}.txt").write_bytes(f"payload-{i}".encode("utf-8"))

    cancel = threading.Event()
    orig_append = CaptureSpool.append_bytes
    calls = 0

    def cancelling_append(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls >= 3:
            cancel.set()
        return orig_append(self, *args, **kwargs)

    monkeypatch.setattr(CaptureSpool, "append_bytes", cancelling_append)
    with CaptureSpool(tmp_path / "cancel.bin") as spool:
        with pytest.raises(InterruptedError):
            backup_server.copy_source(
                source,
                tmp_path / "out_cancel",
                cancellation_event=cancel,
                spool=spool,
                materialize=False,
                max_workers=4,
            )

    def failing_append(self, *args, **kwargs):
        raise OSError("Injected spool write failure")

    monkeypatch.setattr(CaptureSpool, "append_bytes", failing_append)
    with CaptureSpool(tmp_path / "fail.bin") as spool:
        with pytest.raises(OSError, match="Injected spool write failure"):
            backup_server.copy_source(
                source,
                tmp_path / "out_fail",
                spool=spool,
                materialize=False,
                max_workers=4,
            )


async def test_snapshot_capture_spools_all_components_without_materializing_contents(
    populated_server, monkeypatch
):
    from bedrock_server_manager.backups.server import unified as backup_server

    server = populated_server
    observed_staging_entries: list[list[Path]] = []
    orig_build_payload = backup_server.build_payload

    def spy_build_payload(
        staging, target, manifest, compression="balanced", *args, **kwargs
    ):
        observed_staging_entries.append(list(staging.iterdir()))
        spool = kwargs.get("spool")
        assert spool is not None
        for item in manifest.files:
            assert spool.has_file(staging / item.path)
        return orig_build_payload(
            staging, target, manifest, compression, *args, **kwargs
        )

    monkeypatch.setattr(backup_server, "build_payload", spy_build_payload)

    for mode in ("world", "selected", "full"):
        snapshot = await server.backups.create_snapshot(mode=mode, encrypted=False)
        verified = await server.backups.verify_snapshot(snapshot.backup_id)
        assert verified.status == "verified"

    assert observed_staging_entries == [[], [], []]


async def test_general_io_workers_setting_controls_backup_and_restore_concurrency(
    populated_server, monkeypatch
):
    from pydantic import ValidationError

    from bedrock_server_manager.backups.server import unified as backup_server
    from bedrock_server_manager.foundation.io import (
        DEFAULT_IO_WORKERS,
        MAX_IO_WORKERS,
        resolve_io_workers,
    )
    from bedrock_server_manager.state.settings import GeneralSettings

    assert GeneralSettings().io_workers == 0
    assert resolve_io_workers(0) == DEFAULT_IO_WORKERS
    assert resolve_io_workers(1) == 1
    assert resolve_io_workers(99) == MAX_IO_WORKERS
    with pytest.raises(ValidationError):
        GeneralSettings(io_workers=-1)
    with pytest.raises(ValidationError):
        GeneralSettings(io_workers=33)

    server = populated_server
    seen_copy_workers: list[int | None] = []
    seen_unpack_workers: list[int | None] = []
    seen_verify_workers: list[int | None] = []
    orig_copy_source = backup_server.copy_source
    orig_unpack = backup_server.unpack
    orig_verify = backup_server.verify_staging

    def spy_copy_source(*args, **kwargs):
        seen_copy_workers.append(kwargs.get("max_workers"))
        return orig_copy_source(*args, **kwargs)

    def spy_unpack(*args, **kwargs):
        seen_unpack_workers.append(kwargs.get("max_workers"))
        return orig_unpack(*args, **kwargs)

    def spy_verify(*args, **kwargs):
        seen_verify_workers.append(kwargs.get("max_workers"))
        return orig_verify(*args, **kwargs)

    monkeypatch.setattr(backup_server, "copy_source", spy_copy_source)
    monkeypatch.setattr(backup_server, "unpack", spy_unpack)
    monkeypatch.setattr(backup_server, "verify_staging", spy_verify)

    await server.settings.set("general.io_workers", 1)
    snapshot = await server.backups.create_snapshot(mode="world", encrypted=False)
    plan = await server.backups.plan_restore(
        snapshot.backup_id, ["world"], dry_run=True
    )
    assert plan.checked_files > 0
    assert seen_copy_workers == [1]
    assert seen_unpack_workers == [1]
    assert seen_verify_workers == [1]

    seen_copy_workers.clear()
    seen_unpack_workers.clear()
    seen_verify_workers.clear()
    await server.settings.set("general.io_workers", 0)
    snapshot2 = await server.backups.create_snapshot(mode="world", encrypted=False)
    plan2 = await server.backups.plan_restore(
        snapshot2.backup_id, ["world"], dry_run=True
    )
    assert plan2.checked_files > 0
    assert seen_copy_workers == [DEFAULT_IO_WORKERS]
    assert seen_unpack_workers == [DEFAULT_IO_WORKERS]
    assert seen_verify_workers == [DEFAULT_IO_WORKERS]


@pytest.mark.parametrize("workers", [1, 4])
def test_extract_archive_and_atomic_world_archive_concurrent(tmp_path, workers):
    import zipfile

    from bedrock_server_manager.filesystem.operations import (
        atomic_world_archive,
        extract_archive,
    )
    from bedrock_server_manager.foundation.io import copy_tree_concurrent

    source = tmp_path / "world_src"
    (source / "empty_sub").mkdir(parents=True)
    (source / "resource_packs" / "pack_a").mkdir(parents=True)
    expected: dict[str, bytes] = {"level.dat": b"world-header"}
    for i in range(30):
        expected[f"resource_packs/pack_a/tex_{i:02d}.png"] = (
            f"png-data-{i}".encode() * 64
        )
    for rel, content in expected.items():
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    # Round-trip atomic_world_archive -> extract_archive
    mcworld = tmp_path / f"export_{workers}.mcworld"
    atomic_world_archive(str(source), str(mcworld), max_workers=workers)

    extracted = tmp_path / f"extracted_{workers}"
    with zipfile.ZipFile(mcworld, "r") as zf:
        extract_archive(zf, extracted, max_workers=workers)

    # Ensure all per-thread ZipFile handles are closed (critical on Windows)
    mcworld.unlink()
    assert (extracted / "empty_sub").is_dir()
    for rel, content in expected.items():
        assert (extracted / rel).read_bytes() == content

    # Verify copy_tree_concurrent
    copied = tmp_path / f"copied_{workers}"
    copy_tree_concurrent(extracted, copied, max_workers=workers)
    assert (copied / "empty_sub").is_dir()
    for rel, content in expected.items():
        assert (copied / rel).read_bytes() == content


def test_extract_archive_concurrent_enforces_size_limit_and_bytesio(tmp_path):
    import zipfile

    from bedrock_server_manager.filesystem.operations import extract_archive

    # In-memory BytesIO ZipFile falls back cleanly to sequential extraction
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.txt", b"hello")
        zf.writestr("sub/b.txt", b"world")
    buf.seek(0)
    mem_out = tmp_path / "mem_out"
    with zipfile.ZipFile(buf, "r") as zf:
        extract_archive(zf, mem_out, max_workers=4)
    assert (mem_out / "a.txt").read_bytes() == b"hello"
    assert (mem_out / "sub" / "b.txt").read_bytes() == b"world"

    # Concurrent size limit enforcement on disk archive
    big_zip = tmp_path / "big.zip"
    with zipfile.ZipFile(big_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(10):
            zf.writestr(f"f{i}.bin", b"X" * 1024)
    with zipfile.ZipFile(big_zip, "r") as zf:
        with pytest.raises(zipfile.BadZipFile, match="exceeds limit"):
            extract_archive(zf, tmp_path / "boom", max_total_bytes=2048, max_workers=4)
    big_zip.unlink()
