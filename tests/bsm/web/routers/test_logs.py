"""Integration tests for log file browsing, filtering, download, and DB-free config routes."""

from pathlib import Path
from unittest.mock import AsyncMock

from httpx2 import AsyncClient

from bedrock_server_manager.config import bcm_config
from bedrock_server_manager.context import AppContext
from bedrock_server_manager.web.realtime.log_streamer import LogHistoryPage
from tests.bsm.web.helpers import issue_token


async def test_app_log_files_entries_content_and_download(
    admin_auth_client: AsyncClient,
    app_context: AppContext,
):
    log_dir = Path(app_context.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    app_file = log_dir / "bedrock_server_manager_20261224_100000_1234_test.log"
    app_file.write_text(
        "2026-12-24T10:00:01.000+00:00 - DEBUG - bsm.core - Debug detail\n"
        "2026-12-24T10:00:02.000+00:00 - INFO - bsm.web [server=demo] - Ready\n"
        "2026-12-24T10:00:03.000+00:00 - ERROR - bsm.backups [server=demo] - Failed\n"
        "Traceback (most recent call last):\n"
        "RuntimeError: boom\n",
        encoding="utf-8",
    )
    rotated = log_dir / "bedrock_server_manager_20261224_100000_1234_test.log.1"
    rotated.write_text(
        "2026-12-24T09:59:00.000+00:00 - WARNING - bsm.core - Rotated warning\n",
        encoding="utf-8",
    )

    # 1. List app log files
    list_res = await admin_auth_client.get(
        "/api/v1/logs/files", params={"scope": "app"}
    )
    assert list_res.status_code == 200
    assert list_res.headers.get("cache-control") == "no-store"
    listed = list_res.json()
    filenames = [f["filename"] for f in listed["files"]]
    assert app_file.name in filenames
    assert rotated.name in filenames
    rotated_meta = next(f for f in listed["files"] if f["filename"] == rotated.name)
    assert rotated_meta["is_rotated"] is True

    # 2. Structured entries with level + search filtering
    entries_res = await admin_auth_client.get(
        f"/api/v1/logs/files/{app_file.name}/entries",
        params={"scope": "app", "levels": "ERROR,WARNING", "search": "boom"},
    )
    assert entries_res.status_code == 200
    payload = entries_res.json()
    assert payload["total_entries"] == 3
    assert payload["total_matched"] == 1
    assert payload["level_counts"]["DEBUG"] == 1
    assert payload["level_counts"]["ERROR"] == 1
    assert payload["entries"][0]["level"] == "ERROR"
    assert payload["entries"][0]["server_name"] == "demo"
    assert "RuntimeError: boom" in payload["entries"][0]["traceback"]

    # 3. Raw content paging
    content_res = await admin_auth_client.get(
        f"/api/v1/logs/files/{app_file.name}/content",
        params={"scope": "app"},
    )
    assert content_res.status_code == 200
    content_data = content_res.json()
    assert "RuntimeError: boom" in content_data["data"]
    assert content_data["has_more"] is False

    # 4. Download full file with safe headers
    dl_res = await admin_auth_client.get(
        f"/api/v1/logs/files/{app_file.name}/download",
        params={"scope": "app"},
    )
    assert dl_res.status_code == 200
    assert "attachment" in dl_res.headers.get("content-disposition", "")
    assert app_file.name in dl_res.headers.get("content-disposition", "")
    assert dl_res.headers.get("cache-control") == "no-store"
    assert dl_res.headers.get("x-content-type-options") == "nosniff"
    assert dl_res.content == app_file.read_bytes()

    # 5. Path traversal and non-log names are rejected
    bad_res = await admin_auth_client.get(
        "/api/v1/logs/files/..%2Fsecret.txt/download",
        params={"scope": "app"},
    )
    assert bad_res.status_code in (400, 404)


async def test_server_log_files_search_download_and_permissions(
    admin_auth_client: AsyncClient,
    auth_client: AsyncClient,
    running_app,
    app_context: AppContext,
    password_hashes,
    real_bedrock_server,
):
    from bedrock_server_manager.db.models import User
    from tests.fixtures.application import _build_auth_client

    server_name = real_bedrock_server.server_name
    server_log_dir = Path(real_bedrock_server.paths.server_log_dir)
    server_log_dir.mkdir(parents=True, exist_ok=True)
    s_log = server_log_dir / f"{server_name}_20261224_100000_999_run.log"
    s_log.write_text(
        "[INFO] Starting Server\n[INFO] Player Steve connected\n[INFO] Server stopped\n",
        encoding="utf-8",
    )

    mod_user = User(
        username="log_mod",
        hashed_password=password_hashes["user"],
        role="moderator",
        is_active=True,
    )
    async with app_context.storage.transaction() as session:
        session.add(mod_user)

    async with _build_auth_client(
        running_app, app_context, mod_user
    ) as moderator_auth_client:
        # Moderator can list, search, and download server logs
        mod_list = await moderator_auth_client.get(
            "/api/v1/logs/files", params={"scope": "server", "server_name": server_name}
        )
        assert mod_list.status_code == 200
        assert any(f["filename"] == s_log.name for f in mod_list.json()["files"])

        mod_search = await moderator_auth_client.get(
            f"/api/v1/logs/files/{s_log.name}/search",
            params={"scope": "server", "server_name": server_name, "search": "steve"},
        )
        assert mod_search.status_code == 200
        assert mod_search.json()["total_matched"] == 1
        assert mod_search.json()["matches"][0]["line_number"] == 2

        mod_dl = await moderator_auth_client.get(
            f"/api/v1/logs/files/{s_log.name}/download",
            params={"scope": "server", "server_name": server_name},
        )
        assert mod_dl.status_code == 200
        assert "Player Steve connected" in mod_dl.text

        mod_entries = await moderator_auth_client.get(
            f"/api/v1/logs/files/{s_log.name}/entries",
            params={"scope": "server", "server_name": server_name},
        )
        assert mod_entries.status_code == 200
        entries_payload = mod_entries.json()
        assert entries_payload["total_entries"] >= 1
        assert any(
            "Player Steve connected" in item["message"]
            for item in entries_payload["entries"]
        )

        # Moderator cannot access app logs or logging config
        assert (
            await moderator_auth_client.get(
                "/api/v1/logs/files", params={"scope": "app"}
            )
        ).status_code == 403
        assert (
            await moderator_auth_client.get("/api/v1/logs/config")
        ).status_code == 403

    # Regular user cannot access server or app logs
    assert (
        await auth_client.get(
            "/api/v1/logs/files", params={"scope": "server", "server_name": server_name}
        )
    ).status_code == 403
    assert (
        await auth_client.get("/api/v1/logs/files", params={"scope": "app"})
    ).status_code == 403

    # Missing server_name for scope=server returns 400
    assert (
        await admin_auth_client.get("/api/v1/logs/files", params={"scope": "server"})
    ).status_code == 400


async def test_logging_config_get_and_put_db_free(
    admin_auth_client: AsyncClient,
    app_context: AppContext,
):
    get_res = await admin_auth_client.get("/api/v1/logs/config")
    assert get_res.status_code == 200
    initial = get_res.json()
    assert initial["logging_level"] in (
        "DEBUG",
        "INFO",
        "WARNING",
        "ERROR",
        "CRITICAL",
        "NOTSET",
    )
    assert initial["console_logging_level"] == "INFO"

    put_res = await admin_auth_client.put(
        "/api/v1/logs/config",
        json={
            "logging_level": "WARNING",
            "console_logging_level": "ERROR",
            "log_keep": 8,
            "log_max_bytes": 5 * 1024 * 1024,
            "log_backup_count": 3,
        },
    )
    assert put_res.status_code == 200
    updated = put_res.json()
    assert updated == {
        "logging_level": "WARNING",
        "console_logging_level": "ERROR",
        "log_keep": 8,
        "log_max_bytes": 5 * 1024 * 1024,
        "log_backup_count": 3,
    }
    # Persisted to DB-free bootstrap JSON
    assert bcm_config.get_logging_config() == updated
    assert app_context.log_level == "WARNING"


async def _issue(client, permissions, **extra):
    return await issue_token(
        client, {"name": "Scoped", "permissions": permissions, **extra}
    )


async def test_application_log_http_and_socket_scopes_agree(
    admin_auth_client, app_context, monkeypatch
):
    token = await _issue(admin_auth_client, ["application:logs"])
    headers = {"Authorization": f"Bearer {token['token']}"}
    read = AsyncMock(
        return_value=LogHistoryPage(
            data="safe", start=0, end=4, file_id="file", has_more=False
        )
    )
    monkeypatch.setattr(app_context.log_streamer, "read_history", read)
    response = await admin_auth_client.get(
        "/api/v1/logs/history?topic=app_log", headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"] == "safe"
    assert (
        await admin_auth_client.get(
            "/api/v1/logs/history?topic=server_log:private", headers=headers
        )
    ).status_code == 403
    _, authorization = await app_context.access_service.authenticate(token["token"])
    assert await app_context.access_service.topic_allowed(authorization, "app_log")
    assert not await app_context.access_service.topic_allowed(
        authorization, "server_log:private"
    )
    read.assert_awaited_once()


async def test_server_log_http_and_socket_scopes_respect_token_server_ids(
    admin_auth_client,
    app_context,
    monkeypatch,
):
    for name in ("log_alpha", "log_beta"):
        await app_context.server_service.register_or_update_server(name)
    identities = await app_context.access_service.server_identities()
    issued = await _issue(
        admin_auth_client,
        ["servers:read", "servers:logs", "application:logs"],
        server_ids=[identities["log_alpha"]],
    )
    read = AsyncMock(
        return_value=LogHistoryPage(
            data="safe", start=0, end=4, file_id="file", has_more=False
        )
    )
    monkeypatch.setattr(app_context.log_streamer, "read_history", read)
    headers = {"Authorization": f"Bearer {issued['token']}"}
    for topic, expected in (
        ("server_log:log_alpha", 200),
        ("server_log:log_beta", 403),
        ("app_log", 403),
    ):
        response = await admin_auth_client.get(
            "/api/v1/logs/history", params={"topic": topic}, headers=headers
        )
        assert response.status_code == expected, response.text
    _, authorization = await app_context.access_service.authenticate(issued["token"])
    assert await app_context.access_service.topic_allowed(
        authorization, "server_log:log_alpha"
    )
    assert not await app_context.access_service.topic_allowed(
        authorization, "server_log:log_beta"
    )
    assert not await app_context.access_service.topic_allowed(authorization, "app_log")
    read.assert_awaited_once()
