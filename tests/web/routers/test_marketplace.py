"""Integration and unit tests for plugin marketplace sources, providers, and API."""

from __future__ import annotations

import hashlib
import io
import json
from zipfile import ZipFile

import pytest
from aiohttp import web

from bedrock_server_manager.error import UserInputError
from bedrock_server_manager.marketplace.credentials import (
    has_source_token,
    load_source_token,
)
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

STANDALONE_TEMPLATE = '''"""Sample marketplace plugin."""

from bedrock_server_manager.plugins.plugin_base import PluginBase


class MarketSamplePlugin(PluginBase):
    """Marketplace sample plugin."""

    name = "Market Sample"
    version = "{version}"
    author = "BSM Dev"

    def on_load(self):
        pass
'''

PACKAGE_INIT_TEMPLATE = '''"""Sample marketplace package plugin."""

from bedrock_server_manager.plugins.plugin_base import PluginBase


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
        "/api/marketplace/sources",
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
        "/api/marketplace/sources",
        json={
            "name": "Local Dev",
            "source_type": "local",
            "mode": "catalog",
            "location": str(local_dir),
        },
    )
    assert dup_src.status_code == 409

    # Browse marketplace
    market = await admin_auth_client.get("/api/marketplace/catalog")
    assert market.status_code == 200
    plugins = {p["plugin_id"]: p for p in market.json()["plugins"]}
    assert set(plugins) == {"market_sample", "market_pkg"}
    assert plugins["market_sample"]["version"] == "1.0.0"
    assert plugins["market_sample"]["installed"] is False
    assert plugins["market_pkg"]["artifact_type"] == "directory"

    # Install standalone plugin from source
    inst = await admin_auth_client.post(
        "/api/marketplace/install",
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
        "/api/marketplace/install",
        json={"source_id": source_id, "plugin_id": "market_sample"},
    )
    assert dup_inst.status_code == 409

    # Install package directory plugin (repacked as zip internally)
    inst_pkg = await admin_auth_client.post(
        "/api/marketplace/install",
        json={"source_id": source_id, "plugin_id": "market_pkg"},
    )
    assert inst_pkg.status_code == 200, inst_pkg.text
    assert inst_pkg.json()["plugin_type"] == "package"

    # Provenance appears in GET /api/plugins
    listed = await admin_auth_client.get("/api/plugins")
    assert listed.status_code == 200
    sample_info = listed.json()["plugins"]["market_sample"]
    assert sample_info["installed_source_id"] == source_id
    assert sample_info["installed_source_name"] == "Local Dev"
    assert sample_info["installed_sha256"] == inst_body["sha256"]

    # Bump version in local source and sync -> update_available becomes True
    (local_dir / "market_sample.py").write_text(
        STANDALONE_TEMPLATE.format(version="2.0.0"), encoding="utf-8"
    )
    synced = await admin_auth_client.post(f"/api/marketplace/sources/{source_id}/sync")
    assert synced.status_code == 200

    market_after = await admin_auth_client.get("/api/marketplace/catalog")
    plugins_after = {p["plugin_id"]: p for p in market_after.json()["plugins"]}
    assert plugins_after["market_sample"]["installed"] is True
    assert plugins_after["market_sample"]["installed_version"] == "1.0.0"
    assert plugins_after["market_sample"]["update_available"] is True

    # 1-click upgrade
    upgraded = await admin_auth_client.post("/api/marketplace/market_sample/upgrade")
    assert upgraded.status_code == 200, upgraded.text
    assert upgraded.json()["version"] == "2.0.0"

    # After upgrade, update_available is False
    market_upgraded = await admin_auth_client.get("/api/marketplace/catalog")
    plugins_up = {p["plugin_id"]: p for p in market_upgraded.json()["plugins"]}
    assert plugins_up["market_sample"]["update_available"] is False
    assert plugins_up["market_sample"]["installed_version"] == "2.0.0"

    # Deleting the user plugin clears provenance
    deleted_plugin = await admin_auth_client.delete("/api/plugins/market_sample")
    assert deleted_plugin.status_code == 200
    listed_after_del = await admin_auth_client.get("/api/plugins")
    assert "market_sample" not in listed_after_del.json()["plugins"]

    # Update & delete source
    patched = await admin_auth_client.patch(
        f"/api/marketplace/sources/{source_id}",
        json={"name": "Local Dev Renamed", "enabled": False},
    )
    assert patched.status_code == 200
    assert patched.json()["source"]["name"] == "Local Dev Renamed"
    assert patched.json()["source"]["enabled"] is False

    deleted_src = await admin_auth_client.delete(
        f"/api/marketplace/sources/{source_id}"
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
        "/api/marketplace/sources",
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
        "/api/marketplace/install",
        json={"source_id": source_id, "plugin_id": "compat_plugin"},
    )
    assert blocked.status_code == 400
    assert "99.0.0" in blocked.text

    # Succeeds with force=True (and verifies good SHA-256)
    forced = await admin_auth_client.post(
        "/api/marketplace/install",
        json={"source_id": source_id, "plugin_id": "compat_plugin", "force": True},
    )
    assert forced.status_code == 200
    assert forced.json()["sha256"] == good_sha

    # Bad SHA-256 is rejected
    bad = await admin_auth_client.post(
        "/api/marketplace/install",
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
            "/api/marketplace/sources",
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
            "/api/marketplace/install",
            json={"source_id": source_id, "plugin_id": "private_rel"},
        )
        assert inst.status_code == 200, inst.text
        assert inst.json()["version"] == "3.1.0"
        assert redirect_auth_headers == [None]

        # Clear token via PATCH
        cleared = await admin_auth_client.patch(
            f"/api/marketplace/sources/{source_id}",
            json={"clear_token": True},
        )
        assert cleared.status_code == 200
        assert cleared.json()["source"]["has_credentials"] is False
        assert has_source_token(app_context.settings.config_dir, source_id) is False

        # 2. Branch/zipball fallback repo
        branch_src = await admin_auth_client.post(
            "/api/marketplace/sources",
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
            "/api/marketplace/install",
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
        "/api/marketplace/sources",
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
            "/api/marketplace/sources",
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
            "/api/marketplace/sources",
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
            "/api/marketplace/sources",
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
            "/api/marketplace/install",
            json={
                "source_id": source_id,
                "plugin_id": "http_sample",
                "enable": True,
            },
        )
        assert inst.status_code == 200, inst.text
        assert inst.json()["enabled"] is True
        assert inst.json()["sha256"] == plugin_sha

        market = await admin_auth_client.get("/api/marketplace/catalog")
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
    (themes_dir / "amethyst_test.css").write_text(css_v1, encoding="utf-8")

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
        "/api/marketplace/sources",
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
    market = await admin_auth_client.get("/api/marketplace/catalog?kind=theme")
    assert market.status_code == 200
    items = market.json()["plugins"]
    assert len(items) == 1
    assert items[0]["kind"] == "theme"
    assert items[0]["plugin_id"] == "amethyst_test"
    assert items[0]["installed"] is False

    # Install theme
    inst = await admin_auth_client.post(
        "/api/marketplace/install",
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
    themes_resp = await admin_auth_client.get("/api/themes")
    assert "amethyst_test" in themes_resp.json()["themes"]

    # Bump theme to v2.0.0, sync, verify update_available, and upgrade
    (themes_dir / "amethyst_test.css").write_text(css_v2, encoding="utf-8")
    catalog["items"][0]["version"] = "2.0.0"
    catalog["items"][0]["sha256"] = hashlib.sha256(css_v2.encode("utf-8")).hexdigest()
    (market_dir / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    await admin_auth_client.post(f"/api/marketplace/sources/{source_id}/sync")

    market_v2 = await admin_auth_client.get("/api/marketplace/catalog?kind=theme")
    assert market_v2.json()["plugins"][0]["update_available"] is True

    upgraded = await admin_auth_client.post(
        "/api/marketplace/amethyst_test/upgrade",
        json={"kind": "theme"},
    )
    assert upgraded.status_code == 200, upgraded.text
    assert upgraded.json()["version"] == "2.0.0"

    # Delete theme clears provenance
    deleted = await admin_auth_client.delete("/api/themes/amethyst_test")
    assert deleted.status_code == 200
    market_after_del = await admin_auth_client.get(
        "/api/marketplace/catalog?kind=theme"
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
        "/api/marketplace/sources",
        json={
            "name": "Broken Market",
            "source_type": "local",
            "mode": "catalog",
            "location": str(bad_dir),
        },
    )
    assert bad_resp.status_code == 400

    sources = await admin_auth_client.get("/api/marketplace/sources")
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
        "/api/marketplace/sources",
        json={
            "name": "Palette Market",
            "source_type": "local",
            "mode": "catalog",
            "location": str(ok_dir),
        },
    )
    assert created.status_code == 201, created.text
    market = await admin_auth_client.get("/api/marketplace/catalog?kind=theme")
    items = market.json()["plugins"]
    assert len(items) == 1
    assert items[0]["preview_colors"] == {
        "dark": ["#0f0b16", "#181223", "#221a32", "#c28aea"],
        "light": ["#f2f0f7", "#fcfcfd", "#e3ddee", "#47136c"],
    }
