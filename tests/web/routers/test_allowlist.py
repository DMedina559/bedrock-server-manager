import json
from pathlib import Path

import pytest


async def test_allowlist_round_trip_persists_players(
    admin_auth_client, real_bedrock_server
):
    base = f"/api/v1/server/{real_bedrock_server.server_name}/allowlist"
    response = await admin_auth_client.post(
        base + "/add",
        json={
            "players": [
                {"name": "Steve", "ignoresPlayerLimit": True},
                {"name": "Alex", "ignoresPlayerLimit": True, "xuid": "25354"},
            ]
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert body["applied"] == ["Steve", "Alex"]
    assert body["skipped"] == []

    response = await admin_auth_client.get(base + "/get")
    assert response.status_code == 200
    assert {p["name"] for p in response.json()["players"]} >= {"Steve", "Alex"}
    disk = json.loads(
        (Path(real_bedrock_server.paths.server_dir) / "allowlist.json").read_text()
    )
    assert all(p["ignoresPlayerLimit"] for p in disk if p["name"] in {"Steve", "Alex"})

    # Updating an existing player's fields applies; identical entry is skipped.
    update_response = await admin_auth_client.post(
        base + "/add",
        json={
            "players": [
                {"name": "Steve", "ignoresPlayerLimit": False, "xuid": "99999"},
                {"name": "Alex", "ignoresPlayerLimit": True, "xuid": "25354"},
            ]
        },
    )
    assert update_response.status_code == 200
    update_body = update_response.json()
    assert update_body["status"] == "partial"
    assert update_body["applied"] == ["Steve"]
    assert update_body["skipped"] == ["Alex"]
    updated_disk = {
        p["name"]: p
        for p in json.loads(
            (Path(real_bedrock_server.paths.server_dir) / "allowlist.json").read_text()
        )
    }
    assert updated_disk["Steve"]["ignoresPlayerLimit"] is False
    assert updated_disk["Steve"]["xuid"] == "99999"

    response = await admin_auth_client.request(
        "DELETE", base + "/remove", json={"players": ["Steve", "Missing"]}
    )
    assert response.status_code == 200
    remove_body = response.json()
    assert remove_body["status"] == "partial"
    assert remove_body["applied"] == ["Steve"]
    assert remove_body["skipped"] == ["Missing"]
    assert "Steve" not in {
        p["name"]
        for p in (await admin_auth_client.get(base + "/get")).json()["players"]
    }
    assert "Steve" not in {
        p["name"] for p in await real_bedrock_server.allowlist.get_allowlist()
    }


@pytest.mark.parametrize(
    "method,suffix,payload",
    [
        ("POST", "/add", {"players": [{"name": "Steve"}]}),
        ("GET", "/get", None),
        ("DELETE", "/remove", {"players": ["Steve"]}),
    ],
)
async def test_allowlist_requires_authentication(
    unauth_client, real_bedrock_server, method, suffix, payload
):
    response = await unauth_client.request(
        method,
        f"/api/v1/server/{real_bedrock_server.server_name}/allowlist{suffix}",
        **({"json": payload} if payload else {}),
    )
    assert response.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        {"players": "invalid"},
        {"players": []},
        {"players": [{"name": "Steve"}, {"name": "steve"}]},
    ],
)
async def test_allowlist_invalid_input_preserves_file(
    admin_auth_client, real_bedrock_server, payload
):
    path = Path(real_bedrock_server.paths.server_dir) / "allowlist.json"
    original = path.read_bytes()
    response = await admin_auth_client.post(
        f"/api/v1/server/{real_bedrock_server.server_name}/allowlist/add",
        json=payload,
    )
    assert response.status_code == 422
    assert path.read_bytes() == original


async def test_allowlist_corrupt_file_returns_safe_error(
    admin_auth_client, real_bedrock_server
):
    path = Path(real_bedrock_server.paths.server_dir) / "allowlist.json"
    path.write_text("private broken JSON")
    response = await admin_auth_client.get(
        f"/api/v1/server/{real_bedrock_server.server_name}/allowlist/get"
    )
    assert response.status_code == 500
    assert "private broken JSON" not in response.text
