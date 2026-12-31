import pytest


async def test_ban_round_trip_persists_database(
    admin_auth_client, real_bedrock_server, app_context
):
    base = f"/api/v1/server/{real_bedrock_server.server_name}/bans"
    response = await admin_auth_client.post(
        base + "/add",
        json={
            "players": [
                {"name": "BadPlayer", "xuid": "12345", "reason": "Testing"},
                {"name": "OtherPlayer", "xuid": "67890", "reason": "Spam"},
            ]
        },
    )
    assert response.status_code == 200
    add_body = response.json()
    assert add_body["status"] == "success"
    assert add_body["applied"] == ["12345", "67890"]
    assert add_body["skipped"] == []

    bans = (await admin_auth_client.get(base + "/get")).json()["bans"]
    assert any(ban["xuid"] == "12345" and ban["reason"] == "Testing" for ban in bans)
    await app_context.reload()
    assert any(
        ban["xuid"] == "12345"
        for ban in (await admin_auth_client.get(base + "/get")).json()["bans"]
    )

    response = await admin_auth_client.request(
        "DELETE", base + "/remove", json={"players": ["12345", "missing"]}
    )
    assert response.status_code == 200
    rem_body = response.json()
    assert rem_body["status"] == "partial"
    assert rem_body["applied"] == ["12345"]
    assert rem_body["skipped"] == ["missing"]

    remaining = (await admin_auth_client.get(base + "/get")).json()["bans"]
    assert [ban["xuid"] for ban in remaining] == ["67890"]


@pytest.mark.parametrize("authenticated,expected", [(False, 401), (True, 403)])
async def test_bans_require_admin(
    unauth_client, auth_client, real_bedrock_server, authenticated, expected
):
    client = auth_client if authenticated else unauth_client
    assert (
        await client.get(f"/api/v1/server/{real_bedrock_server.server_name}/bans/get")
    ).status_code == expected


@pytest.mark.parametrize("scoped", [False, True])
async def test_integration_token_bans_permissions_and_isolation(
    admin_auth_client, unauth_client, real_bedrock_server, app_context, scoped
):
    from tests.bsm.web.helpers import issue_token

    payload: dict[str, object] = {
        "name": "Scoped Ban Reader" if scoped else "Bans Monitor",
        "permissions": ["servers:read", "bans:read"],
    }
    if scoped:
        server_id = await app_context.access_service.server_identity(
            real_bedrock_server.server_name
        )
        assert server_id is not None
        payload["server_ids"] = [server_id]

    token = (await issue_token(admin_auth_client, payload))["token"]
    headers = {"Authorization": f"Bearer {token}"}
    base = f"/api/v1/server/{real_bedrock_server.server_name}/bans"

    # Permitted server reads successfully
    res = await unauth_client.get(base + "/get", headers=headers)
    assert res.status_code == 200

    # Adding a ban without bans:manage is forbidden
    add_res = await unauth_client.post(
        base + "/add",
        json={"players": [{"name": "BadPlayer", "xuid": "99999", "reason": "Testing"}]},
        headers=headers,
    )
    assert add_res.status_code == 403

    # Removing a ban without bans:manage is forbidden
    del_res = await unauth_client.request(
        "DELETE",
        base + "/remove",
        json={"players": ["99999"]},
        headers=headers,
    )
    assert del_res.status_code == 403

    if scoped:
        # Addressing another server is denied without disclosing its ban list
        cross_res = await unauth_client.get(
            "/api/v1/server/other_inaccessible_server/bans/get",
            headers=headers,
        )
        assert cross_res.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        {"players": [{"name": "BadPlayer", "xuid": ""}]},
        {"players": []},
        {
            "players": [
                {"name": "P1", "xuid": "123"},
                {"name": "P2", "xuid": "123"},
            ]
        },
    ],
)
async def test_invalid_ban_does_not_write_database(
    admin_auth_client, real_bedrock_server, payload
):
    base = f"/api/v1/server/{real_bedrock_server.server_name}/bans"
    response = await admin_auth_client.post(base + "/add", json=payload)
    assert response.status_code == 422
    assert not (await admin_auth_client.get(base + "/get")).json()["bans"]
