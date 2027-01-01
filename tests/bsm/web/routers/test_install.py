import shutil
from pathlib import Path

import pytest


async def test_http_custom_install_completes_and_registers_server(
    admin_auth_client, app_context, custom_server_archive, wait_for_task
):
    directory = Path(app_context.settings.get("paths.downloads")) / "custom"
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / custom_server_archive.name
    shutil.copyfile(custom_server_archive, archive)
    response = await admin_auth_client.get("/api/v1/downloads/list")
    assert response.status_code == 200
    assert archive.name in response.json()["custom_zips"]
    response = await admin_auth_client.post(
        "/api/v1/server/install",
        json={
            "server_name": "http_installed",
            "server_version": "CUSTOM",
            "server_zip_path": archive.name,
        },
    )
    assert response.status_code == 200
    await wait_for_task(app_context, response.json()["task_id"])
    server = app_context.get_server("http_installed")
    assert await server.is_installed()
    response = await admin_auth_client.get("/api/v1/server/http_installed/summary")
    assert response.status_code == 200
    assert response.json()["name"] == "http_installed"


async def test_download_listing_without_custom_directory(admin_auth_client):
    response = await admin_auth_client.get("/api/v1/downloads/list")
    assert response.status_code == 200
    assert response.json()["custom_zips"] == []


async def test_install_requires_admin(unauth_client, auth_client):
    payload = {"server_name": "installed", "server_version": "LATEST"}
    assert (
        await unauth_client.post("/api/v1/server/install", json=payload)
    ).status_code == 401
    assert (
        await auth_client.post("/api/v1/server/install", json=payload)
    ).status_code == 403


@pytest.mark.parametrize("filename", ["../outside.zip", "/outside.zip"])
async def test_custom_install_rejects_unsafe_paths(admin_auth_client, filename):
    response = await admin_auth_client.post(
        "/api/v1/server/install",
        json={
            "server_name": "installed",
            "server_version": "CUSTOM",
            "server_zip_path": filename,
        },
    )
    assert response.status_code == 400


async def test_invalid_custom_path_preserves_existing_server(
    admin_auth_client, real_bedrock_server
):
    executable = Path(real_bedrock_server.paths.bedrock_executable_path)
    original = executable.read_bytes()
    response = await admin_auth_client.post(
        "/api/v1/server/install",
        json={
            "server_name": real_bedrock_server.server_name,
            "server_version": "CUSTOM",
            "server_zip_path": "../outside.zip",
            "overwrite": True,
        },
    )
    assert response.status_code == 400
    assert executable.read_bytes() == original


async def test_missing_custom_archive_preserves_existing_server(
    admin_auth_client, real_bedrock_server
):
    executable = Path(real_bedrock_server.paths.bedrock_executable_path)
    original = executable.read_bytes()
    response = await admin_auth_client.post(
        "/api/v1/server/install",
        json={
            "server_name": real_bedrock_server.server_name,
            "server_version": "CUSTOM",
            "server_zip_path": "missing.zip",
            "overwrite": True,
        },
    )
    assert response.status_code == 404
    assert executable.read_bytes() == original


async def test_install_overwrite_requires_servers_delete_and_recent_interactive(
    admin_auth_client, real_bedrock_server, app_context
):
    from sqlalchemy import update

    from bedrock_server_manager.db.models import LoginSession

    issued = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={
            "name": "Install only",
            "permissions": ["servers:install", "servers:read"],
        },
    )
    assert issued.status_code == 201, issued.text
    headers = {"Authorization": f"Bearer {issued.json()['token']}"}

    # Overwriting an existing server with only servers:install is rejected (403)
    denied = await admin_auth_client.post(
        "/api/v1/server/install",
        headers=headers,
        json={
            "server_name": real_bedrock_server.server_name,
            "server_version": "LATEST",
            "overwrite": True,
        },
    )
    assert denied.status_code == 403

    # Interactive session with stale verification is rejected on overwrite
    account = (await admin_auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as db:
        await db.execute(
            update(LoginSession)
            .where(LoginSession.id == account["session_id"])
            .values(verified_at=0)
        )
    stale = await admin_auth_client.post(
        "/api/v1/server/install",
        json={
            "server_name": real_bedrock_server.server_name,
            "server_version": "LATEST",
            "overwrite": True,
        },
    )
    assert stale.status_code == 403


@pytest.mark.parametrize(
    "version,expected", [("LATEST", "1.26.45.1"), ("PREVIEW", "1.26.60.23")]
)
async def test_http_download_install_creates_runnable_persisted_server(
    admin_auth_client, app_context, download_api, wait_for_task, version, expected
):
    name = "downloaded_" + version.lower()
    response = await admin_auth_client.post(
        "/api/v1/server/install", json={"server_name": name, "server_version": version}
    )
    assert response.status_code == 200
    await wait_for_task(app_context, response.json()["task_id"])
    await app_context.reload()
    server = app_context.get_server(name)
    assert await server.is_installed()
    assert await server.get_version() == expected
    response = await admin_auth_client.post(f"/api/v1/server/{name}/start")
    try:
        assert response.status_code == 200
        assert response.json()["outcome"] == "started"
        assert await server.is_running()
        assert server.process._process.returncode is None
    finally:
        await server.stop()


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


async def test_custom_zip_upload_list_install_and_delete_lifecycle(
    admin_auth_client, app_context, custom_server_archive, wait_for_task
):
    archive_bytes = custom_server_archive.read_bytes()
    archive_name = custom_server_archive.name

    uploaded = await admin_auth_client.post(
        "/api/v1/downloads/custom/upload",
        files={"file": (archive_name, archive_bytes, "application/zip")},
    )
    assert uploaded.status_code == 200, uploaded.text
    body = uploaded.json()
    assert body["status"] == "success"
    assert body["filename"] == archive_name
    assert body["size_bytes"] == len(archive_bytes)
    assert body["detected_version"] == "1.26.45.1"

    # Listing returns both legacy custom_zips and structured items metadata.
    listing = await admin_auth_client.get("/api/v1/downloads/list")
    assert listing.status_code == 200, listing.text
    list_body = listing.json()
    assert list_body["custom_zips"] == [archive_name]
    assert len(list_body["items"]) == 1
    assert list_body["items"][0]["filename"] == archive_name
    assert list_body["items"][0]["size_bytes"] == len(archive_bytes)
    assert list_body["items"][0]["detected_version"] == "1.26.45.1"
    assert list_body["items"][0]["modified_at"]

    # Re-uploading without overwrite=true returns 409 Conflict.
    conflict = await admin_auth_client.post(
        "/api/v1/downloads/custom/upload",
        files={"file": (archive_name, archive_bytes, "application/zip")},
    )
    assert conflict.status_code == 409

    # Re-uploading with overwrite=true succeeds.
    replaced = await admin_auth_client.post(
        "/api/v1/downloads/custom/upload",
        params={"overwrite": "true"},
        files={"file": (archive_name, archive_bytes, "application/zip")},
    )
    assert replaced.status_code == 200, replaced.text

    # Install a server using the uploaded custom ZIP.
    installed = await admin_auth_client.post(
        "/api/v1/server/install",
        json={
            "server_name": "uploaded_custom",
            "server_version": "CUSTOM",
            "server_zip_path": archive_name,
        },
    )
    assert installed.status_code == 200, installed.text
    await wait_for_task(app_context, installed.json()["task_id"])
    server = app_context.get_server("uploaded_custom")
    assert await server.is_installed()
    assert await server.get_version() == "1.26.45.1"

    # Delete the custom ZIP and verify removal.
    deleted = await admin_auth_client.delete(f"/api/v1/downloads/custom/{archive_name}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["status"] == "success"

    after_list = await admin_auth_client.get("/api/v1/downloads/list")
    assert after_list.status_code == 200
    assert after_list.json()["custom_zips"] == []
    assert after_list.json()["items"] == []

    missing_delete = await admin_auth_client.delete(
        f"/api/v1/downloads/custom/{archive_name}"
    )
    assert missing_delete.status_code == 404


async def test_custom_zip_upload_rejects_invalid_inputs(admin_auth_client, app_context):
    custom_dir = Path(app_context.settings.get("paths.downloads")) / "custom"
    cases = (
        ("evil.exe", b"not-allowed"),
        (
            "bad$name.zip",
            _zip_bytes({"bedrock_server": b"1", "server.properties": b""}),
        ),
        (".hidden.zip", _zip_bytes({"bedrock_server": b"1", "server.properties": b""})),
        ("CON.zip", _zip_bytes({"bedrock_server": b"1", "server.properties": b""})),
        ("corrupt.zip", b"not-a-zip"),
        ("missing_exe.zip", _zip_bytes({"server.properties": b"a=1\n"})),
        (
            "missing_props.zip",
            _zip_bytes({"bedrock_server": b"x", "bedrock_server.exe": b"x"}),
        ),
        (
            "nested.zip",
            _zip_bytes(
                {
                    "nested/bedrock_server": b"x",
                    "nested/bedrock_server.exe": b"x",
                    "nested/server.properties": b"a=1\n",
                }
            ),
        ),
    )
    for filename, payload in cases:
        response = await admin_auth_client.post(
            "/api/v1/downloads/custom/upload",
            files={"file": (filename, payload, "application/zip")},
        )
        assert response.status_code == 400, f"{filename}: {response.text}"
        if custom_dir.exists():
            assert not list(custom_dir.glob("bsm-upload-*"))


async def test_custom_zip_rejects_wrong_os_executable(admin_auth_client):
    import platform

    wrong_exe = (
        "bedrock_server" if platform.system() == "Windows" else "bedrock_server.exe"
    )
    payload = _zip_bytes(
        {wrong_exe: b"binary", "server.properties": b"server-name=Test\n"}
    )
    response = await admin_auth_client.post(
        "/api/v1/downloads/custom/upload",
        files={"file": ("wrong-os-1.26.0.zip", payload, "application/zip")},
    )
    assert response.status_code == 400
    assert "host OS" in response.text


async def test_custom_zip_symlink_and_invalid_delete_rejected(
    admin_auth_client, app_context, custom_server_archive, tmp_path
):
    import os

    assert (
        await admin_auth_client.delete("/api/v1/downloads/custom/missing.zip")
    ).status_code == 404
    assert (
        await admin_auth_client.delete("/api/v1/downloads/custom/bad$name.zip")
    ).status_code == 400

    if os.name == "posix":
        custom_dir = Path(app_context.settings.get("paths.downloads")) / "custom"
        custom_dir.mkdir(parents=True, exist_ok=True)
        outside = tmp_path / "secret.zip"
        shutil.copyfile(custom_server_archive, outside)
        link = custom_dir / "linked.zip"
        link.symlink_to(outside)

        # Symlinks are omitted from listing.
        listed = await admin_auth_client.get("/api/v1/downloads/list")
        assert listed.status_code == 200
        assert "linked.zip" not in listed.json()["custom_zips"]

        # Symlinks cannot be overwritten, deleted, or installed.
        up = await admin_auth_client.post(
            "/api/v1/downloads/custom/upload",
            params={"overwrite": "true"},
            files={
                "file": (
                    "linked.zip",
                    custom_server_archive.read_bytes(),
                    "application/zip",
                )
            },
        )
        assert up.status_code == 403

        deleted = await admin_auth_client.delete("/api/v1/downloads/custom/linked.zip")
        assert deleted.status_code == 403
        assert outside.exists()

        install = await admin_auth_client.post(
            "/api/v1/server/install",
            json={
                "server_name": "symlink_install",
                "server_version": "CUSTOM",
                "server_zip_path": "linked.zip",
            },
        )
        assert install.status_code == 403


async def test_custom_zip_routes_enforce_permissions(
    unauth_client, auth_client, admin_auth_client, custom_server_archive
):
    archive_bytes = custom_server_archive.read_bytes()
    archive_name = "perm-test-1.26.45.1.zip"

    # Unauthenticated -> 401
    assert (await unauth_client.get("/api/v1/downloads/list")).status_code == 401
    assert (
        await unauth_client.post(
            "/api/v1/downloads/custom/upload",
            files={"file": (archive_name, archive_bytes, "application/zip")},
        )
    ).status_code == 401
    assert (
        await unauth_client.delete(f"/api/v1/downloads/custom/{archive_name}")
    ).status_code == 401

    # Regular user -> 403
    assert (await auth_client.get("/api/v1/downloads/list")).status_code == 403
    assert (
        await auth_client.post(
            "/api/v1/downloads/custom/upload",
            files={"file": (archive_name, archive_bytes, "application/zip")},
        )
    ).status_code == 403
    assert (
        await auth_client.delete(f"/api/v1/downloads/custom/{archive_name}")
    ).status_code == 403

    # Scoped token with downloads:read cannot upload or delete.
    read_token = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Downloads Read Only", "permissions": ["downloads:read"]},
    )
    assert read_token.status_code == 201, read_token.text
    read_headers = {"Authorization": f"Bearer {read_token.json()['token']}"}
    assert (
        await admin_auth_client.get("/api/v1/downloads/list", headers=read_headers)
    ).status_code == 200
    assert (
        await admin_auth_client.post(
            "/api/v1/downloads/custom/upload",
            headers=read_headers,
            files={"file": (archive_name, archive_bytes, "application/zip")},
        )
    ).status_code == 403
    assert (
        await admin_auth_client.delete(
            f"/api/v1/downloads/custom/{archive_name}", headers=read_headers
        )
    ).status_code == 403

    # Scoped token with downloads:manage can upload, but cannot delete without downloads:delete.
    manage_token = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Downloads Manage", "permissions": ["downloads:manage"]},
    )
    assert manage_token.status_code == 201, manage_token.text
    manage_headers = {"Authorization": f"Bearer {manage_token.json()['token']}"}
    assert (
        await admin_auth_client.post(
            "/api/v1/downloads/custom/upload",
            headers=manage_headers,
            files={"file": (archive_name, archive_bytes, "application/zip")},
        )
    ).status_code == 200
    assert (
        await admin_auth_client.delete(
            f"/api/v1/downloads/custom/{archive_name}", headers=manage_headers
        )
    ).status_code == 403

    delete_token = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Downloads Delete", "permissions": ["downloads:delete"]},
    )
    assert delete_token.status_code == 201, delete_token.text
    delete_headers = {"Authorization": f"Bearer {delete_token.json()['token']}"}
    assert (
        await admin_auth_client.delete(
            f"/api/v1/downloads/custom/{archive_name}", headers=delete_headers
        )
    ).status_code == 200


async def test_prune_downloads_route_and_auth(
    admin_auth_client, auth_client, unauth_client, app_context, tmp_path
):
    downloads_dir = tmp_path / "downloads"
    stable_dir = downloads_dir / "stable"
    stable_dir.mkdir(parents=True)
    await app_context.settings.set("paths.downloads", str(downloads_dir))

    payload = {"directory": "stable", "keep": 2}
    assert (
        await unauth_client.put("/api/v1/downloads/prune", json=payload)
    ).status_code == 401
    assert (
        await auth_client.put("/api/v1/downloads/prune", json=payload)
    ).status_code == 403

    res = await admin_auth_client.put("/api/v1/downloads/prune", json=payload)
    assert res.status_code == 200, res.text
    assert res.json()["status"] in {"success", "skipped"}
