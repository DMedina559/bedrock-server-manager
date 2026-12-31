import shutil
from pathlib import Path
from unittest.mock import AsyncMock


async def test_http_world_import_export_and_reset(
    admin_auth_client,
    app_context,
    real_bedrock_server,
    valid_mcworld_zip,
    wait_for_task,
):
    content = Path(app_context.settings.get("paths.content")) / "worlds"
    content.mkdir(parents=True, exist_ok=True)
    destination = content / "integration.mcworld"
    shutil.copy2(valid_mcworld_zip, destination)
    base = f"/api/v1/server/{real_bedrock_server.server_name}/world"
    response = await admin_auth_client.post(
        base + "/install", json={"filename": destination.name}
    )
    assert response.status_code == 202
    await wait_for_task(app_context, response.json()["task_id"])
    world = (
        Path(real_bedrock_server.paths.server_dir)
        / "worlds"
        / await real_bedrock_server.get_world_name()
    )
    assert (world / "level.dat").is_file()
    response = await admin_auth_client.post(base + "/export")
    assert response.status_code == 202
    snapshot = await wait_for_task(app_context, response.json()["task_id"])
    assert Path(snapshot.result["export_file"]).is_file()
    response = await admin_auth_client.request("DELETE", base + "/reset")
    assert response.status_code == 202
    await wait_for_task(app_context, response.json()["task_id"])
    assert not world.exists()


async def test_world_import_rejects_unsafe_or_missing_content(
    admin_auth_client, real_bedrock_server
):
    for filename, expected_status in (
        ("../outside.mcworld", 400),
        ("/outside.mcworld", 400),
        ("missing.mcworld", 404),
    ):
        response = await admin_auth_client.post(
            f"/api/v1/server/{real_bedrock_server.server_name}/world/install",
            json={"filename": filename},
        )
        assert response.status_code == expected_status


async def test_world_changes_require_admin(auth_client, real_bedrock_server):
    assert (
        await auth_client.post(
            f"/api/v1/server/{real_bedrock_server.server_name}/world/export"
        )
    ).status_code == 403


async def test_world_icon_is_served_from_actual_world(
    admin_auth_client, populated_server
):
    world = (
        Path(populated_server.paths.server_dir)
        / "worlds"
        / await populated_server.get_world_name()
    )
    icon = world / "world_icon.jpeg"
    icon.write_bytes(b"integration icon")
    response = await admin_auth_client.get(
        f"/api/v1/server/{populated_server.server_name}/world/icon"
    )
    assert response.status_code == 200
    assert response.content == icon.read_bytes()


async def test_private_images_accept_bearer_credentials_and_prevent_caching(
    admin_auth_client, app_context, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from bedrock_server_manager.utils import server as server_utils
    from bedrock_server_manager.web.routers import addon

    issued = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Icons", "permissions": ["worlds:read", "addons:read"]},
    )
    assert issued.status_code == 201
    image = tmp_path / "icon.png"
    image.write_bytes(b"synthetic-image")
    monkeypatch.setattr(server_utils, "validate_server", AsyncMock(return_value=True))
    monkeypatch.setattr(
        app_context,
        "get_server",
        lambda *args, **kwargs: SimpleNamespace(
            worlds=SimpleNamespace(
                get_world_icon_filesystem_path=AsyncMock(return_value=str(image)),
                has_world_icon=AsyncMock(return_value=True),
            )
        ),
    )
    pack = SimpleNamespace(uuid="pack", icon=str(image))
    monkeypatch.setattr(
        addon.addon_api,
        "list_installed_addons",
        AsyncMock(
            return_value=SimpleNamespace(
                addons=SimpleNamespace(behavior_packs=[pack], resource_packs=[])
            )
        ),
    )
    headers = {"Authorization": f"Bearer {issued.json()['token']}"}
    for path in (
        "/api/v1/server/private/world/icon",
        "/api/v1/server/private/addon/icon?pack_type=behavior&uuid=pack",
    ):
        response = await admin_auth_client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        assert response.content == b"synthetic-image"
        assert "no-store" in response.headers["Cache-Control"]
