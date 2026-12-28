"""Regression tests for MultipartUploadLimit and configurable 4 GiB content uploads."""

import io
import zipfile

import pytest


def _make_valid_mcworld() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("levelname.txt", "TestWorld")
        zf.writestr("level.dat", b"\x00" * 16)
    return buf.getvalue()


def _multipart_payload(filename: str, data: bytes, boundary: str = "bsmbound") -> bytes:
    return (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8")
        + data
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )


async def _chunk_stream(payload: bytes, chunk_size: int = 8192):
    for offset in range(0, len(payload), chunk_size):
        yield payload[offset : offset + chunk_size]


async def test_default_content_upload_limit_is_4_gib(app_context):
    assert (
        app_context.settings.get("web.max_content_upload_bytes")
        == 4 * 1024 * 1024 * 1024
    )


async def test_content_upload_within_configured_limit_succeeds(
    admin_auth_client, app_context
):
    payload = _make_valid_mcworld()
    await app_context.settings.set("web.max_content_upload_bytes", len(payload) + 1024)
    response = await admin_auth_client.post(
        "/api/v1/content/upload",
        files={"file": ("small_world.mcworld", payload, "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["filename"] == "small_world.mcworld"
    assert response.json()["category"] == "worlds"


async def test_content_upload_oversized_content_length_returns_413_envelope(
    admin_auth_client, app_context
):
    await app_context.settings.set("web.max_content_upload_bytes", 1)
    response = await admin_auth_client.post(
        "/api/v1/content/upload",
        files={"file": ("huge.mcworld", b"x" * 70000, "application/octet-stream")},
    )
    assert response.status_code == 413
    assert response.json() == {
        "error": {
            "code": "http_error",
            "message": "Uploaded content file exceeds upload limit.",
            "details": {},
        }
    }


async def test_content_upload_oversized_streaming_returns_consistent_413_envelope(
    admin_auth_client, app_context
):
    """Streaming upload without Content-Length must return the exact same 413 ErrorEnvelope."""
    await app_context.settings.set("web.max_content_upload_bytes", 1)
    boundary = "bsmstreamtest"
    body = _multipart_payload("huge.mcworld", b"x" * 70000, boundary=boundary)

    response = await admin_auth_client.post(
        "/api/v1/content/upload",
        content=_chunk_stream(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert response.status_code == 413
    assert response.json() == {
        "error": {
            "code": "http_error",
            "message": "Uploaded content file exceeds upload limit.",
            "details": {},
        }
    }


async def test_backup_import_oversized_streaming_returns_consistent_413_envelope(
    admin_auth_client, app_context, populated_server
):
    """Streaming backup import without Content-Length must return the exact same 413 ErrorEnvelope."""
    await app_context.settings.set("backups.max_archive_bytes", 1)
    boundary = "bsmbackupstream"
    body = _multipart_payload("huge.bsmbackup", b"x" * 70000, boundary=boundary)

    response = await admin_auth_client.post(
        f"/api/v1/server/{populated_server.server_name}/backups/import",
        content=_chunk_stream(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert response.status_code == 413
    assert response.json() == {
        "error": {
            "code": "http_error",
            "message": "Backup exceeds upload limit.",
            "details": {},
        }
    }


@pytest.mark.parametrize("header_name", ["X-Forwarded-Prefix", "X-Ingress-Path"])
async def test_content_upload_limit_enforced_behind_proxy_prefix(
    admin_auth_client, app_context, header_name
):
    await app_context.settings.set("web.max_content_upload_bytes", 1)
    response = await admin_auth_client.post(
        "/api/v1/content/upload",
        files={"file": ("huge.mcworld", b"x" * 70000, "application/octet-stream")},
        headers={header_name: "/proxy/bsm"},
    )
    assert response.status_code == 413
    assert response.json() == {
        "error": {
            "code": "http_error",
            "message": "Uploaded content file exceeds upload limit.",
            "details": {},
        }
    }


async def test_custom_zip_upload_oversized_content_length_returns_413_envelope(
    admin_auth_client, app_context
):
    await app_context.settings.set("web.max_content_upload_bytes", 1)
    response = await admin_auth_client.post(
        "/api/v1/downloads/custom/upload",
        files={"file": ("huge.zip", b"x" * 70000, "application/zip")},
    )
    assert response.status_code == 413
    assert response.json() == {
        "error": {
            "code": "http_error",
            "message": "Uploaded custom install ZIP exceeds upload limit.",
            "details": {},
        }
    }


async def test_custom_zip_upload_oversized_streaming_returns_consistent_413_envelope(
    admin_auth_client, app_context
):
    await app_context.settings.set("web.max_content_upload_bytes", 1)
    boundary = "bsmcustomstreamtest"
    body = _multipart_payload("huge.zip", b"x" * 70000, boundary=boundary)

    response = await admin_auth_client.post(
        "/api/v1/downloads/custom/upload",
        content=_chunk_stream(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert response.status_code == 413
    assert response.json() == {
        "error": {
            "code": "http_error",
            "message": "Uploaded custom install ZIP exceeds upload limit.",
            "details": {},
        }
    }


@pytest.mark.parametrize("header_name", ["X-Forwarded-Prefix", "X-Ingress-Path"])
async def test_custom_zip_upload_limit_enforced_behind_proxy_prefix(
    admin_auth_client, app_context, header_name
):
    await app_context.settings.set("web.max_content_upload_bytes", 1)
    response = await admin_auth_client.post(
        "/api/v1/downloads/custom/upload",
        files={"file": ("huge.zip", b"x" * 70000, "application/zip")},
        headers={header_name: "/proxy/bsm"},
    )
    assert response.status_code == 413
    assert response.json() == {
        "error": {
            "code": "http_error",
            "message": "Uploaded custom install ZIP exceeds upload limit.",
            "details": {},
        }
    }
