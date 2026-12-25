from pathlib import Path


async def test_server_status_and_listing_follow_real_process(
    auth_client, real_bedrock_server
):
    base = f"/api/server/{real_bedrock_server.server_name}"
    assert (await auth_client.get(base + "/validate")).status_code == 200
    assert (await auth_client.get(base + "/status")).json()["is_running"] is False
    await real_bedrock_server.start()
    assert (await auth_client.get(base + "/status")).json()["is_running"] is True
    response = await auth_client.get("/api/servers")
    assert response.status_code == 200
    assert response.json()["servers"][0]["name"] == real_bedrock_server.server_name
    await real_bedrock_server.stop()
    assert (await auth_client.get(base + "/status")).json()["is_running"] is False


async def test_player_endpoints_use_persistent_database(
    admin_auth_client, app_context, real_bedrock_server
):
    response = await admin_auth_client.post(
        "/api/players/add", json={"players": [{"name": "Steve", "xuid": "1234"}]}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["applied"] == ["1234"]
    assert response.json()["skipped"] == []

    # Update player gamertag and XUID via PUT /api/players/{xuid}
    update_resp = await admin_auth_client.put(
        "/api/players/1234",
        json={"name": "SteveUpdated", "xuid": "2535412345678901"},
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["player"] == {
        "name": "SteveUpdated",
        "xuid": "2535412345678901",
    }

    # Invalid non-uint64 XUID is rejected with 422
    bad_xuid_resp = await admin_auth_client.put(
        "/api/players/2535412345678901",
        json={"name": "SteveUpdated", "xuid": "not-a-number"},
    )
    assert bad_xuid_resp.status_code == 422

    Path(real_bedrock_server.paths.server_log_path).write_text(
        "[INFO] Player connected: Alex, xuid: 5678\n"
    )
    assert (await admin_auth_client.put("/api/players/scan")).status_code == 200
    await app_context.reload()
    response = await admin_auth_client.get("/api/players/get")
    assert response.status_code == 200
    assert {player["name"] for player in response.json()["players"]} == {
        "SteveUpdated",
        "Alex",
    }

    # Remove player via DELETE /api/players/remove
    del_resp = await admin_auth_client.request(
        "DELETE",
        "/api/players/remove",
        json={"players": ["5678", "missing-xuid"]},
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["status"] == "partial"
    assert del_resp.json()["applied"] == ["5678"]
    assert del_resp.json()["skipped"] == ["missing-xuid"]

    after_del = await admin_auth_client.get("/api/players/get")
    assert {player["name"] for player in after_del.json()["players"]} == {
        "SteveUpdated"
    }


async def test_system_info_and_real_custom_themes(
    request_client, app_context, tmp_path
):
    await app_context.settings.set("general.timezone", "America/Los_Angeles")
    async with request_client() as unauth_client:
        response = await unauth_client.get("/api/info")
        assert response.json()["timezone"] == "America/Los_Angeles"
        assert response.status_code == 200
        assert response.json()["app_version"]
        themes = tmp_path / "themes"
        themes.mkdir()
        (themes / "integration.css").write_text("body {}")
        await app_context.settings.set("paths.themes", str(themes))
        response = await unauth_client.get("/api/info/themes")
        assert response.status_code == 200
        assert response.json()["themes"][0] == "default"
        assert "integration" in response.json()["themes"]


async def test_information_endpoints_enforce_roles(request_client, test_user):
    async with request_client() as unauthenticated:
        assert (await unauthenticated.get("/api/servers")).status_code == 401
    async with request_client(test_user) as authenticated:
        assert (
            await authenticated.post(
                "/api/players/add",
                json={"players": [{"name": "Steve", "xuid": "1234"}]},
            )
        ).status_code == 403


async def test_unknown_server_validation(request_client, test_user):
    async with request_client(test_user) as client:
        assert (await client.get("/api/server/missing/validate")).status_code == 404
