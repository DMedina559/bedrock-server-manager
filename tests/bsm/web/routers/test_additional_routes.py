"""HTTP integration tests for previously uncovered routes across install, plugin, server_actions, and backup_restore."""

from tests.bsm.web.helpers import task_result


async def test_prune_downloads_route_and_auth(
    admin_auth_client, auth_client, unauth_client, app_context, tmp_path
):
    downloads_dir = tmp_path / "downloads"
    stable_dir = downloads_dir / "stable"
    stable_dir.mkdir(parents=True)
    await app_context.settings.set("paths.downloads", str(downloads_dir))

    payload = {"directory": "stable", "keep": 2}
    assert (
        await unauth_client.put("/api/v1/downloads/prune", json=payload)
    ).status_code == 401
    assert (
        await auth_client.put("/api/v1/downloads/prune", json=payload)
    ).status_code == 403

    res = await admin_auth_client.put("/api/v1/downloads/prune", json=payload)
    assert res.status_code == 200, res.text
    assert res.json()["status"] in {"success", "skipped"}


async def test_plugin_pages_route_and_auth(admin_auth_client, unauth_client):
    assert (await unauth_client.get("/api/v1/plugins/pages")).status_code == 401
    res = await admin_auth_client.get("/api/v1/plugins/pages")
    assert res.status_code == 200, res.text
    assert isinstance(res.json(), dict)


async def test_server_process_info_route_and_auth(
    admin_auth_client, auth_client, unauth_client, real_bedrock_server
):
    name = real_bedrock_server.server_name
    assert (
        await unauth_client.get(f"/api/v1/server/{name}/process_info")
    ).status_code == 401
    user_res = await auth_client.get(f"/api/v1/server/{name}/process_info")
    assert user_res.status_code == 200, user_res.text

    res = await admin_auth_client.get(f"/api/v1/server/{name}/process_info")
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


async def test_token_revoke_all_and_admin_user_token_routes(
    admin_auth_client, auth_client, unauth_client, app_context, test_user
):
    from tests.bsm.web.helpers import expire_recent_auth, issue_token

    tok1 = await issue_token(
        auth_client, {"name": "Tok1", "permissions": ["account:read"]}
    )
    tok2 = await issue_token(
        auth_client, {"name": "Tok2", "permissions": ["account:read"]}
    )

    tok1_id = tok1["credential"]["id"]
    tok2_id = tok2["credential"]["id"]

    # Non-admin denied admin user token endpoints
    assert (
        await auth_client.get(f"/api/v1/access/users/{test_user.id}/tokens")
    ).status_code == 403

    # Admin lists and revokes one token for test_user
    listed = await admin_auth_client.get(f"/api/v1/access/users/{test_user.id}/tokens")
    assert listed.status_code == 200, listed.text
    ids = {item["id"] for item in listed.json()}
    assert {tok1_id, tok2_id} <= ids

    revoked_one = await admin_auth_client.delete(
        f"/api/v1/access/users/{test_user.id}/tokens/{tok1_id}"
    )
    assert revoked_one.status_code == 200, revoked_one.text
    assert (
        await unauth_client.get(
            "/api/v1/account", headers={"Authorization": f"Bearer {tok1['token']}"}
        )
    ).status_code == 401

    # POST /api/account/tokens/revoke-all requires recent interactive auth
    await expire_recent_auth(app_context)
    assert (
        await auth_client.post("/api/v1/account/tokens/revoke-all")
    ).status_code == 403
    assert (
        await auth_client.post(
            "/api/v1/account/security/verify", json={"password": "testpassword"}
        )
    ).status_code == 200
    revoked_all = await auth_client.post("/api/v1/account/tokens/revoke-all")
    assert revoked_all.status_code == 200, revoked_all.text
    assert (
        await unauth_client.get(
            "/api/v1/account", headers={"Authorization": f"Bearer {tok2['token']}"}
        )
    ).status_code == 401


async def test_session_rename_bulk_revoke_and_admin_security_routes(
    admin_auth_client, auth_client, unauth_client, test_user, test_admin_user
):
    from tests.bsm.web.helpers import enroll_totp, login

    # Create a second login session for test_user
    second = await login(unauth_client, username=test_user.username)
    assert second.status_code == 200
    second_bearer = {"Authorization": f"Bearer {second.json()['access_token']}"}
    sessions = (await auth_client.get("/api/v1/account/sessions")).json()
    assert len(sessions) >= 2
    current_id = (await auth_client.get("/api/v1/account")).json()["session_id"]

    # PATCH /api/account/sessions/{session_id}
    renamed = await auth_client.patch(
        f"/api/v1/account/sessions/{current_id}", json={"name": "Workstation"}
    )
    assert renamed.status_code == 200, renamed.text
    refreshed = (await auth_client.get("/api/v1/account/sessions")).json()
    assert next(s for s in refreshed if s["id"] == current_id)["name"] == "Workstation"

    # POST /api/account/sessions/revoke (mode="others") revokes other session, keeps current
    revoked_others = await auth_client.post(
        "/api/v1/account/sessions/revoke", json={"mode": "others"}
    )
    assert revoked_others.status_code == 200, revoked_others.text
    assert (await auth_client.get("/api/v1/account")).status_code == 200
    assert (
        await unauth_client.get("/api/v1/account", headers=second_bearer)
    ).status_code == 401

    # Create another session and let admin revoke it via DELETE /api/access/users/{uid}/sessions/{sid}
    third = await login(unauth_client, username=test_user.username)
    assert third.status_code == 200
    third_bearer = {"Authorization": f"Bearer {third.json()['access_token']}"}
    third_id = (
        await unauth_client.get("/api/v1/account", headers=third_bearer)
    ).json()["session_id"]
    assert (
        await auth_client.delete(
            f"/api/v1/access/users/{test_user.id}/sessions/{third_id}"
        )
    ).status_code == 403
    admin_rev = await admin_auth_client.delete(
        f"/api/v1/access/users/{test_user.id}/sessions/{third_id}"
    )
    assert admin_rev.status_code == 200, admin_rev.text
    assert (
        await unauth_client.get("/api/v1/account", headers=third_bearer)
    ).status_code == 401

    # GET /api/access/users/{uid}/passkeys
    assert (
        await auth_client.get(f"/api/v1/access/users/{test_user.id}/passkeys")
    ).status_code == 403
    pks = await admin_auth_client.get(f"/api/v1/access/users/{test_user.id}/passkeys")
    assert pks.status_code == 200 and pks.json() == []

    # DELETE /api/access/users/{uid}/mfa rejects self-reset (403) and resets another user's MFA
    assert (
        await admin_auth_client.delete(f"/api/v1/access/users/{test_admin_user.id}/mfa")
    ).status_code == 403
    await enroll_totp(auth_client)
    reset_mfa = await admin_auth_client.delete(
        f"/api/v1/access/users/{test_user.id}/mfa"
    )
    assert reset_mfa.status_code == 200, reset_mfa.text
    assert (await auth_client.get("/api/v1/account")).status_code == 401
