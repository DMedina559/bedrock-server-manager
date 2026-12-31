"""Integration and unit tests for plugin marketplace sources, providers, and API."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from zipfile import ZipFile

import pytest
from aiohttp import web

from bedrock_server_manager.error import InternetConnectivityError, UserInputError
from bedrock_server_manager.marketplace.credentials import (
    has_source_token,
    load_source_token,
)
from bedrock_server_manager.marketplace.http import ValidatedResolver
from bedrock_server_manager.marketplace.providers.github import (
    GitHubSourceProvider,
)
from bedrock_server_manager.marketplace.security import (
    compare_versions,
    is_update_available,
    is_version_compatible,
    validate_github_repo,
    validate_remote_url,
)
from bedrock_server_manager.marketplace.service import (
    DEFAULT_MARKETPLACE_SOURCE_NAME,
    DEFAULT_MARKETPLACE_SOURCE_REPO,
)
from bedrock_server_manager.processes import base as system_base

STANDALONE_TEMPLATE = '''"""Sample marketplace plugin."""

from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase


class MarketSamplePlugin(PluginBase):
    """Marketplace sample plugin."""

    name = "Market Sample"
    version = "{version}"
    author = "BSM Dev"

    def on_load(self):
        pass
'''

PACKAGE_INIT_TEMPLATE = '''"""Sample marketplace package plugin."""

from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase


class MarketPackagePlugin(PluginBase):
    """Marketplace package plugin."""

    name = "Market Package"
    version = "{version}"
    author = "BSM Dev"

    def on_load(self):
        pass
'''


def _make_zip_bytes(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _disable_default_marketplace_seed(request, monkeypatch):
    """Disable automatic default-source seeding unless a test explicitly tests it."""
    if (
        request.node.name
        == "test_default_marketplace_source_seeded_once_and_respects_deletion"
    ):
        return
    if "app_context" not in request.fixturenames:
        return
    app_context = request.getfixturevalue("app_context")
    orig_get = app_context.settings.get

    def _patched_get(key, default=None):
        if key == "marketplace.seed_default_source":
            return False
        return orig_get(key, default)

    monkeypatch.setattr(app_context.settings, "get", _patched_get)


def test_security_url_repo_and_version_helpers():
    assert validate_github_repo("DMedina559/bsm-plugins") == "DMedina559/bsm-plugins"
    assert (
        validate_github_repo("https://github.com/DMedina559/bsm-plugins.git")
        == "DMedina559/bsm-plugins"
    )
    with pytest.raises(UserInputError):
        validate_github_repo("http://github.com/owner/repo")
    with pytest.raises(UserInputError):
        validate_github_repo("https://user:pass@github.com/owner/repo")
    with pytest.raises(UserInputError):
        validate_github_repo("../etc/passwd")

    for bad_url in (
        "http://api.github.com/repos/a/b",
        "https://localhost/repos/a/b",
        "https://127.0.0.1/repos/a/b",
        "https://10.0.0.1/repos/a/b",
        "https://user:secret@api.github.com/repos/a/b",
        "https://evil.example.com/plugin.zip",
    ):
        with pytest.raises(UserInputError):
            validate_remote_url(bad_url, allowed_hosts={"api.github.com"})

    assert compare_versions("1.2.0", "1.2") == 0
    assert compare_versions("1.2.0", "1.3.0") == -1
    assert compare_versions("2.0.0", "1.9.9") == 1
    assert compare_versions("4.1.2.dev22", "4.1.2a1") == -1
    assert compare_versions("4.1.2.dev22", "4.1.2b1") == -1
    assert compare_versions("4.1.2a1", "4.1.2b1") == -1
    assert compare_versions("4.1.2b1", "4.1.2rc1") == -1
    assert compare_versions("4.1.2rc1", "4.1.2") == -1
    assert compare_versions("4.1.2", "4.1.2.post1") == -1
    assert compare_versions("1.2.0alpha1", "1.2.0a1") == 0
    assert compare_versions("1.2.0a1.dev1", "1.2.0a1") == -1
    assert compare_versions("1.2a1", "1.2.0a1") == 0
    assert compare_versions("1.2.post1", "1.2.1") == -1
    assert compare_versions("1.0-1", "1.0.1") == -1
    assert compare_versions("1!1.0", "2.0") == 1
    assert compare_versions("1.0.0+build1", "1.0.0+build2") == 0
    assert compare_versions("2026.04-hotfix1", "2026.04-hotfix2") == -1
    assert compare_versions("main", "1.0.0") is None
    assert is_version_compatible("4.2.0", "4.1.0") is True
    assert is_version_compatible("4.2.0", "99.0.0") is False
    assert is_update_available("1.0.0", "1.1.0") is True
    assert is_update_available("1.1.0", "1.1.0") is False
    assert (
        is_update_available("1.0.0", "1.0.0", installed_ref="v1", available_ref="v2")
        is True
    )


async def test_local_source_autodiscovery_install_upgrade_and_delete(
    admin_auth_client, app_context, tmp_path
):
    local_dir = tmp_path / "local_plugins"
    local_dir.mkdir()
    (local_dir / "market_sample.py").write_text(
        STANDALONE_TEMPLATE.format(version="1.0.0"), encoding="utf-8"
    )
    pkg_dir = local_dir / "market_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        PACKAGE_INIT_TEMPLATE.format(version="1.0.0"), encoding="utf-8"
    )

    # Create local source
    created = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Local Dev",
            "source_type": "local",
            "mode": "catalog",
            "location": str(local_dir),
            "sync_immediately": True,
        },
    )
    assert created.status_code == 201, created.text
    source = created.json()["source"]
    source_id = source["id"]
    assert source["name"] == "Local Dev"
    assert source["plugin_count"] == 2
    assert source["last_error"] is None

    # Duplicate source name returns 409
    dup_src = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Local Dev",
            "source_type": "local",
            "mode": "catalog",
            "location": str(local_dir),
        },
    )
    assert dup_src.status_code == 409

    # Browse marketplace
    market = await admin_auth_client.get("/api/v1/marketplace/catalog")
    assert market.status_code == 200
    plugins = {p["plugin_id"]: p for p in market.json()["plugins"]}
    assert set(plugins) == {"market_sample", "market_pkg"}
    assert plugins["market_sample"]["version"] == "1.0.0"
    assert plugins["market_sample"]["installed"] is False
    assert plugins["market_pkg"]["artifact_type"] == "directory"

    # Install standalone plugin from source
    inst = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "market_sample"},
    )
    assert inst.status_code == 200, inst.text
    inst_body = inst.json()
    assert inst_body["plugin_name"] == "market_sample"
    assert inst_body["version"] == "1.0.0"
    assert inst_body["enabled"] is False
    assert inst_body["source_id"] == source_id
    assert len(inst_body["sha256"]) == 64

    # Duplicate install without overwrite returns 409
    dup_inst = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "market_sample"},
    )
    assert dup_inst.status_code == 409

    # Install package directory plugin (repacked as zip internally)
    inst_pkg = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "market_pkg"},
    )
    assert inst_pkg.status_code == 200, inst_pkg.text
    assert inst_pkg.json()["plugin_type"] == "package"

    # Provenance appears in GET /api/plugins
    listed = await admin_auth_client.get("/api/v1/plugins")
    assert listed.status_code == 200
    sample_info = listed.json()["plugins"]["market_sample"]
    assert sample_info["installed_source_id"] == source_id
    assert sample_info["installed_source_name"] == "Local Dev"
    assert sample_info["installed_sha256"] == inst_body["sha256"]

    # Bump version in local source and sync -> update_available becomes True
    (local_dir / "market_sample.py").write_text(
        STANDALONE_TEMPLATE.format(version="2.0.0"), encoding="utf-8"
    )
    synced = await admin_auth_client.post(
        f"/api/v1/marketplace/sources/{source_id}/sync"
    )
    assert synced.status_code == 200

    market_after = await admin_auth_client.get("/api/v1/marketplace/catalog")
    plugins_after = {p["plugin_id"]: p for p in market_after.json()["plugins"]}
    assert plugins_after["market_sample"]["installed"] is True
    assert plugins_after["market_sample"]["installed_version"] == "1.0.0"
    assert plugins_after["market_sample"]["update_available"] is True

    # 1-click upgrade
    upgraded = await admin_auth_client.post("/api/v1/marketplace/market_sample/upgrade")
    assert upgraded.status_code == 200, upgraded.text
    assert upgraded.json()["version"] == "2.0.0"

    # After upgrade, update_available is False
    market_upgraded = await admin_auth_client.get("/api/v1/marketplace/catalog")
    plugins_up = {p["plugin_id"]: p for p in market_upgraded.json()["plugins"]}
    assert plugins_up["market_sample"]["update_available"] is False
    assert plugins_up["market_sample"]["installed_version"] == "2.0.0"

    # Deleting the user plugin clears provenance
    deleted_plugin = await admin_auth_client.delete("/api/v1/plugins/market_sample")
    assert deleted_plugin.status_code == 200
    listed_after_del = await admin_auth_client.get("/api/v1/plugins")
    assert "market_sample" not in listed_after_del.json()["plugins"]

    # Update & delete source
    patched = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{source_id}",
        json={"name": "Local Dev Renamed", "enabled": False},
    )
    assert patched.status_code == 200
    assert patched.json()["source"]["name"] == "Local Dev Renamed"
    assert patched.json()["source"]["enabled"] is False

    deleted_src = await admin_auth_client.delete(
        f"/api/v1/marketplace/sources/{source_id}"
    )
    assert deleted_src.status_code == 200


async def test_local_catalog_manifest_sha256_and_min_bsm_version(
    admin_auth_client, tmp_path
):
    local_dir = tmp_path / "manifest_catalog"
    local_dir.mkdir()
    plugin_bytes = STANDALONE_TEMPLATE.format(version="1.5.0").encode("utf-8")
    (local_dir / "compat_plugin.py").write_bytes(plugin_bytes)
    good_sha = hashlib.sha256(plugin_bytes).hexdigest()

    (local_dir / "bad_hash.py").write_bytes(plugin_bytes)
    catalog = {
        "plugins": [
            {
                "id": "compat_plugin",
                "name": "Compat Plugin",
                "version": "1.5.0",
                "artifact": "compat_plugin.py",
                "sha256": good_sha,
                "min_bsm_version": "99.0.0",
            },
            {
                "id": "bad_hash",
                "name": "Bad Hash Plugin",
                "version": "1.0.0",
                "artifact": "bad_hash.py",
                "sha256": "0" * 64,
            },
        ]
    }
    (local_dir / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")

    res = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Manifest Source",
            "source_type": "local",
            "mode": "catalog",
            "location": str(local_dir),
        },
    )
    assert res.status_code == 201
    source_id = res.json()["source"]["id"]

    # min_bsm_version mismatch blocks without force=True
    blocked = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "compat_plugin"},
    )
    assert blocked.status_code == 400
    assert "99.0.0" in blocked.text

    # Succeeds with force=True (and verifies good SHA-256)
    forced = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "compat_plugin", "force": True},
    )
    assert forced.status_code == 200
    assert forced.json()["sha256"] == good_sha

    # Bad SHA-256 is rejected
    bad = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "bad_hash"},
    )
    assert bad.status_code == 400
    assert "checksum" in bad.text.lower()


async def test_github_private_repo_releases_etag_and_branch_fallback(
    admin_auth_client, app_context
):
    secret_token = "ghp_test_private_token_123456"
    release_py = STANDALONE_TEMPLATE.format(version="3.1.0").encode("utf-8")
    zipball_bytes = _make_zip_bytes(
        {
            "acme-branch-plugin-abc123/__init__.py": PACKAGE_INIT_TEMPLATE.format(
                version="0.9.0"
            ),
        }
    )
    redirect_auth_headers: list[str | None] = []

    async def handle_latest_release(request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != f"Bearer {secret_token}":
            return web.Response(status=401, text="Unauthorized")
        if request.headers.get("If-None-Match") == '"etag-v3"':
            return web.Response(status=304, headers={"ETag": '"etag-v3"'})
        base = f"http://{request.host}"
        return web.json_response(
            {
                "tag_name": "v3.1.0",
                "name": "Private Release Plugin",
                "body": "Initial private release",
                "assets": [
                    {
                        "name": "private_rel.py",
                        "url": f"{base}/repos/acme/private-plugin/releases/assets/42",
                    }
                ],
            },
            headers={"ETag": '"etag-v3"'},
        )

    async def handle_asset(request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != f"Bearer {secret_token}":
            return web.Response(status=401, text="Unauthorized")
        base = f"http://{request.host}"
        raise web.HTTPFound(location=f"{base}/blob/private_rel.py")

    async def handle_blob(request: web.Request) -> web.Response:
        redirect_auth_headers.append(request.headers.get("Authorization"))
        return web.Response(body=release_py, content_type="application/octet-stream")

    async def handle_contents_404(request: web.Request) -> web.Response:
        return web.Response(status=404, text="Not Found")

    async def handle_zipball(request: web.Request) -> web.Response:
        return web.Response(body=zipball_bytes, content_type="application/zip")

    app = web.Application()
    app.router.add_get(
        "/repos/acme/private-plugin/releases/latest", handle_latest_release
    )
    app.router.add_get("/repos/acme/private-plugin/releases/assets/42", handle_asset)
    app.router.add_get("/blob/private_rel.py", handle_blob)
    app.router.add_get(
        "/repos/acme/branch-plugin/contents/{tail:.*}", handle_contents_404
    )
    app.router.add_get("/repos/acme/branch-plugin/zipball/dev", handle_zipball)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        base_url = f"http://127.0.0.1:{port}"
        app_context.marketplace.register_provider(
            GitHubSourceProvider(api_base_url=base_url, allow_insecure_local=True)
        )

        # 1. Private repo via Releases + PAT
        created = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": "Private GitHub",
                "source_type": "github",
                "mode": "repo",
                "location": "acme/private-plugin",
                "token": secret_token,
            },
        )
        assert created.status_code == 201, created.text
        src = created.json()["source"]
        source_id = src["id"]
        assert src["has_credentials"] is True
        assert "token" not in src
        assert secret_token not in created.text
        assert (
            load_source_token(app_context.settings.config_dir, source_id)
            == secret_token
        )

        # Non-forced sync exercises ETag 304 without error
        await app_context.marketplace.sync_source(source_id, force=False)

        # Install release asset (and verify redirect did NOT receive Authorization header)
        inst = await admin_auth_client.post(
            "/api/v1/marketplace/install",
            json={"source_id": source_id, "plugin_id": "private_rel"},
        )
        assert inst.status_code == 200, inst.text
        assert inst.json()["version"] == "3.1.0"
        assert redirect_auth_headers == [None]

        # Clear token via PATCH
        cleared = await admin_auth_client.patch(
            f"/api/v1/marketplace/sources/{source_id}",
            json={"clear_token": True},
        )
        assert cleared.status_code == 200
        assert cleared.json()["source"]["has_credentials"] is False
        assert has_source_token(app_context.settings.config_dir, source_id) is False

        # 2. Branch/zipball fallback repo
        branch_src = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": "Branch Repo",
                "source_type": "github",
                "mode": "repo",
                "location": "acme/branch-plugin",
                "ref": "dev",
            },
        )
        assert branch_src.status_code == 201, branch_src.text
        branch_id = branch_src.json()["source"]["id"]

        inst_branch = await admin_auth_client.post(
            "/api/v1/marketplace/install",
            json={"source_id": branch_id, "plugin_id": "branch_plugin"},
        )
        assert inst_branch.status_code == 200, inst_branch.text
        assert inst_branch.json()["plugin_name"] == "branch_plugin"
        assert inst_branch.json()["plugin_type"] == "package"
        assert inst_branch.json()["version"] == "0.9.0"
    finally:
        await runner.cleanup()


async def test_non_admin_cannot_manage_plugin_sources(auth_client, tmp_path):
    resp = await auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Blocked",
            "source_type": "local",
            "mode": "catalog",
            "location": str(tmp_path),
        },
    )
    assert resp.status_code == 403


def test_local_ast_discovery_resolves_plugin_scope_and_module_constants(tmp_path):
    from bedrock_server_manager.marketplace.providers.local import (
        _extract_ast_plugin_metadata,
    )

    plugin_file = tmp_path / "scoped_sample.py"
    plugin_file.write_text(
        '''VERSION = "0.4.2"
AUTHOR = "Scope Tester"

from bedrock_server_manager import PluginBase, PluginScope


class ScopedSample(PluginBase):
    """Uses PluginScope enum and module constants."""

    version = VERSION
    author = AUTHOR
    permissions = [PluginScope.PATH_SERVERS, PluginScope.SERVERS_READ, "players:manage"]
''',
        encoding="utf-8",
    )
    meta = _extract_ast_plugin_metadata(plugin_file)
    assert meta["version"] == "0.4.2"
    assert meta["author"] == "Scope Tester"
    assert meta["permissions"] == ["path:servers", "servers:read", "players:manage"]


async def test_http_catalog_provider_and_install_with_enable(
    admin_auth_client, app_context
):
    plugin_bytes = STANDALONE_TEMPLATE.format(version="1.8.0").encode("utf-8")
    plugin_sha = hashlib.sha256(plugin_bytes).hexdigest()
    bearer = "tok_catalog_secret"

    async def handle_catalog(request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != f"Bearer {bearer}":
            return web.Response(status=401, text="Unauthorized")
        if request.headers.get("If-None-Match") == '"cat-v1"':
            return web.Response(status=304, headers={"ETag": '"cat-v1"'})
        return web.json_response(
            {
                "plugins": [
                    {
                        "id": "http_sample",
                        "name": "HTTP Sample",
                        "version": "1.8.0",
                        "author": "Remote",
                        "artifact": "artifacts/http_sample.py",
                        "sha256": plugin_sha,
                    }
                ]
            },
            headers={"ETag": '"cat-v1"'},
        )

    async def handle_artifact(request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != f"Bearer {bearer}":
            return web.Response(status=401, text="Unauthorized")
        return web.Response(body=plugin_bytes, content_type="text/x-python")

    app = web.Application()
    app.router.add_get("/registry/catalog.json", handle_catalog)
    app.router.add_get("/registry/artifacts/http_sample.py", handle_artifact)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        catalog_url = f"http://127.0.0.1:{port}/registry/catalog.json"

        # Without allow_insecure=True, http:// and loopback URLs are rejected
        rejected = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": "Rejected HTTP",
                "source_type": "http_catalog",
                "mode": "catalog",
                "location": catalog_url,
            },
        )
        assert rejected.status_code == 400

        # Even with allow_insecure=True, cloud link-local metadata IP is still blocked
        metadata_blocked = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": "Blocked Metadata",
                "source_type": "http_catalog",
                "mode": "catalog",
                "location": "http://169.254.169.254/latest/meta-data/",
                "allow_insecure": True,
            },
        )
        assert metadata_blocked.status_code == 400

        # With allow_insecure=True, self-hosted HTTP/LAN catalog works end-to-end
        created = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": "HTTP Registry",
                "source_type": "http_catalog",
                "mode": "catalog",
                "location": catalog_url,
                "allow_insecure": True,
                "token": bearer,
            },
        )
        assert created.status_code == 201, created.text
        source_id = created.json()["source"]["id"]
        assert created.json()["source"]["allow_insecure"] is True
        assert created.json()["source"]["plugin_count"] == 1

        # Install with enable=True
        inst = await admin_auth_client.post(
            "/api/v1/marketplace/install",
            json={
                "source_id": source_id,
                "plugin_id": "http_sample",
                "enable": True,
            },
        )
        assert inst.status_code == 200, inst.text
        assert inst.json()["enabled"] is True
        assert inst.json()["sha256"] == plugin_sha

        market = await admin_auth_client.get("/api/v1/marketplace/catalog")
        plugins = {p["plugin_id"]: p for p in market.json()["plugins"]}
        assert plugins["http_sample"]["installed"] is True
        assert plugins["http_sample"]["installed_enabled"] is True
    finally:
        await runner.cleanup()


async def test_theme_marketplace_install_upgrade_and_delete(
    admin_auth_client, app_context, tmp_path
):
    market_dir = tmp_path / "theme_market"
    themes_dir = market_dir / "themes"
    themes_dir.mkdir(parents=True)
    css_v1 = '/* Amethyst — Custom theme */\n:root[data-theme="amethyst_test"] { --bsm-accent: #c28aea; }\n'
    css_v2 = '/* Amethyst — Custom theme v2 */\n:root[data-theme="amethyst_test"] { --bsm-accent: #d4a6f4; }\n'
    (themes_dir / "amethyst_test.css").write_bytes(css_v1.encode("utf-8"))

    catalog = {
        "items": [
            {
                "kind": "theme",
                "id": "amethyst_test",
                "name": "Amethyst Test",
                "version": "1.0.0",
                "author": "dmedina559",
                "description": "Custom purple theme",
                "artifact": "themes/amethyst_test.css",
                "artifact_type": "css",
                "sha256": hashlib.sha256(css_v1.encode("utf-8")).hexdigest(),
                "license": "MIT",
                "categories": ["theme", "dark-mode"],
            }
        ]
    }
    (market_dir / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")

    created = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Theme Market",
            "source_type": "local",
            "mode": "catalog",
            "location": str(market_dir),
        },
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["source"]["id"]

    # Filter marketplace by kind=theme
    market = await admin_auth_client.get("/api/v1/marketplace/catalog?kind=theme")
    assert market.status_code == 200
    items = market.json()["plugins"]
    assert len(items) == 1
    assert items[0]["kind"] == "theme"
    assert items[0]["plugin_id"] == "amethyst_test"
    assert items[0]["installed"] is False

    # Install theme
    inst = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={
            "source_id": source_id,
            "plugin_id": "amethyst_test",
            "kind": "theme",
        },
    )
    assert inst.status_code == 200, inst.text
    assert inst.json()["kind"] == "theme"
    assert inst.json()["plugin_type"] == "theme"

    # Theme now appears in GET /api/themes
    themes_resp = await admin_auth_client.get("/api/v1/themes")
    assert "amethyst_test" in themes_resp.json()["themes"]

    # Bump theme to v2.0.0, sync, verify update_available, and upgrade
    (themes_dir / "amethyst_test.css").write_bytes(css_v2.encode("utf-8"))
    catalog["items"][0]["version"] = "2.0.0"
    catalog["items"][0]["sha256"] = hashlib.sha256(css_v2.encode("utf-8")).hexdigest()
    (market_dir / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    await admin_auth_client.post(f"/api/v1/marketplace/sources/{source_id}/sync")

    market_v2 = await admin_auth_client.get("/api/v1/marketplace/catalog?kind=theme")
    assert market_v2.json()["plugins"][0]["update_available"] is True

    upgraded = await admin_auth_client.post(
        "/api/v1/marketplace/amethyst_test/upgrade",
        json={"kind": "theme"},
    )
    assert upgraded.status_code == 200, upgraded.text
    assert upgraded.json()["version"] == "2.0.0"

    # Delete theme clears provenance
    deleted = await admin_auth_client.delete("/api/v1/themes/amethyst_test")
    assert deleted.status_code == 200
    market_after_del = await admin_auth_client.get(
        "/api/v1/marketplace/catalog?kind=theme"
    )
    assert market_after_del.json()["plugins"][0]["installed"] is False


@pytest.mark.asyncio
async def test_create_source_validates_before_saving_and_extracts_theme_palette(
    admin_auth_client, tmp_path
):
    # Broken local catalog should be rejected with 400 and never saved
    bad_dir = tmp_path / "broken-market"
    bad_dir.mkdir()
    (bad_dir / "catalog.json").write_text("{not valid json", encoding="utf-8")

    bad_resp = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Broken Market",
            "source_type": "local",
            "mode": "catalog",
            "location": str(bad_dir),
        },
    )
    assert bad_resp.status_code == 400

    sources = await admin_auth_client.get("/api/v1/marketplace/sources")
    assert sources.status_code == 200
    assert all(s["name"] != "Broken Market" for s in sources.json()["sources"])

    # Valid theme CSS auto-extracts dark/light palette preview_colors
    ok_dir = tmp_path / "palette-market"
    themes_dir = ok_dir / "themes"
    themes_dir.mkdir(parents=True)
    css_body = (
        ':root[data-theme="plum"][data-mode="dark"] {\n'
        "  --bsm-page: #0f0b16;\n"
        "  --bsm-surface: #181223;\n"
        "  --bsm-surface-raised: #221a32;\n"
        "  --bsm-accent: #c28aea;\n"
        "}\n"
        ':root[data-theme="plum"][data-mode="light"] {\n'
        "  --bsm-page: #f2f0f7;\n"
        "  --bsm-surface: #fcfcfd;\n"
        "  --bsm-surface-raised: #e3ddee;\n"
        "  --bsm-accent: #47136c;\n"
        "}\n"
    )
    (themes_dir / "plum.css").write_text(css_body, encoding="utf-8")
    (ok_dir / "catalog.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "kind": "theme",
                        "id": "plum",
                        "name": "Plum",
                        "version": "1.0.0",
                        "artifact": "themes/plum.css",
                        "artifact_type": "css",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    created = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Palette Market",
            "source_type": "local",
            "mode": "catalog",
            "location": str(ok_dir),
        },
    )
    assert created.status_code == 201, created.text
    market = await admin_auth_client.get("/api/v1/marketplace/catalog?kind=theme")
    items = market.json()["plugins"]
    assert len(items) == 1
    assert items[0]["preview_colors"] == {
        "dark": ["#0f0b16", "#181223", "#221a32", "#c28aea"],
        "light": ["#f2f0f7", "#fcfcfd", "#e3ddee", "#47136c"],
    }


def test_hardened_security_ssrf_url_ref_version_and_css_helpers(monkeypatch):
    import socket

    from bedrock_server_manager.marketplace.models import (
        CatalogPluginEntry,
        extract_theme_palette_from_css,
    )
    from bedrock_server_manager.marketplace.security import (
        sanitize_external_url,
        validate_git_ref,
        validate_relative_repo_path,
    )

    # CGNAT / Alibaba metadata, IPv6-mapped IPv4, trailing-dot localhost are blocked.
    for blocked in (
        "https://100.100.100.200/latest/meta-data/",
        "https://100.64.0.1/catalog.json",
        "https://[::ffff:127.0.0.1]/catalog.json",
        "https://[::ffff:169.254.169.254]/catalog.json",
        "https://localhost./catalog.json",
        "https://printer.local./catalog.json",
    ):
        with pytest.raises(UserInputError):
            validate_remote_url(blocked)

    # Even with allow_insecure_local=True, cloud metadata IPv6 and DNS resolving to link-local are blocked.
    with pytest.raises(UserInputError):
        validate_remote_url("http://[fd00:ec2::254]/latest/", allow_insecure_local=True)

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))
        ],
    )
    with pytest.raises(UserInputError):
        validate_remote_url(
            "http://metadata.lan/catalog.json", allow_insecure_local=True
        )

    # External metadata URL sanitization strips javascript:/data:/file: XSS vectors.
    assert (
        sanitize_external_url("https://example.com/license")
        == "https://example.com/license"
    )
    assert sanitize_external_url("javascript:alert(1)") is None
    assert sanitize_external_url("data:text/html,<script>alert(1)</script>") is None
    assert sanitize_external_url("file:///etc/passwd") is None
    assert sanitize_external_url("https://user:pass@example.com") is None

    entry = CatalogPluginEntry(
        plugin_id="safe_test",
        name="Safe Test",
        version="1.0.0",
        artifact="safe_test.py",
        license_url="javascript:alert(1)",
        homepage="https://example.com",
        repository="data:text/plain,evil",
    )
    assert entry.license_url is None
    assert entry.homepage == "https://example.com"
    assert entry.repository is None

    # Git ref and relative path validation block traversal and query injection.
    assert validate_git_ref("feature/my-branch") == "feature/my-branch"
    assert validate_relative_repo_path("/plugins/sample.py") == "plugins/sample.py"
    for bad_ref in (
        "../main",
        "main?foo=bar",
        "main#frag",
        "v1..v2",
        "-bad",
        "bad.lock",
    ):
        with pytest.raises(UserInputError):
            validate_git_ref(bad_ref)
    for bad_path in ("../../secret.py", "a/../b.py", "a.py?ref=evil", "a.py#frag"):
        with pytest.raises(UserInputError):
            validate_relative_repo_path(bad_path)

    # Non-numeric branch names are incomparable; post releases sort after base release.
    assert compare_versions("main", "beta") is None
    assert is_update_available("main", "beta") is True
    assert compare_versions("1.0.0-alpha.1", "1.0.0") == -1
    assert compare_versions("1.0.0.post1", "1.0.0") == 1

    # CSS comment stripping prevents commented-out rules from polluting palette extraction.
    css_with_comment = (
        '/* :root[data-mode="dark"] { --bsm-page: #000000; --bsm-surface: #111111; } */\n'
        ':root[data-mode="dark"] { --bsm-page: #123456; --bsm-surface: #654321; }\n'
    )
    assert extract_theme_palette_from_css(css_with_comment) == {
        "dark": ["#123456", "#654321"]
    }


def test_credential_storage_lazy_dir_and_internal_symlink_rejection(tmp_path):
    from bedrock_server_manager.error import ConfigurationError
    from bedrock_server_manager.marketplace.credentials import (
        delete_source_token,
        save_source_token,
    )

    creds_dir = tmp_path / "credentials" / "marketplace_sources"
    assert load_source_token(tmp_path, "missing_src") is None
    assert has_source_token(tmp_path, "missing_src") is False
    assert delete_source_token(tmp_path, "missing_src") is False
    # Read/delete on absent credentials must not create the directory.
    assert not creds_dir.exists()

    # Create a real credential and a symlink pointing to it inside the same directory.
    save_source_token(tmp_path, "real_src", "secret-token")
    symlink_path = creds_dir / "alias_src.json"
    try:
        symlink_path.symlink_to(creds_dir / "real_src.json")
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this host.")

    with pytest.raises(ConfigurationError):
        load_source_token(tmp_path, "alias_src")
    with pytest.raises(ConfigurationError):
        delete_source_token(tmp_path, "alias_src")


async def test_http_catalog_ssrf_redirects_themes_key_and_size_bounds(
    admin_auth_client,
):
    theme_css = b':root[data-theme="remote_violet"] { --bsm-accent: #aa66ff; }\n'
    theme_sha = hashlib.sha256(theme_css).hexdigest()
    bearer = "tok_http_hardening"
    artifact_auth_seen: list[str | None] = []

    async def handle_ssrf_catalog_redirect(request: web.Request) -> web.Response:
        raise web.HTTPFound(location="http://169.254.169.254/latest/meta-data/")

    async def handle_themes_catalog(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "themes": [
                    {
                        "id": "remote_violet",
                        "name": "Remote Violet",
                        "version": "1.0.0",
                        "artifact": "redirect-hop1",
                        "artifact_type": "css",
                        "sha256": theme_sha,
                        "license": "MIT",
                        "license_url": "javascript:alert(1)",
                    },
                    {
                        "id": "ssrf_two_hop",
                        "name": "SSRF Two Hop",
                        "version": "1.0.0",
                        "artifact": "ssrf-hop1",
                        "artifact_type": "css",
                    },
                ]
            }
        )

    async def handle_redirect_hop1(request: web.Request) -> web.Response:
        base = f"http://{request.host}"
        raise web.HTTPFound(location=f"{base}/theme-blob.css")

    async def handle_theme_blob(request: web.Request) -> web.Response:
        artifact_auth_seen.append(request.headers.get("Authorization"))
        return web.Response(body=theme_css, content_type="text/css")

    async def handle_ssrf_hop1(request: web.Request) -> web.Response:
        base = f"http://{request.host}"
        raise web.HTTPFound(location=f"{base}/ssrf-hop2")

    async def handle_ssrf_hop2(request: web.Request) -> web.Response:
        raise web.HTTPFound(location="http://169.254.169.254/latest/meta-data/")

    app = web.Application()
    app.router.add_get("/ssrf-catalog.json", handle_ssrf_catalog_redirect)
    app.router.add_get("/themes-catalog.json", handle_themes_catalog)
    app.router.add_get("/redirect-hop1", handle_redirect_hop1)
    app.router.add_get("/theme-blob.css", handle_theme_blob)
    app.router.add_get("/ssrf-hop1", handle_ssrf_hop1)
    app.router.add_get("/ssrf-hop2", handle_ssrf_hop2)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        base = f"http://127.0.0.1:{port}"

        # Catalog redirect to cloud metadata IP is blocked even with allow_insecure=True.
        ssrf_cat = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": "SSRF Redirect Catalog",
                "source_type": "http_catalog",
                "mode": "catalog",
                "location": f"{base}/ssrf-catalog.json",
                "allow_insecure": True,
            },
        )
        assert ssrf_cat.status_code == 400

        # Themes-only catalog works, strips javascript: license_url, and strips Authorization on redirect.
        created = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": "HTTP Themes",
                "source_type": "http_catalog",
                "mode": "catalog",
                "location": f"{base}/themes-catalog.json",
                "allow_insecure": True,
                "token": bearer,
            },
        )
        assert created.status_code == 201, created.text
        source_id = created.json()["source"]["id"]

        market = await admin_auth_client.get(
            f"/api/v1/marketplace/catalog?source_id={source_id}&kind=theme"
        )
        assert market.status_code == 200
        by_id = {item["plugin_id"]: item for item in market.json()["plugins"]}
        assert "remote_violet" in by_id
        assert by_id["remote_violet"]["license_url"] is None

        inst = await admin_auth_client.post(
            "/api/v1/marketplace/install",
            json={
                "source_id": source_id,
                "plugin_id": "remote_violet",
                "kind": "theme",
            },
        )
        assert inst.status_code == 200, inst.text
        assert artifact_auth_seen == [None]

        # 2-hop redirect to link-local metadata IP is blocked.
        ssrf_dl = await admin_auth_client.post(
            "/api/v1/marketplace/install",
            json={
                "source_id": source_id,
                "plugin_id": "ssrf_two_hop",
                "kind": "theme",
            },
        )
        assert ssrf_dl.status_code == 400
    finally:
        await runner.cleanup()


async def test_github_release_manifest_redirect_strips_pat_and_blocks_cross_repo_pat(
    admin_auth_client, app_context
):
    secret_token = "ghp_secret_scope_test_999"
    manifest_blob_auth: list[str | None] = []
    other_repo_auth: list[str | None] = []
    other_py = STANDALONE_TEMPLATE.format(version="1.0.0").encode("utf-8")

    async def handle_latest(request: web.Request) -> web.Response:
        base = f"http://{request.host}"
        return web.json_response(
            {
                "tag_name": "v1.0.0",
                "assets": [
                    {
                        "name": "catalog.json",
                        "url": f"{base}/repos/acme/good-repo/releases/assets/10",
                    }
                ],
            }
        )

    async def handle_manifest_asset(request: web.Request) -> web.Response:
        base = f"http://{request.host}"
        raise web.HTTPFound(location=f"{base}/blob/catalog.json")

    async def handle_manifest_blob(request: web.Request) -> web.Response:
        manifest_blob_auth.append(request.headers.get("Authorization"))
        base = f"http://{request.host}"
        return web.json_response(
            {
                "plugins": [
                    {
                        "id": "cross_repo_plugin",
                        "name": "Cross Repo",
                        "version": "1.0.0",
                        "artifact": f"{base}/repos/victim/private-repo/contents/secret.py",
                    }
                ]
            }
        )

    async def handle_other_repo(request: web.Request) -> web.Response:
        other_repo_auth.append(request.headers.get("Authorization"))
        return web.Response(body=other_py, content_type="application/octet-stream")

    app = web.Application()
    app.router.add_get("/repos/acme/good-repo/releases/latest", handle_latest)
    app.router.add_get(
        "/repos/acme/good-repo/releases/assets/10", handle_manifest_asset
    )
    app.router.add_get("/blob/catalog.json", handle_manifest_blob)
    app.router.add_get(
        "/repos/victim/private-repo/contents/secret.py", handle_other_repo
    )

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        base_url = f"http://127.0.0.1:{port}"
        app_context.marketplace.register_provider(
            GitHubSourceProvider(api_base_url=base_url, allow_insecure_local=True)
        )

        created = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": "Scoped GitHub",
                "source_type": "github",
                "mode": "catalog",
                "location": "acme/good-repo",
                "token": secret_token,
            },
        )
        assert created.status_code == 201, created.text
        assert manifest_blob_auth == [None]

        source_id = created.json()["source"]["id"]
        inst = await admin_auth_client.post(
            "/api/v1/marketplace/install",
            json={"source_id": source_id, "plugin_id": "cross_repo_plugin"},
        )
        assert inst.status_code == 200, inst.text
        # Authorization header must NEVER be sent to another repository's API URL.
        assert other_repo_auth == [None]
    finally:
        await runner.cleanup()


async def test_marketplace_theme_and_delete_permissions(
    admin_auth_client, app_context, tmp_path
):
    from bedrock_server_manager.permissions import Permission

    market_dir = tmp_path / "perm_market"
    market_dir.mkdir()
    (market_dir / "perm_plug.py").write_text(
        STANDALONE_TEMPLATE.format(version="1.0.0"), encoding="utf-8"
    )
    (market_dir / "perm_theme.css").write_text(
        ':root[data-theme="perm_theme"] { --bsm-accent: #33aa99; }\n',
        encoding="utf-8",
    )
    (market_dir / "catalog.json").write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "id": "perm_plug",
                        "name": "Perm Plug",
                        "version": "1.0.0",
                        "artifact": "perm_plug.py",
                    }
                ],
                "themes": [
                    {
                        "id": "perm_theme",
                        "name": "Perm Theme",
                        "version": "1.0.0",
                        "artifact": "perm_theme.css",
                        "artifact_type": "css",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    async def _token_headers(name: str, perms: list[Permission]) -> dict[str, str]:
        resp = await admin_auth_client.post(
            "/api/v1/account/tokens", json={"name": name, "permissions": perms}
        )
        assert resp.status_code == 201, resp.text
        return {"Authorization": f"Bearer {resp.json()['token']}"}

    read_headers = await _token_headers("market-read", [Permission.MARKETPLACE_READ])
    manage_headers = await _token_headers(
        "market-manage", [Permission.MARKETPLACE_READ, Permission.MARKETPLACE_MANAGE]
    )
    delete_market_headers = await _token_headers(
        "market-delete", [Permission.MARKETPLACE_DELETE]
    )
    plugin_headers = await _token_headers(
        "plugin-only", [Permission.MARKETPLACE_READ, Permission.PLUGINS_MANAGE]
    )
    plugin_del_headers = await _token_headers(
        "plugin-delete", [Permission.PLUGINS_DELETE]
    )
    theme_headers = await _token_headers(
        "theme-only", [Permission.MARKETPLACE_READ, Permission.THEMES_MANAGE]
    )
    theme_del_headers = await _token_headers("theme-delete", [Permission.THEMES_DELETE])

    # marketplace:read can browse, cannot create sources.
    assert (
        await admin_auth_client.get("/api/v1/marketplace/sources", headers=read_headers)
    ).status_code == 200
    assert (
        await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            headers=read_headers,
            json={
                "name": "Denied Source",
                "source_type": "local",
                "mode": "catalog",
                "location": str(market_dir),
            },
        )
    ).status_code == 403

    # marketplace:manage can create & sync sources, cannot delete them.
    created = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        headers=manage_headers,
        json={
            "name": "Perm Market",
            "source_type": "local",
            "mode": "catalog",
            "location": str(market_dir),
        },
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["source"]["id"]
    assert (
        await admin_auth_client.delete(
            f"/api/v1/marketplace/sources/{source_id}", headers=manage_headers
        )
    ).status_code == 403

    # Plugin-only token cannot install a theme (explicit or unspecified kind).
    for body in (
        {"source_id": source_id, "plugin_id": "perm_theme", "kind": "theme"},
        {"source_id": source_id, "plugin_id": "perm_theme"},
    ):
        denied = await admin_auth_client.post(
            "/api/v1/marketplace/install", json=body, headers=plugin_headers
        )
        assert denied.status_code == 403, denied.text

    # Plugin-only token CAN install a plugin, but cannot delete it without plugins:delete.
    ok_plug = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "perm_plug", "kind": "plugin"},
        headers=plugin_headers,
    )
    assert ok_plug.status_code == 200, ok_plug.text
    assert (
        await admin_auth_client.delete(
            "/api/v1/plugins/perm_plug", headers=plugin_headers
        )
    ).status_code == 403

    # plugins:delete cannot purge credentials without credentials:delete (non-delegatable).
    assert (
        await admin_auth_client.delete(
            "/api/v1/plugins/perm_plug?purge_credentials=true",
            headers=plugin_del_headers,
        )
    ).status_code == 403
    assert (
        await admin_auth_client.delete(
            "/api/v1/plugins/perm_plug", headers=plugin_del_headers
        )
    ).status_code == 200

    # Theme-only token cannot install a plugin, CAN install/upgrade themes, cannot delete themes.
    denied_plug = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "perm_plug"},
        headers=theme_headers,
    )
    assert denied_plug.status_code == 403, denied_plug.text

    ok_theme = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "perm_theme", "kind": "theme"},
        headers=theme_headers,
    )
    assert ok_theme.status_code == 200, ok_theme.text

    assert (
        await admin_auth_client.post(
            "/api/v1/marketplace/perm_theme/upgrade",
            json={"kind": "theme"},
            headers=plugin_headers,
        )
    ).status_code == 403
    assert (
        await admin_auth_client.post(
            "/api/v1/marketplace/perm_theme/upgrade",
            json={"kind": "theme"},
            headers=theme_headers,
        )
    ).status_code == 200
    assert (
        await admin_auth_client.delete(
            "/api/v1/themes/perm_theme", headers=theme_headers
        )
    ).status_code == 403
    assert (
        await admin_auth_client.delete(
            "/api/v1/themes/perm_theme", headers=theme_del_headers
        )
    ).status_code == 200

    # marketplace:delete can delete the source.
    assert (
        await admin_auth_client.delete(
            f"/api/v1/marketplace/sources/{source_id}", headers=delete_market_headers
        )
    ).status_code == 200


async def test_provenance_cleanup_on_manual_overwrite_rename_and_ambiguous_kind(
    admin_auth_client, tmp_path
):
    local_dir = tmp_path / "prov_market"
    local_dir.mkdir()
    # Non-plugin helper package should be ignored by auto-discovery.
    helper_pkg = local_dir / "helper_pkg"
    helper_pkg.mkdir()
    (helper_pkg / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")

    (local_dir / "prov_plug.py").write_text(
        STANDALONE_TEMPLATE.format(version="1.0.0"), encoding="utf-8"
    )
    created = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Prov Source",
            "source_type": "local",
            "mode": "catalog",
            "location": str(local_dir),
        },
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["source"]["id"]
    assert created.json()["source"]["plugin_count"] == 1

    # Contradictory clear_token + token is rejected with 422.
    bad_patch = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{source_id}",
        json={"token": "abc", "clear_token": True},
    )
    assert bad_patch.status_code == 422

    # Install plugin, rename source, verify provenance source_name updates.
    inst = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "prov_plug"},
    )
    assert inst.status_code == 200, inst.text

    renamed = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{source_id}",
        json={"name": "Prov Source Renamed"},
    )
    assert renamed.status_code == 200
    plugins_list = await admin_auth_client.get("/api/v1/plugins")
    assert (
        plugins_list.json()["plugins"]["prov_plug"]["installed_source_name"]
        == "Prov Source Renamed"
    )

    # Manually uploading over the plugin clears stale marketplace provenance.
    manual_upload = await admin_auth_client.post(
        "/api/v1/plugins/upload?overwrite=true",
        files={
            "file": (
                "prov_plug.py",
                STANDALONE_TEMPLATE.format(version="9.9.9").encode("utf-8"),
                "text/x-python",
            )
        },
    )
    assert manual_upload.status_code == 200, manual_upload.text
    plugins_after = await admin_auth_client.get("/api/v1/plugins")
    assert plugins_after.json()["plugins"]["prov_plug"]["installed_source_id"] is None

    # Ambiguous plugin + theme with identical ID requires explicit kind.
    ambig_dir = tmp_path / "ambig_market"
    ambig_dir.mkdir()
    (ambig_dir / "shared_id.py").write_text(
        STANDALONE_TEMPLATE.format(version="1.0.0"), encoding="utf-8"
    )
    (ambig_dir / "shared_id.css").write_text(
        ':root[data-theme="shared_id"] { --bsm-accent: #112233; }\n', encoding="utf-8"
    )
    (ambig_dir / "catalog.json").write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "id": "shared_id",
                        "name": "Shared Plugin",
                        "version": "1.0.0",
                        "artifact": "shared_id.py",
                    }
                ],
                "themes": [
                    {
                        "id": "shared_id",
                        "name": "Shared Theme",
                        "version": "1.0.0",
                        "artifact": "shared_id.css",
                        "artifact_type": "css",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    ambig_src = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Ambig Source",
            "source_type": "local",
            "mode": "catalog",
            "location": str(ambig_dir),
        },
    )
    assert ambig_src.status_code == 201, ambig_src.text
    ambig_id = ambig_src.json()["source"]["id"]

    ambig_inst = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": ambig_id, "plugin_id": "shared_id"},
    )
    assert ambig_inst.status_code == 400
    assert "kind" in ambig_inst.text.lower()


async def test_default_marketplace_source_seeded_once_and_respects_deletion(
    admin_auth_client, app_context
):
    """First access seeds DMedina559/bsm-market; it cannot be deleted or retargeted, only disabled/enabled."""
    del app_context
    list_resp = await admin_auth_client.get("/api/v1/marketplace/sources")
    assert list_resp.status_code == 200, list_resp.text
    sources = list_resp.json()["sources"]
    assert len(sources) == 1
    default_src = sources[0]
    assert default_src["name"] == DEFAULT_MARKETPLACE_SOURCE_NAME
    assert default_src["source_type"] == "github"
    assert default_src["mode"] == "catalog"
    assert default_src["location"] == DEFAULT_MARKETPLACE_SOURCE_REPO
    assert default_src["enabled"] is True
    assert default_src["is_default"] is True

    # Deleting the default source is rejected; users disable it instead.
    del_resp = await admin_auth_client.delete(
        f"/api/v1/marketplace/sources/{default_src['id']}"
    )
    assert del_resp.status_code == 400, del_resp.text
    assert "disable" in del_resp.text.lower()

    # Retargeting the default source repository is also rejected.
    retarget_resp = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{default_src['id']}",
        json={"location": "other/repo"},
    )
    assert retarget_resp.status_code == 400, retarget_resp.text

    # Disabling and re-enabling the default source works cleanly.
    disable_resp = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{default_src['id']}",
        json={"enabled": False},
    )
    assert disable_resp.status_code == 200, disable_resp.text
    assert disable_resp.json()["source"]["enabled"] is False
    assert disable_resp.json()["source"]["is_default"] is True

    enable_resp = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{default_src['id']}",
        json={"enabled": True},
    )
    assert enable_resp.status_code == 200, enable_resp.text
    assert enable_resp.json()["source"]["enabled"] is True


async def test_marketplace_internet_connectivity_precheck(
    admin_auth_client, app_context, tmp_path, monkeypatch
):
    """Remote marketplace operations fail fast with 503 when offline; local & catalog refresh degrade gracefully."""

    async def _offline(*_args, **_kwargs):
        raise InternetConnectivityError("No internet connection detected.")

    monkeypatch.setattr(system_base, "check_internet_connectivity", _offline)

    # Creating a remote GitHub source with sync_immediately=True fails fast with 503.
    create_remote = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Offline GitHub",
            "source_type": "github",
            "mode": "catalog",
            "location": "DMedina559/bsm-market",
            "sync_immediately": True,
        },
    )
    assert create_remote.status_code == 503, create_remote.text

    # Creating a remote source with sync_immediately=False succeeds (no network needed).
    create_deferred = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Offline GitHub Deferred",
            "source_type": "github",
            "mode": "catalog",
            "location": "DMedina559/bsm-market",
            "sync_immediately": False,
        },
    )
    assert create_deferred.status_code == 201, create_deferred.text
    remote_id = create_deferred.json()["source"]["id"]

    # Explicit single-source sync on the remote source returns 503.
    sync_remote = await admin_auth_client.post(
        f"/api/v1/marketplace/sources/{remote_id}/sync"
    )
    assert sync_remote.status_code == 503, sync_remote.text

    # Local sources still work completely offline.
    local_dir = tmp_path / "offline_local"
    local_dir.mkdir()
    (local_dir / "offline_plug.py").write_text(
        STANDALONE_TEMPLATE.format(version="1.0.0"), encoding="utf-8"
    )
    create_local = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Offline Local",
            "source_type": "local",
            "mode": "catalog",
            "location": str(local_dir),
        },
    )
    assert create_local.status_code == 201, create_local.text

    # Batch sync skips remote sources cleanly (recording last_error) while syncing local sources.
    sync_all = await admin_auth_client.post("/api/v1/marketplace/sources/sync")
    assert sync_all.status_code == 200, sync_all.text
    by_name = {s["name"]: s for s in sync_all.json()["sources"]}
    assert by_name["Offline Local"]["last_error"] is None
    assert by_name["Offline GitHub Deferred"]["last_error"]
    assert "internet" in by_name["Offline GitHub Deferred"]["last_error"].lower()

    # Browsing the catalog does not fail offline and still returns the local plugin.
    catalog = await admin_auth_client.get("/api/v1/marketplace/catalog")
    assert catalog.status_code == 200, catalog.text
    ids = [item["plugin_id"] for item in catalog.json()["plugins"]]
    assert "offline_plug" in ids


async def test_credential_origin_binding_on_source_update(
    admin_auth_client, app_context
):
    """Changing an authenticated source's repo or origin requires clearing or replacing its token."""
    config_dir = app_context.settings.config_dir

    # Authenticated GitHub source (sync_immediately=False to avoid network calls).
    gh_create = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Bound GitHub",
            "source_type": "github",
            "mode": "catalog",
            "location": "example-org/bsm-plugins",
            "token": "ghp_original_secret",
            "sync_immediately": False,
        },
    )
    assert gh_create.status_code == 201, gh_create.text
    gh_id = gh_create.json()["source"]["id"]
    assert load_source_token(config_dir, gh_id) == "ghp_original_secret"

    # Changing repository without clearing or replacing token must be rejected.
    gh_retarget = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{gh_id}",
        json={"location": "evil/repo"},
    )
    assert gh_retarget.status_code == 400, gh_retarget.text
    assert load_source_token(config_dir, gh_id) == "ghp_original_secret"

    # Replacing token explicitly allows changing the repository.
    gh_replace = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{gh_id}",
        json={"location": "other/repo", "token": "ghp_new_secret"},
    )
    assert gh_replace.status_code == 200, gh_replace.text
    assert load_source_token(config_dir, gh_id) == "ghp_new_secret"

    # Authenticated HTTP catalog source (allow_insecure=True so localhost URL validates).
    http_create = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Bound HTTP",
            "source_type": "http_catalog",
            "mode": "catalog",
            "location": "http://127.0.0.1:8081/v1/catalog.json",
            "allow_insecure": True,
            "token": "bearer_original",
            "sync_immediately": False,
        },
    )
    assert http_create.status_code == 201, http_create.text
    http_id = http_create.json()["source"]["id"]

    # Same origin, different path: allowed while keeping token.
    same_origin = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{http_id}",
        json={"location": "http://127.0.0.1:8081/v2/catalog.json"},
    )
    assert same_origin.status_code == 200, same_origin.text
    assert load_source_token(config_dir, http_id) == "bearer_original"

    # Different origin (port changed) without clear_token/token: rejected.
    diff_origin = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{http_id}",
        json={"location": "http://127.0.0.1:9090/catalog.json"},
    )
    assert diff_origin.status_code == 400, diff_origin.text
    assert load_source_token(config_dir, http_id) == "bearer_original"

    # Different origin with clear_token=True: allowed and token deleted.
    diff_cleared = await admin_auth_client.patch(
        f"/api/v1/marketplace/sources/{http_id}",
        json={"location": "http://127.0.0.1:9090/catalog.json", "clear_token": True},
    )
    assert diff_cleared.status_code == 200, diff_cleared.text
    assert has_source_token(config_dir, http_id) is False


async def test_validated_resolver_blocks_rebinding_and_disallowed_hosts():
    """ValidatedResolver rejects restricted IPs and unapproved hosts at connection time."""

    class _FakeDelegate:
        def __init__(self, ips: list[str]) -> None:
            self._ips = ips

        async def resolve(self, host, port=0, family=0):
            return [
                {
                    "hostname": host,
                    "host": ip,
                    "port": port,
                    "family": family,
                    "proto": 0,
                    "flags": 0,
                }
                for ip in self._ips
            ]

        async def close(self) -> None:
            pass

    # Rebound to loopback -> rejected in standard mode.
    rebound_resolver = ValidatedResolver(delegate=_FakeDelegate(["127.0.0.1"]))
    with pytest.raises(UserInputError):
        await rebound_resolver.resolve("evil.example.com", 443)

    # Cloud metadata IP -> rejected even when allow_insecure_local=True.
    metadata_resolver = ValidatedResolver(
        allow_insecure_local=True, delegate=_FakeDelegate(["169.254.169.254"])
    )
    with pytest.raises(UserInputError):
        await metadata_resolver.resolve("metadata.local", 80)

    # Disallowed hostname -> rejected before connecting.
    host_restricted = ValidatedResolver(
        allowed_hosts={"api.github.com"},
        delegate=_FakeDelegate(["93.184.216.34"]),
    )
    with pytest.raises(UserInputError):
        await host_restricted.resolve("evil.example.com", 443)

    # Allowed host resolving to public IP -> permitted.
    resolved = await host_restricted.resolve("api.github.com", 443)
    assert len(resolved) == 1
    assert resolved[0]["host"] == "93.184.216.34"


async def test_batch_and_lazy_sync_probe_connectivity_once(
    admin_auth_client, app_context, monkeypatch
):
    """Batch and lazy catalog refreshes run check_internet_connectivity only once across multiple remote sources."""
    probe_calls = 0

    async def _online(*_args, **_kwargs):
        nonlocal probe_calls
        probe_calls += 1

    monkeypatch.setattr(system_base, "check_internet_connectivity", _online)

    # Stub GitHub provider fetch_catalog so no real HTTP traffic occurs.
    gh_provider = app_context.marketplace.get_provider("github")

    async def _fake_fetch(*_args, **_kwargs):
        from bedrock_server_manager.marketplace.models import SourceFetchResult

        return SourceFetchResult(entries=[], etag="etag-1")

    monkeypatch.setattr(gh_provider, "fetch_catalog", _fake_fetch)

    for idx in (1, 2):
        resp = await admin_auth_client.post(
            "/api/v1/marketplace/sources",
            json={
                "name": f"Remote Batch {idx}",
                "source_type": "github",
                "mode": "catalog",
                "location": f"example-org/repo-{idx}",
                "sync_immediately": False,
            },
        )
        assert resp.status_code == 201, resp.text

    # 1. Lazy catalog refresh across 2 stale remote sources probes connectivity exactly once.
    probe_calls = 0
    cat_resp = await admin_auth_client.get("/api/v1/marketplace/catalog")
    assert cat_resp.status_code == 200, cat_resp.text
    assert probe_calls == 1

    # 2. Explicit batch sync across 2 remote sources also probes connectivity exactly once.
    probe_calls = 0
    sync_resp = await admin_auth_client.post("/api/v1/marketplace/sources/sync")
    assert sync_resp.status_code == 200, sync_resp.text
    assert probe_calls == 1


async def test_mid_install_source_retarget_skips_stale_provenance(
    admin_auth_client, app_context, tmp_path, monkeypatch
):
    """If a source is retargeted mid-install, provenance is not attributed to the new target."""
    dir_a = tmp_path / "src_a"
    dir_b = tmp_path / "src_b"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "retarget_plug.py").write_text(
        STANDALONE_TEMPLATE.format(version="1.0.0"), encoding="utf-8"
    )
    (dir_b / "other_plug.py").write_text(
        STANDALONE_TEMPLATE.format(version="2.0.0"), encoding="utf-8"
    )

    create = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Retargetable Local",
            "source_type": "local",
            "mode": "catalog",
            "location": str(dir_a),
        },
    )
    assert create.status_code == 201, create.text
    source_id = create.json()["source"]["id"]

    # First install v1.0.0 normally so a tracked provenance record already exists.
    initial = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "retarget_plug"},
    )
    assert initial.status_code == 200, initial.text
    assert "retarget_plug" in await app_context.marketplace.list_installations()

    # Bump v1.1.0 in dir_a and sync so an overwrite/upgrade is ready.
    (dir_a / "retarget_plug.py").write_text(
        STANDALONE_TEMPLATE.format(version="1.1.0"), encoding="utf-8"
    )
    sync_a = await admin_auth_client.post(
        f"/api/v1/marketplace/sources/{source_id}/sync"
    )
    assert sync_a.status_code == 200, sync_a.text

    local_provider = app_context.marketplace.get_provider("local")
    orig_download = local_provider.download_artifact

    async def _download_and_retarget(source, entry, dest_dir, **kwargs):
        artifact = await orig_download(source, entry, dest_dir, **kwargs)
        # Retarget the source to dir_b while the download is in flight.
        await app_context.marketplace.update_source(source_id, location=str(dir_b))
        return artifact

    monkeypatch.setattr(local_provider, "download_artifact", _download_and_retarget)

    inst = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "retarget_plug", "overwrite": True},
    )
    assert inst.status_code == 200, inst.text

    # Existing stale provenance must be cleared (not left pointing to v1.0.0 or the retargeted source).
    installations = await app_context.marketplace.list_installations()
    assert "retarget_plug" not in installations


async def test_marketplace_upgrade_repairs_plugin_with_import_error_and_preserves_settings(
    admin_auth_client, app_context, tmp_path
):
    """Marketplace still advertises and applies updates for installed plugins in ERROR state."""
    plugin_template = '''"""Repairable marketplace plugin."""

from pydantic import BaseModel
from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase


class OwnCfg(BaseModel):
    theme: str = "default"


class RepairMarketPlugin(PluginBase):
    """Repairable marketplace plugin."""

    name = "Repair Market"
    version = "{version}"
    author = "BSM Dev"
    permissions = ["settings:read", "settings:manage", "servers:read", "servers:configure"]
    settings_model = OwnCfg
    global_settings_model = OwnCfg
    server_settings_model = OwnCfg

    def on_load(self):
        pass
'''
    local_dir = tmp_path / "repair_source"
    local_dir.mkdir()
    (local_dir / "repair_plug.py").write_text(
        plugin_template.format(version="1.0.0"), encoding="utf-8"
    )

    created = await admin_auth_client.post(
        "/api/v1/marketplace/sources",
        json={
            "name": "Repair Source",
            "source_type": "local",
            "mode": "catalog",
            "location": str(local_dir),
            "sync_immediately": True,
        },
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["source"]["id"]

    # Install v1.0.0, enable it, and save plugin/global/server settings
    inst = await admin_auth_client.post(
        "/api/v1/marketplace/install",
        json={"source_id": source_id, "plugin_id": "repair_plug", "enable": True},
    )
    assert inst.status_code == 200, inst.text
    assert inst.json()["enabled"] is True

    await app_context.server_service.register_or_update_server("srv_market_repair")
    loaded_plugin = app_context.plugin_manager.get_plugin("repair_plug")
    assert loaded_plugin is not None
    await loaded_plugin.set_plugin_settings({"theme": "dark"}, scope="plugin")
    await loaded_plugin.set_plugin_settings({"theme": "global_dark"}, scope="global")
    await loaded_plugin.set_plugin_settings(
        {"theme": "server_dark"}, scope="server", server_name="srv_market_repair"
    )

    # Simulate an incompatible/broken import on disk (e.g., after a BSM refactor)
    installed_path = app_context.plugin_manager.user_plugin_dir / "repair_plug.py"
    installed_path.write_text(
        "from bedrock_server_manager.removed_legacy_module import BrokenImport\n",
        encoding="utf-8",
    )
    await app_context.plugin_manager.reload()

    # GET /api/plugins still shows the plugin as installed, enabled, and in ERROR state
    statuses = await admin_auth_client.get("/api/v1/plugins")
    assert statuses.status_code == 200
    plug_info = statuses.json()["plugins"]["repair_plug"]
    assert plug_info["status"] == "ERROR"
    assert plug_info["enabled"] is True
    assert plug_info["version"] == "1.0.0"

    # Publish fixed v1.1.0 in the marketplace source and sync
    (local_dir / "repair_plug.py").write_text(
        plugin_template.format(version="1.1.0"), encoding="utf-8"
    )
    synced = await admin_auth_client.post(
        f"/api/v1/marketplace/sources/{source_id}/sync"
    )
    assert synced.status_code == 200, synced.text

    # Marketplace catalog must still report installed=True and update_available=True
    catalog = await admin_auth_client.get("/api/v1/marketplace/catalog")
    assert catalog.status_code == 200
    items = {p["plugin_id"]: p for p in catalog.json()["plugins"]}
    assert items["repair_plug"]["installed"] is True
    assert items["repair_plug"]["installed_version"] == "1.0.0"
    assert items["repair_plug"]["update_available"] is True

    # Upgrade repairs the plugin, preserves enabled=True, loads it, and keeps all settings
    upgraded = await admin_auth_client.post("/api/v1/marketplace/repair_plug/upgrade")
    assert upgraded.status_code == 200, upgraded.text
    assert upgraded.json()["version"] == "1.1.0"
    assert upgraded.json()["enabled"] is True
    assert app_context.plugin_manager.get_plugin_status("repair_plug") == "LOADED"
    assert app_context.state.settings.plugin_settings["repair_plug"] == {
        "theme": "dark"
    }
    assert app_context.state.settings.custom["repair_plug"] == {"theme": "global_dark"}
    assert app_context.state.servers.get("srv_market_repair").custom["repair_plug"] == {
        "theme": "server_dark"
    }


async def test_source_token_update_restores_previous_on_cancel(
    app_context, monkeypatch
):
    marketplace = app_context.marketplace
    source = await marketplace.create_source(
        name="Cancellation test",
        source_type="github",
        mode="catalog",
        location="example-org/example",
        token="initial-token",
        sync_immediately=False,
    )
    source_id = source["id"]
    from bedrock_server_manager.marketplace import service as marketplace_module

    original = marketplace_module.run_in_thread

    async def cancel_after_write(func, *args, **kwargs):
        result = await original(func, *args, **kwargs)
        if func == marketplace._credential_store.save_token and args[-1] == "new-token":
            raise asyncio.CancelledError
        return result

    monkeypatch.setattr(marketplace_module, "run_in_thread", cancel_after_write)
    with pytest.raises(asyncio.CancelledError):
        await marketplace.update_source(
            source_id, location="different-org/example", token="new-token"
        )
    assert (
        load_source_token(app_context.settings.config_dir, source_id) == "initial-token"
    )
    assert (await marketplace.get_source(source_id))["location"] == source["location"]


async def test_source_delete_restores_token_when_credential_removal_fails(
    app_context, monkeypatch
):
    marketplace = app_context.marketplace
    source = await marketplace.create_source(
        name="Delete rollback",
        source_type="github",
        mode="catalog",
        location="example-org/delete-test",
        token="delete-token",
        sync_immediately=False,
    )
    source_id = source["id"]
    from bedrock_server_manager.marketplace import service as marketplace_module

    original = marketplace_module.run_in_thread

    async def fail_after_delete(func, *args, **kwargs):
        result = await original(func, *args, **kwargs)
        if func == marketplace._credential_store.delete_token:
            raise OSError("credential removal failed")
        return result

    monkeypatch.setattr(marketplace_module, "run_in_thread", fail_after_delete)
    with pytest.raises(Exception, match="Database transaction failed"):
        await marketplace.delete_source(source_id)
    assert (
        load_source_token(app_context.settings.config_dir, source_id) == "delete-token"
    )
    assert (await marketplace.get_source(source_id))["id"] == source_id


async def test_source_credential_journal_recovers_uncommitted_and_committed_mutations(
    app_context, monkeypatch
):
    """Recover both sides of the database commit boundary using real private files."""
    from uuid import uuid4

    from sqlalchemy import text

    from bedrock_server_manager.marketplace import service as marketplace_module
    from bedrock_server_manager.marketplace.credentials import (
        CredentialMutation,
        read_credential_journals,
        save_source_token,
        write_credential_journal,
    )
    from bedrock_server_manager.marketplace.service import MarketplaceService

    marketplace = app_context.marketplace
    config_dir = app_context.settings.config_dir
    source = await marketplace.create_source(
        name="Journal test",
        source_type="github",
        mode="catalog",
        location="example-org/journal",
        token="old-token",
        sync_immediately=False,
    )
    source_id = source["id"]
    storage = app_context.storage
    async with storage.transaction(durable=True) as session:
        assert (await session.execute(text("PRAGMA synchronous"))).scalar_one() == 2
    async with storage.transaction() as session:
        assert (await session.execute(text("PRAGMA synchronous"))).scalar_one() == 1
        row = await storage.marketplace_repo.get_source(session, source_id)
        old_revision = row.credential_revision
    assert old_revision is not None

    # A process dies after staging a new token but before committing metadata.
    write_credential_journal(
        config_dir,
        source_id,
        CredentialMutation(
            True,
            old_revision,
            "old-token",
            True,
            uuid4().hex,
            "rolled-back-token",
        ),
    )
    save_source_token(config_dir, source_id, "rolled-back-token")
    restarted = MarketplaceService(app_context)
    await restarted.recover_credentials()
    assert load_source_token(config_dir, source_id) == "old-token"
    assert not read_credential_journals(config_dir)

    # A process dies after a token-only rotation commits but before journal cleanup.
    original_remove = marketplace_module.remove_credential_journal

    def fail_cleanup(*args):
        raise OSError("interrupted journal cleanup")

    monkeypatch.setattr(marketplace_module, "remove_credential_journal", fail_cleanup)
    with pytest.raises(OSError, match="interrupted journal cleanup"):
        await marketplace.update_source(source_id, token="committed-token")
    monkeypatch.setattr(
        marketplace_module, "remove_credential_journal", original_remove
    )
    assert source_id in read_credential_journals(config_dir)
    # Recovery uses the committed revision, not the unchanged has_credentials flag.
    await restarted.recover_credentials()
    assert load_source_token(config_dir, source_id) == "committed-token"
    assert not read_credential_journals(config_dir)

    # A transaction creating a new source rolls back before commit.
    orphan = uuid4().hex
    write_credential_journal(
        config_dir,
        orphan,
        CredentialMutation(
            False,
            None,
            None,
            True,
            uuid4().hex,
            "orphan-token",
        ),
    )
    save_source_token(config_dir, orphan, "orphan-token")
    await restarted.recover_credentials()
    assert load_source_token(config_dir, orphan) is None

    # Deletion commits but the cleanup step is interrupted.
    monkeypatch.setattr(marketplace_module, "remove_credential_journal", fail_cleanup)
    with pytest.raises(OSError, match="interrupted journal cleanup"):
        await restarted.delete_source(source_id)
    monkeypatch.setattr(
        marketplace_module, "remove_credential_journal", original_remove
    )
    await restarted.recover_credentials()
    assert load_source_token(config_dir, source_id) is None
    assert not read_credential_journals(config_dir)
