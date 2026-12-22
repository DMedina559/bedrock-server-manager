from pathlib import Path

from bedrock_server_manager.api.backup_restore import (
    create_server_backup,
    inspect_server_backup,
    list_server_snapshots,
    plan_server_restore,
    prune_old_backups,
    restore_server_snapshot,
)
from bedrock_server_manager.models import PruneOldBackupsRequest
from bedrock_server_manager.models.backup_restore import (
    CreateSnapshotRequest,
    InspectSnapshotRequest,
    ListSnapshotsRequest,
    PlanSnapshotRestoreRequest,
    RestoreSnapshotRequest,
)


async def test_unified_api_round_trip_and_pruning(app_context, populated_server):
    name = populated_server.server_name

    # Prune unified archives
    await populated_server.settings.set("retention.backups", 3)
    for _ in range(2):
        await populated_server.backups.create_snapshot()
    created = await create_server_backup(
        CreateSnapshotRequest(server_name=name),
        app_context=app_context,
    )
    assert created.backup.filename.endswith(".bsmbackup")
    assert created.backup.file_count > 0
    assert "world" in created.backup.components
    assert "manifest" not in created.backup.model_dump()

    await populated_server.settings.set("retention.backups", 1)
    prune_res = await prune_old_backups(
        PruneOldBackupsRequest(server_name=name), app_context=app_context
    )
    assert prune_res.status == "success"
    snapshots = await populated_server.backups.list_snapshots()
    assert len(snapshots) == 1

    # Round-trip create, list, inspect, plan, restore
    await populated_server.settings.set("retention.backups", 3)
    snapshot = (
        await create_server_backup(
            CreateSnapshotRequest(server_name=name), app_context=app_context
        )
    ).backup
    listing = await list_server_snapshots(
        ListSnapshotsRequest(server_name=name), app_context=app_context
    )
    assert any(b.backup_id == snapshot.backup_id for b in listing.backups)
    inspection = await inspect_server_backup(
        InspectSnapshotRequest(server_name=name, backup_id=snapshot.backup_id),
        app_context=app_context,
    )
    assert inspection.backup.manifest.source_server == name
    world = (
        Path(populated_server.paths.server_dir)
        / "worlds"
        / await populated_server.get_world_name()
    )
    marker = world / "marker.txt"
    marker.write_text("remove this newer file")
    request = dict(server_name=name, backup_id=snapshot.backup_id, components=["world"])
    plan = (
        await plan_server_restore(
            PlanSnapshotRestoreRequest(**request), app_context=app_context
        )
    ).plan
    result = await restore_server_snapshot(
        RestoreSnapshotRequest(**request, token=plan.token), app_context=app_context
    )
    assert result.result.committed
    assert not marker.exists()


async def test_restore_running_server_skips_start_backup_and_update(
    app_context, populated_server, plugin_factory
):
    server = populated_server
    await server.set_autoupdate(True)
    snapshot = await server.backups.create_snapshot()
    await server.start()
    original_process = server.process._process
    for name in ("backup_on_start", "update_before_start"):
        path = (
            Path(__file__).parents[2]
            / "src/bedrock_server_manager/plugins/default"
            / f"{name}.py"
        )
        await plugin_factory(name, path.read_text())
    selected = ["world", "bsm_settings"]
    plan = await server.backups.plan_restore(snapshot.backup_id, selected)
    result = await restore_server_snapshot(
        RestoreSnapshotRequest(
            server_name=server.server_name,
            backup_id=snapshot.backup_id,
            components=selected,
            token=plan.token,
        ),
        app_context=app_context,
    )
    assert result.result.restarted
    assert result.result.restart_error is None
    assert original_process.returncode is not None
    snapshots = await server.backups.list_snapshots()
    assert len(snapshots) == 2
    assert sum(item.purpose == "pre_restore" for item in snapshots) == 1
    assert server.configuration.snapshot().autoupdate


async def test_create_backup_defaults_to_not_stopping_running_server(
    app_context, populated_server, dummy_server_args
):
    server = populated_server
    dummy_server_args(server, "--startup-delay-ms=0", "--save-files-from-disk")
    await server.start()
    original_process = server.process._process

    request = CreateSnapshotRequest(server_name=server.server_name)
    assert request.stop_start_server is False

    created = await create_server_backup(request, app_context=app_context)
    assert created.status == "success"
    assert original_process.returncode is None
    assert server.process._process is original_process
    assert await server.is_running()


async def test_create_backup_stop_start_server_cycles_running_server_and_skips_start_plugins(
    app_context, populated_server, plugin_factory, monkeypatch
):
    server = populated_server
    await server.set_autoupdate(True)
    await server.start()
    original_process = server.process._process
    for name in ("backup_on_start", "update_before_start"):
        path = (
            Path(__file__).parents[2]
            / "src/bedrock_server_manager/plugins/default"
            / f"{name}.py"
        )
        await plugin_factory(name, path.read_text())

    running_during_snapshot: list[bool] = []
    original_create_snapshot = server.backups.create_snapshot

    async def spy_create_snapshot(*args, **kwargs):
        running_during_snapshot.append(await server.is_running(force_scan=True))
        return await original_create_snapshot(*args, **kwargs)

    monkeypatch.setattr(server.backups, "create_snapshot", spy_create_snapshot)

    created = await create_server_backup(
        CreateSnapshotRequest(server_name=server.server_name, stop_start_server=True),
        app_context=app_context,
    )
    assert created.status == "success"
    assert running_during_snapshot == [False]
    assert original_process.returncode is not None
    assert await server.is_running()
    assert server.process._process is not original_process
    snapshots = await server.backups.list_snapshots()
    assert len(snapshots) == 1
    assert snapshots[0].purpose == "manual"


async def test_create_backup_stop_start_server_noop_when_stopped_and_restarts_on_failure(
    app_context, populated_server, monkeypatch
):
    import pytest

    server = populated_server
    assert not await server.is_running()

    created = await create_server_backup(
        CreateSnapshotRequest(server_name=server.server_name, stop_start_server=True),
        app_context=app_context,
    )
    assert created.status == "success"
    assert not await server.is_running()

    await server.start()
    original_process = server.process._process

    async def failing_create_snapshot(*args, **kwargs):
        raise RuntimeError("simulated backup failure")

    monkeypatch.setattr(server.backups, "create_snapshot", failing_create_snapshot)

    with pytest.raises(RuntimeError, match="simulated backup failure"):
        await create_server_backup(
            CreateSnapshotRequest(
                server_name=server.server_name, stop_start_server=True
            ),
            app_context=app_context,
        )

    assert original_process.returncode is not None
    assert await server.is_running()
    assert server.process._process is not original_process
