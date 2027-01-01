import json
from pathlib import Path


async def test_permission_update_round_trip(admin_auth_client, real_bedrock_server):
    base = f"/api/v1/server/{real_bedrock_server.server_name}/permissions"
    players = [
        {"xuid": "123", "name": "Player1", "permission": "operator"},
        {"xuid": "456", "name": "Player2", "permission": "visitor"},
    ]
    response = await admin_auth_client.post(base + "/set", json={"players": players})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert body["applied"] == ["123", "456"]
    assert body["skipped"] == []

    entries = (await admin_auth_client.get(base + "/get")).json()["permissions"]
    assert {p["xuid"]: p["permission_level"] for p in entries} == {
        "123": "operator",
        "456": "visitor",
    }
    disk = json.loads(
        (Path(real_bedrock_server.paths.server_dir) / "permissions.json").read_text()
    )
    assert {p["xuid"]: p["permission"] for p in disk} == {
        "123": "operator",
        "456": "visitor",
    }


async def test_invalid_permission_preserves_disk(
    admin_auth_client, real_bedrock_server
):
    path = Path(real_bedrock_server.paths.server_dir) / "permissions.json"
    original = path.read_bytes()
    for payload in (
        {"players": [{"xuid": "123", "name": "Player1", "permission": "invalid"}]},
        {"players": [{"xuid": "123", "name": "Player1", "permission": 1}]},
        {"players": [{"xuid": "123", "name": "Player1", "permission": None}]},
        {"players": []},
        {
            "players": [
                {"xuid": "123", "permission": "operator"},
                {"xuid": "123", "permission": "member"},
            ]
        },
    ):
        response = await admin_auth_client.post(
            f"/api/v1/server/{real_bedrock_server.server_name}/permissions/set",
            json=payload,
        )
        assert response.status_code == 422
        assert path.read_bytes() == original


async def test_permission_changes_require_moderator(
    unauth_client, auth_client, real_bedrock_server
):
    payload = {
        "players": [{"xuid": "123", "name": "Player1", "permission": "operator"}]
    }
    for client, expected in ((unauth_client, 401), (auth_client, 403)):
        response = await client.post(
            f"/api/v1/server/{real_bedrock_server.server_name}/permissions/set",
            json=payload,
        )
        assert response.status_code == expected


async def test_missing_permissions_file_returns_empty_permissions(
    admin_auth_client, real_bedrock_server
):
    (Path(real_bedrock_server.paths.server_dir) / "permissions.json").unlink()
    response = await admin_auth_client.get(
        f"/api/v1/server/{real_bedrock_server.server_name}/permissions/get"
    )
    assert response.status_code == 200
    assert response.json()["permissions"] == []
