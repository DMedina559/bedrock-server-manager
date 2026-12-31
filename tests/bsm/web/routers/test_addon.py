import shutil
from pathlib import Path

import pytest


async def test_http_addon_install_and_activation(
    admin_auth_client,
    app_context,
    populated_server,
    valid_behavior_pack_zip,
    wait_for_task,
):
    content = Path(app_context.settings.get("paths.content")) / "addons"
    content.mkdir(parents=True, exist_ok=True)
    archive = content / "integration.mcpack"
    shutil.copyfile(valid_behavior_pack_zip, archive)
    available = await admin_auth_client.get("/api/v1/content/addons")
    assert available.status_code == 200
    assert archive.name in available.json()["files"]
    base = f"/api/v1/server/{populated_server.server_name}"
    response = await admin_auth_client.post(
        base + "/addon/install", json={"files": [archive.name]}
    )
    assert response.status_code == 202
    task = await wait_for_task(app_context, response.json()["task_id"])
    assert task.result["status"] == "success"
    assert task.result["applied"] == [archive.name]
    response = await admin_auth_client.get(base + "/addons")
    assert response.status_code == 200
    addon = next(
        pack
        for pack in response.json()["addons"]["behavior_packs"]
        if pack["name"] == "Valid BP Zip"
    )
    payload = {"addons": [{"pack_uuid": addon["uuid"], "pack_type": "behavior"}]}
    for action, expected in [("disable", "INACTIVE"), ("enable", "ACTIVE")]:
        response = await admin_auth_client.post(base + "/addon/" + action, json=payload)
        assert response.status_code == 202
        action_task = await wait_for_task(app_context, response.json()["task_id"])
        assert action_task.result["status"] == "success"
        assert action_task.result["applied"] == [addon["uuid"]]
        packs = (await admin_auth_client.get(base + "/addons")).json()["addons"][
            "behavior_packs"
        ]
        assert (
            next(pack for pack in packs if pack["uuid"] == addon["uuid"])["status"]
            == expected
        )

    uninstall_response = await admin_auth_client.request(
        "DELETE", base + "/addon/uninstall", json=payload
    )
    assert uninstall_response.status_code == 202
    uninstall_task = await wait_for_task(
        app_context, uninstall_response.json()["task_id"]
    )
    assert uninstall_task.result["status"] == "success"
    assert uninstall_task.result["applied"] == [addon["uuid"]]


@pytest.mark.parametrize(
    ("filename", "expected_status"),
    [("../outside.mcpack", 400), ("missing.mcpack", 404)],
)
async def test_http_addon_rejects_unavailable_archive(
    admin_auth_client, populated_server, filename, expected_status
):
    response = await admin_auth_client.post(
        f"/api/v1/server/{populated_server.server_name}/addon/install",
        json={"files": [filename]},
    )
    assert response.status_code == expected_status


async def test_addon_mutations_require_admin(auth_client, populated_server):
    response = await auth_client.post(
        f"/api/v1/server/{populated_server.server_name}/addon/install",
        json={"files": ["integration.mcpack"]},
    )
    assert response.status_code == 403


async def test_addon_listing_requires_authentication(unauth_client):
    assert (await unauth_client.get("/api/v1/content/addons")).status_code == 401
