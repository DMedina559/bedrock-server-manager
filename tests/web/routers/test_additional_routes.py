"""HTTP integration tests for previously uncovered routes across install, plugin, server_actions, and backup_restore."""

from tests.web.helpers import task_result


async def test_prune_downloads_route_and_auth(
    admin_auth_client, auth_client, unauth_client, app_context, tmp_path
):
    downloads_dir = tmp_path / "downloads"
    stable_dir = downloads_dir / "stable"
    stable_dir.mkdir(parents=True)
    await app_context.settings.set("paths.downloads", str(downloads_dir))

    payload = {"directory": "stable", "keep": 2}
    assert (
        await unauth_client.put("/api/downloads/prune", json=payload)
    ).status_code == 401
    assert (
        await auth_client.put("/api/downloads/prune", json=payload)
    ).status_code == 403

    res = await admin_auth_client.put("/api/downloads/prune", json=payload)
    assert res.status_code == 200, res.text
    assert res.json()["status"] in {"success", "skipped"}


async def test_plugin_pages_route_and_auth(admin_auth_client, unauth_client):
    assert (await unauth_client.get("/api/plugins/pages")).status_code == 401
    res = await admin_auth_client.get("/api/plugins/pages")
    assert res.status_code == 200, res.text
    assert isinstance(res.json(), dict)


async def test_server_process_info_route_and_auth(
    admin_auth_client, auth_client, unauth_client, real_bedrock_server
):
    name = real_bedrock_server.server_name
    assert (
        await unauth_client.get(f"/api/server/{name}/process_info")
    ).status_code == 401
    user_res = await auth_client.get(f"/api/server/{name}/process_info")
    assert user_res.status_code == 200, user_res.text

    res = await admin_auth_client.get(f"/api/server/{name}/process_info")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "success"
    assert body["process_info"] is None


async def test_backup_list_prune_and_dry_run_routes(
    admin_auth_client, app_context, populated_server, wait_for_task
):
    name = populated_server.server_name

    # Create a real snapshot first
    await task_result(
        admin_auth_client,
        app_context,
        await admin_auth_client.post(f"/api/server/{name}/backups", json={}),
        wait_for_task,
    )
    snapshots = (await admin_auth_client.get(f"/api/server/{name}/backups")).json()
    backup_id = snapshots["backups"][0]["backup_id"]

    # POST /api/server/{name}/backups/{backup_id}/dry-run
    dry_run = await admin_auth_client.post(
        f"/api/server/{name}/backups/{backup_id}/dry-run",
        json={"components": ["world"]},
    )
    assert dry_run.status_code == 202, dry_run.text
    dry_result = await task_result(
        admin_auth_client, app_context, dry_run, wait_for_task
    )
    assert dry_result["status"] == "success"

    # PUT /api/server/{name}/backups/prune
    pruned = await admin_auth_client.put(
        f"/api/server/{name}/backups/prune",
        json={},
    )
    assert pruned.status_code == 202, pruned.text
    prune_result = await task_result(
        admin_auth_client, app_context, pruned, wait_for_task
    )
    assert prune_result["status"] in {"success", "skipped"}
