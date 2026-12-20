import pytest
from httpx2 import AsyncClient


async def test_ban_round_trip_persists_database(
    admin_auth_client, real_bedrock_server, app_context
):
    base = f"/api/server/{real_bedrock_server.server_name}/bans"
    response = await admin_auth_client.post(
        base + "/add",
        json={"player_name": "BadPlayer", "xuid": "12345", "reason": "Testing"},
    )
    assert response.status_code == 200
    bans = (await admin_auth_client.get(base + "/get")).json()["bans"]
    assert any(ban["xuid"] == "12345" and ban["reason"] == "Testing" for ban in bans)
    await app_context.reload()
    assert any(
        ban["xuid"] == "12345"
        for ban in (await admin_auth_client.get(base + "/get")).json()["bans"]
    )
    response = await admin_auth_client.request(
        "DELETE", base + "/remove", json={"xuid": "12345"}
    )
    assert response.status_code == 200
    assert not (await admin_auth_client.get(base + "/get")).json()["bans"]


@pytest.mark.parametrize("authenticated,expected", [(False, 401), (True, 403)])
async def test_bans_require_admin(
    unauth_client, auth_client, real_bedrock_server, authenticated, expected
):
    client = auth_client if authenticated else unauth_client
    assert (
        await client.get(f"/api/server/{real_bedrock_server.server_name}/bans/get")
    ).status_code == expected


@pytest.mark.parametrize("scoped", [False, True])
async def test_integration_token_bans_permissions_and_isolation(
    admin_auth_client, real_bedrock_server, app_context, scoped
):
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

    issue_resp = await admin_auth_client.post("/api/account/tokens", json=payload)
    assert issue_resp.status_code == 201, issue_resp.text
    token = issue_resp.json()["token"]

    base = f"/api/server/{real_bedrock_server.server_name}/bans"
    async with AsyncClient(
        transport=admin_auth_client._transport,
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {token}"},
    ) as token_client:
        # Permitted server reads successfully
        res = await token_client.get(base + "/get")
        assert res.status_code == 200

        # Adding a ban without bans:manage is forbidden
        add_res = await token_client.post(
            base + "/add",
            json={"player_name": "BadPlayer", "xuid": "99999", "reason": "Testing"},
        )
        assert add_res.status_code == 403

        # Removing a ban without bans:manage is forbidden
        del_res = await token_client.request(
            "DELETE",
            base + "/remove",
            json={"xuid": "99999"},
        )
        assert del_res.status_code == 403

        if scoped:
            # Addressing another server is denied without disclosing its ban list
            cross_res = await token_client.get(
                "/api/server/other_inaccessible_server/bans/get"
            )
            assert cross_res.status_code == 403


async def test_invalid_ban_does_not_write_database(
    admin_auth_client, real_bedrock_server
):
    base = f"/api/server/{real_bedrock_server.server_name}/bans"
    response = await admin_auth_client.post(
        base + "/add", json={"player_name": "BadPlayer", "xuid": ""}
    )
    assert response.status_code == 422
    assert not (await admin_auth_client.get(base + "/get")).json()["bans"]
