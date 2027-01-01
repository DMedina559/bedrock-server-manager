from pathlib import Path


async def test_server_status_and_listing_follow_real_process(
    auth_client, real_bedrock_server
):
    base = f"/api/v1/server/{real_bedrock_server.server_name}"
    assert (await auth_client.get(base + "/validate")).status_code == 200
    assert (await auth_client.get(base + "/status")).json()["is_running"] is False
    await real_bedrock_server.start()
    assert (await auth_client.get(base + "/status")).json()["is_running"] is True
    response = await auth_client.get("/api/v1/servers")
    assert response.status_code == 200
    assert response.json()["servers"][0]["name"] == real_bedrock_server.server_name
    await real_bedrock_server.stop()
    assert (await auth_client.get(base + "/status")).json()["is_running"] is False


async def test_player_endpoints_use_persistent_database(
    admin_auth_client, app_context, real_bedrock_server, test_user
):
    response = await admin_auth_client.post(
        "/api/v1/players/add",
        json={
            "players": [
                {
                    "name": "Steve",
                    "xuid": "1234",
                    "alias": "Stevie",
                    "notes": "Admin note",
                },
                {"name": "PendingFriend", "alias": "Pat"},
            ]
        },
    )
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["applied"] == ["1234", "PendingFriend"]
    assert response.json()["skipped"] == []

    listed = (await admin_auth_client.get("/api/v1/players/get")).json()["players"]
    steve = next(p for p in listed if p["name"] == "Steve")
    assert steve["alias"] == "Stevie"
    assert steve["notes"] == "Admin note"
    assert steve["custom"] == {}

    # Update player gamertag, XUID, alias, and notes via PUT /api/players/{player_id}
    update_resp = await admin_auth_client.put(
        f"/api/v1/players/{steve['id']}",
        json={
            "name": "SteveUpdated",
            "xuid": "2535412345678901",
            "alias": "Steve2",
            "notes": "Updated note",
        },
    )
    assert update_resp.status_code == 200
    updated_player = update_resp.json()["player"]
    assert updated_player["id"] == steve["id"]
    assert updated_player["name"] == "SteveUpdated"
    assert updated_player["xuid"] == "2535412345678901"
    assert updated_player["alias"] == "Steve2"
    assert updated_player["notes"] == "Updated note"

    # Link BSM user via PUT /api/players/{player_id}/user
    link_resp = await admin_auth_client.put(
        f"/api/v1/players/{steve['id']}/user",
        json={"user_id": test_user.id},
    )
    assert link_resp.status_code == 200
    assert link_resp.json()["player"]["user_id"] == test_user.id
    assert link_resp.json()["player"]["linked_username"] == test_user.username

    # Custom JSON endpoints
    custom_put = await admin_auth_client.put(
        f"/api/v1/players/{steve['id']}/custom",
        json={"key": "demo.points", "value": 42},
    )
    assert custom_put.status_code == 200
    assert custom_put.json()["custom"] == {"demo": {"points": 42}}
    custom_get = await admin_auth_client.get(
        f"/api/v1/players/{steve['id']}/custom/demo.points"
    )
    assert custom_get.status_code == 200
    assert custom_get.json()["found"] is True
    assert custom_get.json()["value"] == 42
    custom_del = await admin_auth_client.delete(
        f"/api/v1/players/{steve['id']}/custom/demo.points"
    )
    assert custom_del.status_code == 200
    assert custom_del.json()["deleted"] is True

    # Invalid non-uint64 XUID is rejected with 422
    bad_xuid_resp = await admin_auth_client.put(
        f"/api/v1/players/{steve['id']}",
        json={"name": "SteveUpdated", "xuid": "not-a-number"},
    )
    assert bad_xuid_resp.status_code == 422

    Path(real_bedrock_server.paths.server_log_path).write_text(
        "[INFO] Player connected: Alex, xuid: 5678\n"
    )
    assert (await admin_auth_client.put("/api/v1/players/scan")).status_code == 200
    await app_context.reload()
    response = await admin_auth_client.get("/api/v1/players/get")
    assert response.status_code == 200
    all_players = response.json()["players"]
    assert {player["name"] for player in all_players} == {
        "SteveUpdated",
        "PendingFriend",
        "Alex",
    }
    alex = next(p for p in all_players if p["name"] == "Alex")

    # Remove player via DELETE /api/players/remove
    del_resp = await admin_auth_client.request(
        "DELETE",
        "/api/v1/players/remove",
        json={"player_ids": [alex["id"], 999999]},
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["status"] == "partial"
    assert del_resp.json()["applied"] == [str(alex["id"])]
    assert del_resp.json()["skipped"] == ["999999"]

    after_del = await admin_auth_client.get("/api/v1/players/get")
    assert {player["name"] for player in after_del.json()["players"]} == {
        "SteveUpdated",
        "PendingFriend",
    }


async def test_system_info_and_real_custom_themes(
    request_client, app_context, tmp_path
):
    await app_context.settings.set("general.timezone", "America/Los_Angeles")
    async with request_client() as unauth_client:
        response = await unauth_client.get("/api/v1/info")
        assert response.json()["timezone"] == "America/Los_Angeles"
        assert response.status_code == 200
        assert response.json()["app_version"]
        themes = tmp_path / "themes"
        themes.mkdir()
        (themes / "integration.css").write_text("body {}")
        await app_context.settings.set("paths.themes", str(themes))
        response = await unauth_client.get("/api/v1/themes")
        assert response.status_code == 200
        assert response.json()["themes"][0] == "default"
        assert "integration" in response.json()["themes"]


async def test_information_endpoints_enforce_roles(request_client, test_user):
    async with request_client() as unauthenticated:
        assert (await unauthenticated.get("/api/v1/servers")).status_code == 401
    async with request_client(test_user) as authenticated:
        assert (
            await authenticated.post(
                "/api/v1/players/add",
                json={"players": [{"name": "Steve", "xuid": "1234"}]},
            )
        ).status_code == 403


async def test_unknown_server_validation(request_client, test_user):
    async with request_client(test_user) as client:
        assert (await client.get("/api/v1/server/missing/validate")).status_code == 404


async def test_player_metadata_rbac_and_allowlist_alias_privacy(
    request_client,
    admin_auth_client,
    app_context,
    real_bedrock_server,
    test_user,
    db_session,
    password_hashes,
):
    from bedrock_server_manager.db.models import User as UserModel

    mod = UserModel(
        username="mod_tester",
        hashed_password=password_hashes["user"],
        role="moderator",
        is_active=True,
    )
    db_session.add(mod)
    await db_session.commit()
    await app_context.reload()
    await admin_auth_client.post(
        "/api/v1/players/add",
        json={
            "players": [
                {
                    "name": "PrivatePlayer",
                    "xuid": "2535400000000111",
                    "alias": "Taylor",
                    "notes": "Sensitive internal note",
                }
            ]
        },
    )
    player_id = (await admin_auth_client.get("/api/v1/players/get")).json()["players"][
        0
    ]["id"]
    await admin_auth_client.post(
        f"/api/v1/server/{real_bedrock_server.server_name}/allowlist/add",
        json={"players": [{"name": "PrivatePlayer", "xuid": "2535400000000111"}]},
    )

    # Moderators cannot link BSM users to players (requires users:manage)
    async with request_client(mod) as mod_client:
        assert (
            await mod_client.put(
                f"/api/v1/players/{player_id}/user", json={"user_id": test_user.id}
            )
        ).status_code == 403

        # Allowlist GET includes alias only, never notes/user_id/custom
        allowlist_resp = await mod_client.get(
            f"/api/v1/server/{real_bedrock_server.server_name}/allowlist/get"
        )
        assert allowlist_resp.status_code == 200
        entry = allowlist_resp.json()["players"][0]
        assert entry["alias"] == "Taylor"
        assert "notes" not in entry
        assert "user_id" not in entry
        assert "custom" not in entry

    # Regular users see ServerSummary.players without alias or notes
    from bedrock_server_manager.state.models import RuntimePlayer

    app_context.state.runtime.update_server_runtime(
        real_bedrock_server.server_name,
        running=True,
        phase="RUNNING",
        generation="test-gen",
        players_online=1,
        players=[RuntimePlayer(name="PrivatePlayer", xuid="2535400000000111")],
    )
    async with request_client(test_user) as user_client:
        servers_resp = await user_client.get("/api/v1/servers")
        assert servers_resp.status_code == 200
        srv = servers_resp.json()["servers"][0]
        assert "last_player_activity_at" in srv
        assert srv["players"] == [{"name": "PrivatePlayer", "xuid": "2535400000000111"}]
        # Regular users cannot access player history
        assert (
            await user_client.get(f"/api/v1/players/{player_id}/history")
        ).status_code == 403

    # Moderators and admins can read player session history
    app_context.player_identity_writer.submit(
        "PrivatePlayer",
        "2535400000000111",
        server_name=real_bedrock_server.server_name,
        action="connected",
        reason="observed",
    )
    await app_context.player_identity_writer.flush()
    async with request_client(mod) as mod_client:
        hist_resp = await mod_client.get(
            f"/api/v1/players/{player_id}/history?limit=10"
        )
        assert hist_resp.status_code == 200
        hist = hist_resp.json()
        assert hist["player_id"] == player_id
        assert hist["total_sessions"] == 1
        assert hist["sessions"][0]["server_name"] == real_bedrock_server.server_name
        assert hist["sessions"][0]["is_active"] is True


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
