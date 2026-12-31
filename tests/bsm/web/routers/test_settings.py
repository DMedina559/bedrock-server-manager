async def test_global_settings_round_trip_validation_and_roles(
    unauth_client, auth_client, admin_auth_client, app_context
):
    assert (await unauth_client.get("/api/v1/settings/get")).status_code == 401
    assert (await auth_client.get("/api/v1/settings/get")).status_code == 403

    response = await admin_auth_client.post(
        "/api/v1/settings/set", json={"key": "retention.downloads", "value": 7}
    )
    assert response.status_code == 200
    assert app_context.settings.get("retention.downloads") == 7
    assert (await admin_auth_client.get("/api/v1/settings/get")).json()["settings"][
        "retention"
    ]["downloads"] == 7
    assert (await admin_auth_client.put("/api/v1/settings/reload")).status_code == 200
    assert app_context.settings.get("retention.downloads") == 7

    for payload, expected_status in (
        ({"key": "retention.downloads", "value": -1}, 400),
        ({"key": "retention.downloads", "value": "invalid"}, 400),
        ({"key": "", "value": 1}, 422),
    ):
        response = await admin_auth_client.post("/api/v1/settings/set", json=payload)
        assert response.status_code == expected_status
        assert app_context.settings.get("retention.downloads") == 7
    await app_context.settings.reload()
    assert app_context.settings.get("retention.downloads") == 7


async def test_http_settings_keep_scope_boundaries(
    admin_auth_client, auth_client, app_context, real_bedrock_server
):
    await app_context.settings.set("custom.scope_audit", {"public": "global-field"})
    await app_context.settings.set(
        "plugin_settings.private_scope", {"own": "plugin-table-field"}
    )
    await app_context.server_service.update_setting(
        real_bedrock_server.server_name,
        "custom.scope_audit",
        {"public": "server-field"},
    )
    issued = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Settings reader", "permissions": ["settings:read"]},
    )
    assert issued.status_code == 201, issued.text
    response = await admin_auth_client.get(
        "/api/v1/settings/get",
        headers={"Authorization": "Bearer " + issued.json()["token"]},
    )
    values = response.json()["settings"]
    assert (
        "jwt_secret_key" not in values["web"]
        and "jwt_key_initialized" not in values["web"]
    )
    assert "plugin_settings" not in values
    assert values["custom"]["scope_audit"]["public"] == "global-field"
    server = await auth_client.get(
        f"/api/v1/server/{real_bedrock_server.server_name}/settings/get"
    )
    assert (
        server.json()["settings"]["custom"]["scope_audit"]["public"] == "server-field"
    )
    for key, value in [
        ("web.jwt_secret_key", "replacement"),
        ("web.jwt_key_initialized", False),
        ("web", {"jwt_secret_key": "replacement"}),
        ("plugin_settings.private_scope", {}),
        ("private_scope.own", "replacement"),
    ]:
        bad = await admin_auth_client.post(
            "/api/v1/settings/set", json={"key": key, "value": value}
        )
        assert bad.status_code in (400, 403), (key, bad.text)
    await app_context.settings.set("web", {"host": "127.0.0.1"})
    assert app_context.settings.get("web.jwt_key_initialized") is True
