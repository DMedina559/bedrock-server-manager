from pathlib import Path

from tests.bsm.web.helpers import task_result


async def test_restore_rejects_unsafe_or_missing_files_and_enforces_roles(
    auth_client, admin_auth_client, real_bedrock_server
):
    name = real_bedrock_server.server_name
    assert (
        await admin_auth_client.post(
            f"/api/v1/server/{name}/restore/action",
            json={"restore_type": "properties", "backup_file": "backup.properties"},
        )
    ).status_code == 404
    assert (
        await admin_auth_client.get(f"/api/v1/server/{name}/backup/list/all")
    ).status_code == 404
    assert (
        await auth_client.post(
            f"/api/v1/server/{name}/backup/action",
            json={"backup_type": "all"},
        )
    ).status_code == 404
    assert (
        await auth_client.post(f"/api/v1/server/{name}/backups", json={})
    ).status_code == 403
    assert (await auth_client.get("/api/v1/credentials/host")).status_code == 403
    assert (
        await auth_client.get(f"/api/v1/server/{name}/backups/report")
    ).status_code == 403


async def test_http_create_inspect_plan_restore(
    admin_auth_client, app_context, populated_server, wait_for_task
):
    client = admin_auth_client
    base = f"/api/v1/server/{populated_server.server_name}/backups"
    created = await task_result(
        client, app_context, await client.post(base, json={}), wait_for_task
    )
    assert "manifest" not in created["backup"]
    assert "stage_durations_ms" not in created["backup"]
    assert created["backup"]["file_count"] > 0
    identifier = created["backup"]["backup_id"]
    assert identifier.endswith(".bsmbackup")
    inspected = await task_result(
        client,
        app_context,
        await client.post(f"{base}/{identifier}/inspect", json={}),
        wait_for_task,
    )
    assert inspected["backup"]["manifest"]["components"]["bsm_settings"] == "included"
    properties = Path(populated_server.paths.server_properties_path)
    original = properties.read_bytes()
    properties.write_text(properties.read_text() + "\nserver-name=changed\n")
    planned = await task_result(
        client,
        app_context,
        await client.post(
            f"{base}/{identifier}/plan", json={"components": ["server.properties"]}
        ),
        wait_for_task,
    )
    restored = await task_result(
        client,
        app_context,
        await client.post(
            f"{base}/{identifier}/restore",
            json={
                "components": ["server.properties"],
                "token": planned["plan"]["token"],
            },
        ),
        wait_for_task,
    )
    assert restored["result"]["committed"]
    assert properties.read_bytes() == original
    downloaded = await client.get(f"{base}/{identifier}/download")
    assert downloaded.status_code == 200
    uploaded = await client.post(
        f"{base}/import",
        files={
            "file": ("backup.bsmbackup", downloaded.content, "application/octet-stream")
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    assert len(uploaded.json()["backups"]) == 3
    assert restored["result"]["safety_backup_id"]


async def test_recovery_key_is_not_in_tasks_or_diagnostics(
    admin_auth_client, app_context, populated_server, wait_for_task
):
    key = populated_server.backups.credentials.rotate()
    base = f"/api/v1/server/{populated_server.server_name}/backups"
    created = await task_result(
        admin_auth_client,
        app_context,
        await admin_auth_client.post(base, json={"encrypted": True}),
        wait_for_task,
    )
    identifier = created["backup"]["backup_id"]
    response = await admin_auth_client.post(
        f"{base}/{identifier}/inspect",
        json={"recovery_key": key.secret.get_secret_value()},
    )
    result = await task_result(admin_auth_client, app_context, response, wait_for_task)
    assert result["backup"]["encrypted"]
    tasks = await admin_auth_client.get("/api/v1/tasks/list")
    assert key.secret.get_secret_value() not in tasks.text
    metadata = await admin_auth_client.get("/api/v1/credentials/host")
    assert key.secret.get_secret_value() not in metadata.text
    kit = await admin_auth_client.get(
        f"/api/v1/credentials/host/backup/{key.key_id}/emergency-kit"
    )
    assert key.secret.get_secret_value() in kit.text
    assert kit.headers["cache-control"] == "no-store"


async def test_http_recovery_inspection_and_retry(
    admin_auth_client, app_context, populated_server, wait_for_task, tmp_path
):
    from bedrock_server_manager.backups.server.recovery import RestoreJournal

    server = populated_server
    original = Path(server.paths.allowlist_json_path).read_bytes()
    journal = RestoreJournal(server)
    journal.begin(["allowlist.json"], False)
    replacement = tmp_path / "replacement"
    replacement.write_text('[{"name":"changed"}]')
    journal.replace(0, replacement)
    endpoint = f"/api/v1/server/{server.server_name}/backups/recovery"
    status = await admin_auth_client.get(endpoint)
    assert status.json()["recovery"]["active"]
    result = await task_result(
        admin_auth_client,
        app_context,
        await admin_auth_client.post(endpoint),
        wait_for_task,
    )
    assert not result["recovery"]["active"]
    assert Path(server.paths.allowlist_json_path).read_bytes() == original


async def test_backup_health_management_and_native_upload_limit(
    admin_auth_client, app_context, populated_server, wait_for_task
):
    client = admin_auth_client
    base = f"/api/v1/server/{populated_server.server_name}/backups"
    created = await task_result(
        client, app_context, await client.post(base, json={}), wait_for_task
    )
    identifier = created["backup"]["backup_id"]
    for action in ("verify", "pin", "unpin"):
        await task_result(
            client,
            app_context,
            await client.post(f"{base}/{identifier}/manage", json={"action": action}),
            wait_for_task,
        )
    health = await client.get(f"{base}/health")
    assert health.status_code == 200 and health.json()["health"]["last_verified_at"]
    await app_context.settings.set("backups.max_archive_bytes", 1)
    too_large = await client.post(
        f"{base}/import", files={"file": ("huge.bsmbackup", b"x" * 70000)}
    )
    assert too_large.status_code == 413


async def test_recovery_report_download_is_redacted_and_not_cached(
    admin_auth_client, populated_server
):
    snapshot = await populated_server.backups.create_snapshot()
    response = await admin_auth_client.get(
        f"/api/v1/server/{populated_server.server_name}/backups/report"
    )
    assert response.status_code == 200
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="bsm-recovery-report.json"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert snapshot.filename not in response.text
    assert populated_server.paths.server_dir not in response.text
    assert response.json()["report"]["report_version"] == 1


async def test_slow_drill_keeps_reads_responsive_and_mutations_serialized(
    admin_auth_client, app_context, populated_server, wait_for_task, monkeypatch
):
    import asyncio
    import threading

    from bedrock_server_manager.backups.server import unified as implementation

    server = populated_server
    snapshot = await server.backups.create_snapshot(mode="world")
    entered, release = threading.Event(), threading.Event()
    original = implementation.verify_staging

    def slow(*args, cancellation_event=None, stage_callback=None, **kwargs):
        entered.set()
        while not release.wait(0.01):
            from bedrock_server_manager.foundation.concurrency import check_cancellation

            check_cancellation(cancellation_event)
        return original(
            *args,
            cancellation_event=cancellation_event,
            stage_callback=stage_callback,
            **kwargs,
        )

    monkeypatch.setattr(implementation, "verify_staging", slow)
    client = admin_auth_client
    base = f"/api/v1/server/{server.server_name}/backups"
    response = await client.post(
        f"{base}/{snapshot.backup_id}/manage", json={"action": "drill"}
    )
    assert response.status_code == 202
    task_id = response.json()["task_id"]
    waiting = None
    try:
        assert await asyncio.wait_for(asyncio.to_thread(entered.wait, 5), 6)

        async def mutate():
            async with server.operation_lock:
                return True

        waiting = asyncio.create_task(mutate())
        for url in (
            "/api/v1/account",
            "/api/v1/servers",
            base,
            f"{base}/health",
            f"/api/v1/tasks/status/{task_id}",
        ):
            observed = await asyncio.wait_for(client.get(url), 2)
            assert observed.status_code == 200, observed.text
        assert not waiting.done(), "Server mutation escaped drill serialization"
    finally:
        release.set()
        await wait_for_task(app_context, task_id)
        if waiting is not None:
            await waiting
    result = await client.get(f"/api/v1/tasks/status/{task_id}")
    assert result.json()["status"] == "completed"


async def test_http_create_backup_stop_start_server_flag(
    admin_auth_client, app_context, populated_server, wait_for_task, dummy_server_args
):
    from bedrock_server_manager.scheduler.tasks import BackupScheduleOptions

    assert BackupScheduleOptions().stop_start_server is False
    assert BackupScheduleOptions(stop_start_server=True).stop_start_server is True

    server = populated_server
    dummy_server_args(server, "--startup-delay-ms=0", "--save-files-from-disk")
    await server.start()
    original_process = server.process._process
    base = f"/api/v1/server/{server.server_name}/backups"

    default_created = await task_result(
        admin_auth_client,
        app_context,
        await admin_auth_client.post(base, json={}),
        wait_for_task,
    )
    assert default_created["status"] == "success"
    assert original_process.returncode is None
    assert server.process._process is original_process

    cycled_created = await task_result(
        admin_auth_client,
        app_context,
        await admin_auth_client.post(base, json={"stop_start_server": True}),
        wait_for_task,
    )
    assert cycled_created["status"] == "success"
    assert original_process.returncode is not None
    assert await server.is_running()
    assert server.process._process is not original_process


async def test_backup_list_prune_and_dry_run_routes(
    admin_auth_client, app_context, populated_server, wait_for_task
):
    name = populated_server.server_name

    # Create a real snapshot first
    await task_result(
        admin_auth_client,
        app_context,
        await admin_auth_client.post(f"/api/v1/server/{name}/backups", json={}),
        wait_for_task,
    )
    snapshots = (await admin_auth_client.get(f"/api/v1/server/{name}/backups")).json()
    backup_id = snapshots["backups"][0]["backup_id"]

    # POST /api/server/{name}/backups/{backup_id}/dry-run
    dry_run = await admin_auth_client.post(
        f"/api/v1/server/{name}/backups/{backup_id}/dry-run",
        json={"components": ["world"]},
    )
    assert dry_run.status_code == 202, dry_run.text
    dry_result = await task_result(
        admin_auth_client, app_context, dry_run, wait_for_task
    )
    assert dry_result["status"] == "success"

    # PUT /api/server/{name}/backups/prune
    pruned = await admin_auth_client.put(
        f"/api/v1/server/{name}/backups/prune",
        json={},
    )
    assert pruned.status_code == 202, pruned.text
    prune_result = await task_result(
        admin_auth_client, app_context, pruned, wait_for_task
    )
    assert prune_result["status"] in {"success", "skipped"}


async def test_delete_server_snapshot_route(admin_auth_client, real_bedrock_server):
    server_name = real_bedrock_server.server_name
    backup_dir = Path(real_bedrock_server.backups._directory())
    backup_dir.mkdir(parents=True, exist_ok=True)
    archive = backup_dir / "20261101T120000Z_deadbeef.bsmbackup"
    archive.write_bytes(b"backup-data")

    response = await admin_auth_client.delete(
        f"/api/v1/server/{server_name}/backups/{archive.name}"
    )
    assert response.status_code == 200, response.text
    assert not archive.exists()
    assert f"Deleted backup '{archive.name}'." in response.json()["message"]
