"""Integration tests for /api/content upload, download, and delete endpoints."""

import io
import os
from pathlib import Path
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


async def test_content_upload_download_delete_lifecycle(admin_auth_client, app_context):
    world_zip = _zip_bytes({"level.dat": b"world-data"})
    addon_zip = _zip_bytes({"manifest.json": b"{}"})

    # Upload .mcworld -> worlds
    up_world = await admin_auth_client.post(
        "/api/v1/content/upload",
        files={"file": ("demo.mcworld", world_zip, "application/octet-stream")},
    )
    assert up_world.status_code == 200, up_world.text
    assert up_world.json()["category"] == "worlds"
    assert up_world.json()["filename"] == "demo.mcworld"

    # Upload .mcpack -> addons
    up_addon = await admin_auth_client.post(
        "/api/v1/content/upload",
        files={"file": ("pack.mcpack", addon_zip, "application/octet-stream")},
    )
    assert up_addon.status_code == 200, up_addon.text
    assert up_addon.json()["category"] == "addons"

    # Download both and verify Cache-Control: no-store
    dl = await admin_auth_client.get("/api/v1/content/worlds/demo.mcworld/download")
    assert dl.status_code == 200
    assert dl.headers.get("cache-control") == "no-store"
    assert dl.content == world_zip

    # Delete and verify 404 afterwards
    deleted = await admin_auth_client.delete("/api/v1/content/worlds/demo.mcworld")
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "success"
    assert (
        await admin_auth_client.get("/api/v1/content/worlds/demo.mcworld/download")
    ).status_code == 404


async def test_content_upload_rejects_invalid_inputs(admin_auth_client):
    cases = (
        ("evil.exe", b"not-allowed"),
        ("bad$name.mcworld", _zip_bytes({"a": b"1"})),
        (".hidden.mcpack", _zip_bytes({"manifest.json": b"{}"})),
        ("foo..bar.mcpack", _zip_bytes({"manifest.json": b"{}"})),
        ("corrupt.mcpack", b"not-a-zip-file"),
    )
    for filename, payload in cases:
        resp = await admin_auth_client.post(
            "/api/v1/content/upload",
            files={"file": (filename, payload, "application/octet-stream")},
        )
        assert resp.status_code == 400, f"{filename}: {resp.text}"


async def test_content_upload_accepts_common_mcpack_punctuation(admin_auth_client):
    addon_zip = _zip_bytes({"manifest.json": b"{}"})
    filename = "Actions & Stuff (1.4) [Beta]+1.mcpack"
    up = await admin_auth_client.post(
        "/api/v1/content/upload",
        files={"file": (filename, addon_zip, "application/octet-stream")},
    )
    assert up.status_code == 200, up.text
    assert up.json()["filename"] == filename
    assert up.json()["category"] == "addons"

    dl = await admin_auth_client.get(f"/api/v1/content/addons/{filename}/download")
    assert dl.status_code == 200
    assert dl.content == addon_zip

    deleted = await admin_auth_client.delete(f"/api/v1/content/addons/{filename}")
    assert deleted.status_code == 200


async def test_content_download_and_delete_reject_invalid_and_missing(
    admin_auth_client, app_context, tmp_path
):
    assert (
        await admin_auth_client.get("/api/v1/content/worlds/missing.mcworld/download")
    ).status_code == 404
    assert (
        await admin_auth_client.get("/api/v1/content/worlds/bad$name.mcworld/download")
    ).status_code == 400
    assert (
        await admin_auth_client.post(
            "/api/v1/content/upload",
            files={
                "file": (
                    "evil.mcpack\n",
                    _zip_bytes({"manifest.json": b"{}"}),
                    "application/octet-stream",
                )
            },
        )
    ).status_code == 400
    assert (
        await admin_auth_client.post(
            "/api/v1/content/upload",
            files={
                "file": (
                    "CON.mcpack",
                    _zip_bytes({"manifest.json": b"{}"}),
                    "application/octet-stream",
                )
            },
        )
    ).status_code == 400
    assert (
        await admin_auth_client.delete("/api/v1/content/addons/missing.mcpack")
    ).status_code == 404

    if os.name == "posix":
        content_dir = Path(app_context.settings.get("paths.content")) / "worlds"
        content_dir.mkdir(parents=True, exist_ok=True)
        outside = tmp_path / "secret.mcworld"
        outside.write_bytes(_zip_bytes({"level.dat": b"secret"}))
        link = content_dir / "linked.mcworld"
        link.symlink_to(outside)
        res = await admin_auth_client.get(
            "/api/v1/content/worlds/linked.mcworld/download"
        )
        assert res.status_code == 403


@pytest.mark.parametrize("authenticated,expected", [(False, 401), (True, 403)])
async def test_content_routes_enforce_permissions(
    unauth_client, auth_client, authenticated, expected
):
    client = auth_client if authenticated else unauth_client
    payload = _zip_bytes({"level.dat": b"x"})
    assert (
        await client.post(
            "/api/v1/content/upload",
            files={"file": ("u.mcworld", payload, "application/octet-stream")},
        )
    ).status_code == expected
    assert (
        await client.delete("/api/v1/content/worlds/u.mcworld")
    ).status_code == expected
    if not authenticated:
        assert (
            await client.get("/api/v1/content/worlds/u.mcworld/download")
        ).status_code == 401


async def test_core_content_upload_download_and_delete(admin_auth_client, app_context):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("levelname.txt", "TestWorld")
    payload = buf.getvalue()

    upload_res = await admin_auth_client.post(
        "/api/v1/content/upload",
        files={"file": ("my_world.mcworld", payload, "application/zip")},
    )
    assert upload_res.status_code == 200, upload_res.text
    assert upload_res.json()["category"] == "worlds"
    assert upload_res.json()["filename"] == "my_world.mcworld"

    dl_res = await admin_auth_client.get(
        "/api/v1/content/worlds/my_world.mcworld/download"
    )
    assert dl_res.status_code == 200
    assert dl_res.content == payload

    del_res = await admin_auth_client.delete("/api/v1/content/worlds/my_world.mcworld")
    assert del_res.status_code == 200
    assert (
        await admin_auth_client.get("/api/v1/content/worlds/my_world.mcworld/download")
    ).status_code == 404


async def test_content_read_inventory_is_safe_and_does_not_grant_mutations(
    admin_auth_client, real_bedrock_server, monkeypatch
):
    from bedrock_server_manager.models.addon import (
        InstalledAddon,
        InstalledAddons,
        ListInstalledAddonsResponse,
    )
    from bedrock_server_manager.web.routers import addon

    private_path = "/synthetic/private/pack"
    monkeypatch.setattr(
        addon.addon_api,
        "list_installed_addons",
        AsyncMock(
            return_value=ListInstalledAddonsResponse(
                addons=InstalledAddons(
                    behavior_packs=[
                        InstalledAddon(
                            name="Pack",
                            uuid="pack-id",
                            version=[1, 0, 0],
                            status="ACTIVE",
                            path=private_path,
                            icon=private_path + "/pack_icon.png",
                        )
                    ]
                )
            )
        ),
    )
    issued = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Inventory", "permissions": ["addons:read"]},
    )
    assert issued.status_code == 201, issued.text
    headers = {"Authorization": "Bearer " + issued.json()["token"]}
    prefix = f"/api/v1/server/{real_bedrock_server.server_name}"
    response = await admin_auth_client.get(prefix + "/addons", headers=headers)
    assert response.status_code == 200, response.text
    pack = response.json()["addons"]["behavior_packs"][0]
    assert pack["path"] is None and pack["icon"] == "pack_icon.png"
    assert private_path not in response.text
    assert (
        await admin_auth_client.post(
            prefix + "/addon/enable",
            headers=headers,
            json={"addons": [{"pack_uuid": "pack-id", "pack_type": "behavior"}]},
        )
    ).status_code == 403


async def test_core_content_routes_enforce_permissions(auth_client, admin_auth_client):
    assert (
        await auth_client.get("/api/v1/content/worlds/sample.mcworld/download")
    ).status_code == 403
    issued = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Content files", "permissions": ["content:read"]},
    )
    headers = {"Authorization": "Bearer " + issued.json()["token"]}
    # content:read cannot upload or delete content
    response = await admin_auth_client.delete(
        "/api/v1/content/worlds/sample.mcworld",
        headers=headers,
    )
    assert response.status_code == 403, response.text
