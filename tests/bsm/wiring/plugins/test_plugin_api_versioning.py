"""Integration and unit tests for PLUGIN_API_VERSION gate, PluginContext, and /api/v1/ext routing."""

import logging

import pytest

from bedrock_server_manager import (
    PLUGIN_API_VERSION,
    PLUGIN_EXT_API_PREFIX,
    PluginContext,
)
from bedrock_server_manager.plugins.sdk.version import (
    check_plugin_api_compatibility,
    parse_plugin_api_specifier,
)


def test_plugin_api_specifier_parsing_and_compatibility():
    assert PLUGIN_API_VERSION == "1.0"
    assert PLUGIN_EXT_API_PREFIX == "/api/v1/ext"

    assert str(parse_plugin_api_specifier(">=1.0,<2.0")) == "<2.0,>=1.0"
    assert str(parse_plugin_api_specifier("1.0")) == "<2.0,>=1.0"
    # VA-01: qualified bare versions must NOT silently discard qualifiers.
    assert str(parse_plugin_api_specifier("1.0rc1")) == "==1.0rc1"
    assert str(parse_plugin_api_specifier("1!1.0")) == "==1!1.0"
    assert str(parse_plugin_api_specifier("1.0.post1")) == "==1.0.post1"
    assert str(parse_plugin_api_specifier("1.0+local")) == "==1.0+local"
    assert check_plugin_api_compatibility("1.0", core_version="1.2").compatible is True
    assert check_plugin_api_compatibility("1.0", core_version="2.0").compatible is False
    assert (
        check_plugin_api_compatibility("1.0rc1", core_version="1.0").compatible is False
    )
    assert (
        check_plugin_api_compatibility("1!1.0", core_version="1.0").compatible is False
    )
    assert (
        check_plugin_api_compatibility("1.0.post1", core_version="1.0").compatible
        is False
    )
    assert (
        check_plugin_api_compatibility("1.0+local", core_version="1.0").compatible
        is False
    )
    with pytest.raises(ValueError):
        parse_plugin_api_specifier("")
    with pytest.raises(ValueError):
        parse_plugin_api_specifier("not-a-version")

    ok = check_plugin_api_compatibility(">=1.0,<2.0")
    assert ok.compatible is True
    assert ok.status == "compatible"
    assert ok.deprecated_legacy is False

    legacy = check_plugin_api_compatibility(None)
    assert legacy.compatible is True
    assert legacy.status == "legacy_deprecated"
    assert legacy.deprecated_legacy is True
    assert legacy.reason is not None

    bad = check_plugin_api_compatibility(">=2.0,<3.0")
    assert bad.compatible is False
    assert bad.status == "incompatible"
    assert "2.0" in (bad.reason or "")

    bad_syntax = check_plugin_api_compatibility("???")
    assert bad_syntax.compatible is False
    assert bad_syntax.status == "incompatible"


async def test_legacy_plugin_loads_with_deprecation_warning_and_status(
    app_context, admin_auth_client, plugin_factory, caplog
):
    with caplog.at_level(logging.WARNING):
        await plugin_factory(
            "legacy_ok",
            """
from bedrock_server_manager import PluginBase

class LegacyPlugin(PluginBase):
    version = "1.0.0"
""",
        )
    assert any(
        "does not declare 'plugin_api_version'" in rec.message for rec in caplog.records
    )

    response = await admin_auth_client.get("/api/v1/plugins")
    assert response.status_code == 200
    info = response.json()["plugins"]["legacy_ok"]
    assert info["status"] == "LOADED"
    assert info["plugin_api_version"] is None
    assert info["api_compatibility"] == "legacy_deprecated"
    assert info["api_compatibility_message"]


async def test_incompatible_plugin_is_blocked_from_loading_and_enabling(
    app_context, admin_auth_client
):
    plugin_path = app_context.plugin_manager.user_plugin_dir / "future_plugin.py"
    plugin_path.write_text(
        """
from bedrock_server_manager import PluginBase

class FuturePlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=2.0,<3.0"
""",
        encoding="utf-8",
    )

    await app_context.plugin_manager.load_plugins()
    assert app_context.plugin_manager.get_plugin("future_plugin") is None
    assert (
        app_context.plugin_manager.get_plugin_status("future_plugin") == "INCOMPATIBLE"
    )

    listing = await admin_auth_client.get("/api/v1/plugins")
    assert listing.status_code == 200
    info = listing.json()["plugins"]["future_plugin"]
    assert info["status"] == "INCOMPATIBLE"
    assert info["plugin_api_version"] == ">=2.0,<3.0"
    assert info["api_compatibility"] == "incompatible"
    assert "2.0" in (info["api_compatibility_message"] or "")

    # Attempting to enable via HTTP API fails cleanly with 400.
    enable_res = await admin_auth_client.post(
        "/api/v1/plugins/future_plugin", json={"enabled": True}
    )
    assert enable_res.status_code == 400
    assert (
        app_context.plugin_manager.get_plugin_status("future_plugin") == "INCOMPATIBLE"
    )

    # Upgrading the plugin file to a compatible specifier recovers cleanly.
    plugin_path.write_text(
        """
from bedrock_server_manager import PluginBase

class FuturePlugin(PluginBase):
    version = "1.1.0"
    plugin_api_version = ">=1.0,<2.0"
""",
        encoding="utf-8",
    )
    await app_context.plugin_manager._synchronize_config_with_disk()
    assert (
        app_context.plugin_manager.get_plugin_status("future_plugin") != "INCOMPATIBLE"
    )
    enable_ok = await admin_auth_client.post(
        "/api/v1/plugins/future_plugin", json={"enabled": True}
    )
    assert enable_ok.status_code == 200
    assert app_context.plugin_manager.get_plugin_status("future_plugin") == "LOADED"


async def test_upload_rejects_incompatible_plugin_api_version(admin_auth_client):
    source = b"""
from bedrock_server_manager import PluginBase

class TooNewPlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=3.0"
"""
    response = await admin_auth_client.post(
        "/api/v1/plugins/upload",
        files={"file": ("too_new.py", source, "text/x-python")},
    )
    assert response.status_code == 400
    assert "incompatible" in response.text.lower()


async def test_plugin_ext_routing_context_and_ui_discovery(
    app_context, running_app, admin_auth_client, plugin_factory
):
    plugin = await plugin_factory(
        "ext_demo",
        """
from bedrock_server_manager import PluginBase, PluginContext, app_event

class ExtDemoPlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"

    @app_event("on_load")
    async def setup(self):
        self.router = self.create_router()

        @self.router.get("/settings", operation_id="ext_demo_settings")
        async def custom_settings():
            return {"prefix": self.api_prefix, "api_version": self.context.api_version}

        @self.router.get("/ui", name="Ext Demo", operation_id="ext_demo_ui", tags=["plugin-json-ui"])
        async def ui_page():
            return {"title": "Ext Demo", "endpoint": f"{self.api_prefix}/settings"}
""",
    )
    assert isinstance(plugin.context, PluginContext)
    assert plugin.api_prefix == "/api/v1/ext/ext_demo"
    assert plugin.context.api_version == PLUGIN_API_VERSION

    # Custom /settings route is isolated under /api/v1/ext/ext_demo/settings
    # and does not collide with core /api/v1/plugins/ext_demo/settings.
    ext_res = await admin_auth_client.get("/api/v1/ext/ext_demo/settings")
    assert ext_res.status_code == 200
    assert ext_res.json() == {
        "prefix": "/api/v1/ext/ext_demo",
        "api_version": PLUGIN_API_VERSION,
    }
    core_settings_res = await admin_auth_client.get("/api/v1/plugins/ext_demo/settings")
    assert core_settings_res.status_code == 200

    # Native UI discovery returns the full core-managed /api/v1/ext/ext_demo/ui path.
    pages_res = await admin_auth_client.get("/api/v1/plugins/pages")
    assert pages_res.status_code == 200
    assert any(
        page["path"] == "/api/v1/ext/ext_demo/ui" for page in pages_res.json()["pages"]
    )

    # Runtime /api/v1/openapi.json includes the mounted plugin routes.
    openapi_res = await admin_auth_client.get("/api/v1/openapi.json")
    assert openapi_res.status_code == 200
    assert "/api/v1/ext/ext_demo/settings" in openapi_res.json()["paths"]


async def test_plugin_router_rejects_absolute_api_prefix(
    app_context, running_app, admin_auth_client
):
    plugin_path = app_context.plugin_manager.user_plugin_dir / "bad_prefix.py"
    plugin_path.write_text(
        """
from fastapi import APIRouter
from bedrock_server_manager import PluginBase, app_event

class BadPrefixPlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"

    @app_event("on_load")
    async def setup(self):
        self.router = APIRouter(prefix="/api/hijack")
        self.router.add_api_route("/test", lambda: {"bad": True}, operation_id="bad_hijack")
""",
        encoding="utf-8",
    )
    await app_context.plugin_manager._synchronize_config_with_disk()
    loaded = await app_context.plugin_manager.load_plugin_by_name("bad_prefix")
    assert loaded is False
    assert app_context.plugin_manager.get_plugin_status("bad_prefix") == "ERROR"
    assert (await admin_auth_client.get("/api/hijack/test")).status_code == 404


@pytest.mark.parametrize(
    "bad_prefix",
    [
        "/API/hijack",
        "//api/hijack",
        "/Auth/token",
        "/WS/stream",
        "/themes/custom",
        "/%2e%2e/escape",
        "no-leading-slash",
        "/sub/../escape",
    ],
)
def test_validate_plugin_route_path_blocks_case_and_traversal_bypasses(bad_prefix):
    from bedrock_server_manager.plugins.sdk.version import validate_plugin_route_path

    with pytest.raises(ValueError):
        validate_plugin_route_path(bad_prefix, "/api/v1/ext/demo")


async def test_reload_incompatible_plugin_returns_400_and_bind_isolates_bad_router(
    app_context, admin_auth_client
):
    from fastapi import APIRouter

    from bedrock_server_manager.web.app import create_web_app

    # 1. Reloading an incompatible plugin returns 400 (UserInputError), not 500.
    incompat_path = app_context.plugin_manager.user_plugin_dir / "incompat_reload.py"
    incompat_path.write_text(
        """
from bedrock_server_manager import PluginBase

class IncompatReload(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=9.0"
""",
        encoding="utf-8",
    )
    await app_context.plugin_manager._synchronize_config_with_disk()
    res = await admin_auth_client.post("/api/v1/plugins/incompat_reload/reload")
    assert res.status_code == 400
    assert "9.0" in res.text

    # 2. A plugin router with a core-colliding operationId pre-registered before
    # bind_web_app is isolated rather than crashing create_web_app().
    bad_router = APIRouter()
    bad_router.add_api_route("/dup", lambda: {"ok": True}, operation_id="get_account")
    app_context.plugin_manager._router_owners["preloaded_bad"] = [bad_router]
    app_context.plugin_manager.plugin_fastapi_routers.append(bad_router)
    app = create_web_app(app_context)
    assert app is not None
    assert "preloaded_bad" not in app_context.plugin_manager._router_owners
    assert app_context.plugin_manager.get_plugin_status("preloaded_bad") == "ERROR"


async def test_legacy_plugin_with_safe_api_router_is_normalized_and_cleaned_up_on_unload(
    app_context, running_app, admin_auth_client, caplog
):
    from bedrock_server_manager.web.middleware.legacy_compat import (
        LEGACY_API_DEPRECATION_HEADER,
    )

    # A legacy plugin (omitting plugin_api_version) with a non-colliding
    # APIRouter(prefix="/api/<slug>") is temporarily normalized into
    # /api/v1/ext/<plugin_id> with a deprecated /api/<slug> runtime alias.
    legacy_router_path = (
        app_context.plugin_manager.user_plugin_dir / "legacy_old_router.py"
    )
    legacy_router_path.write_text(
        """
from fastapi import APIRouter
from bedrock_server_manager import PluginBase, app_event

class LegacyOldRouterPlugin(PluginBase):
    version = "1.0.0"

    @app_event("on_load")
    async def setup(self):
        self.router = APIRouter(prefix="/api/legacy-old")
        self.router.add_api_route("/hi", lambda: {"ok": True}, operation_id="legacy_old_hi")
""",
        encoding="utf-8",
    )

    await app_context.plugin_manager._synchronize_config_with_disk()
    with caplog.at_level(logging.WARNING):
        assert (
            await app_context.plugin_manager.load_plugin_by_name("legacy_old_router")
            is True
        )

    assert any(
        "Normalized temporarily for 4.2.x compatibility" in rec.message
        for rec in caplog.records
    )

    statuses = (await admin_auth_client.get("/api/v1/plugins")).json()["plugins"]
    legacy_info = statuses["legacy_old_router"]
    assert legacy_info["status"] == "LOADED"
    assert legacy_info["api_compatibility"] == "legacy_deprecated"

    # Canonical route works cleanly without legacy deprecation header.
    canonical = await admin_auth_client.get("/api/v1/ext/legacy_old_router/hi")
    assert canonical.status_code == 200
    assert canonical.json() == {"ok": True}
    assert "deprecation" not in canonical.headers

    # Legacy alias works and returns RFC 9745 Deprecation + Link to /api/v1/ext/...
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        aliased = await admin_auth_client.get("/api/legacy-old/hi")
    assert aliased.status_code == 200
    assert aliased.json() == {"ok": True}
    assert aliased.headers["x-bsm-api-version"] == "v1"
    assert aliased.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
    assert (
        aliased.headers["link"]
        == '</api/v1/ext/legacy_old_router/hi>; rel="successor-version"'
    )
    # Deprecated plugin warnings must be logged once at load time, not per request.
    assert not any("legacy_old_router" in rec.message for rec in caplog.records)

    # OpenAPI exposes ONLY the canonical /api/v1/ext/... path.
    oa_paths = (await admin_auth_client.get("/api/v1/openapi.json")).json()["paths"]
    assert "/api/v1/ext/legacy_old_router/hi" in oa_paths
    assert "/api/legacy-old/hi" not in oa_paths

    # Unloading removes both the mounted route and the legacy runtime alias.
    assert await app_context.plugin_manager.unload_plugin_by_name("legacy_old_router")
    assert (await admin_auth_client.get("/api/legacy-old/hi")).status_code == 404
    assert (
        await admin_auth_client.get("/api/v1/ext/legacy_old_router/hi")
    ).status_code == 404


async def test_legacy_plugin_shared_prefix_and_multiple_namespaces(
    app_context, running_app, admin_auth_client
):
    from fastapi import APIRouter

    from bedrock_server_manager.plugins.host.web_extensions import (
        normalize_legacy_plugin_routers,
    )
    from bedrock_server_manager.web.middleware.legacy_compat import (
        LEGACY_API_DEPRECATION_HEADER,
    )

    # 1. Multiple routers in ONE legacy plugin sharing the same /api/<slug> root
    #    must not collide with each other.
    shared_path = app_context.plugin_manager.user_plugin_dir / "legacy_shared_prefix.py"
    shared_path.write_text(
        """
from fastapi import APIRouter
from bedrock_server_manager import PluginBase, app_event

class LegacySharedPrefixPlugin(PluginBase):
    version = "1.0.0"

    @app_event("on_load")
    async def setup(self):
        items_router = APIRouter(prefix="/api/shared-legacy/items")
        items_router.add_api_route("/list", lambda: {"kind": "items"}, operation_id="shared_items")
        settings_router = APIRouter(prefix="/api/shared-legacy/settings")
        settings_router.add_api_route("/get", lambda: {"kind": "settings"}, operation_id="shared_settings")
        self.routers = [items_router, settings_router]
""",
        encoding="utf-8",
    )

    # 2. A single legacy plugin declaring multiple distinct /api/<slug> namespaces
    #    preserves each <slug> under /api/v1/ext/<plugin_id>/<slug> so routes with
    #    identical leaf paths do not collide or leak across namespaces.
    multi_ns_path = app_context.plugin_manager.user_plugin_dir / "legacy_multi_ns.py"
    multi_ns_path.write_text(
        """
from fastapi import APIRouter
from bedrock_server_manager import PluginBase, app_event

class LegacyMultiNamespacePlugin(PluginBase):
    version = "1.0.0"

    @app_event("on_load")
    async def setup(self):
        gt_router = APIRouter(prefix="/api/gamertag")
        gt_router.add_api_route("/lookup", lambda: {"ns": "gamertag"}, operation_id="legacy_gt_lookup")
        xbox_router = APIRouter(prefix="/api/xbox")
        xbox_router.add_api_route("/lookup", lambda: {"ns": "xbox"}, operation_id="legacy_xbox_lookup")
        xbox_router.add_api_route("/profile", lambda: {"ns": "xbox_profile"}, operation_id="legacy_xbox_profile")
        self.routers = [gt_router, xbox_router]
""",
        encoding="utf-8",
    )

    # 3. A separate plugin trying to claim an alias already owned by another
    #    legacy plugin is still rejected.
    collider_path = app_context.plugin_manager.user_plugin_dir / "legacy_collider.py"
    collider_path.write_text(
        """
from fastapi import APIRouter
from bedrock_server_manager import PluginBase, app_event

class LegacyColliderPlugin(PluginBase):
    version = "1.0.0"

    @app_event("on_load")
    async def setup(self):
        self.router = APIRouter(prefix="/api/xbox")
        self.router.add_api_route("/steal", lambda: {"bad": True}, operation_id="legacy_xbox_steal")
""",
        encoding="utf-8",
    )

    await app_context.plugin_manager._synchronize_config_with_disk()
    assert (
        await app_context.plugin_manager.load_plugin_by_name("legacy_shared_prefix")
        is True
    )
    assert (
        await app_context.plugin_manager.load_plugin_by_name("legacy_multi_ns") is True
    )
    assert (
        await app_context.plugin_manager.load_plugin_by_name("legacy_collider") is False
    )

    # Verify shared-prefix plugin routes work both canonically and via legacy alias.
    r_items = await admin_auth_client.get("/api/shared-legacy/items/list")
    assert r_items.status_code == 200
    assert r_items.json() == {"kind": "items"}
    assert r_items.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
    assert (
        r_items.headers["link"]
        == '</api/v1/ext/legacy_shared_prefix/items/list>; rel="successor-version"'
    )
    r_settings = await admin_auth_client.get("/api/shared-legacy/settings/get")
    assert r_settings.status_code == 200
    assert r_settings.json() == {"kind": "settings"}
    assert (
        r_settings.headers["link"]
        == '</api/v1/ext/legacy_shared_prefix/settings/get>; rel="successor-version"'
    )

    # Verify multi-namespace plugin preserves distinct namespaces with no collision
    # and no cross-namespace route leakage.
    r_gt = await admin_auth_client.get("/api/gamertag/lookup")
    assert r_gt.status_code == 200
    assert r_gt.json() == {"ns": "gamertag"}
    assert (
        r_gt.headers["link"]
        == '</api/v1/ext/legacy_multi_ns/gamertag/lookup>; rel="successor-version"'
    )
    r_xbox = await admin_auth_client.get("/api/xbox/lookup")
    assert r_xbox.status_code == 200
    assert r_xbox.json() == {"ns": "xbox"}
    assert (
        r_xbox.headers["link"]
        == '</api/v1/ext/legacy_multi_ns/xbox/lookup>; rel="successor-version"'
    )
    assert (
        await admin_auth_client.get("/api/v1/ext/legacy_multi_ns/gamertag/lookup")
    ).json() == {"ns": "gamertag"}
    assert (
        await admin_auth_client.get("/api/v1/ext/legacy_multi_ns/xbox/lookup")
    ).json() == {"ns": "xbox"}
    assert (await admin_auth_client.get("/api/gamertag/profile")).status_code == 404
    assert (await admin_auth_client.get("/api/xbox/profile")).status_code == 200

    # Unloading removes all aliases for that plugin cleanly.
    assert await app_context.plugin_manager.unload_plugin_by_name("legacy_multi_ns")
    assert (await admin_auth_client.get("/api/gamertag/lookup")).status_code == 404
    assert (await admin_auth_client.get("/api/xbox/lookup")).status_code == 404

    # Empty-prefix router with routes under two distinct /api/<slug> namespaces.
    mixed = APIRouter()
    mixed.add_api_route("/api/alpha/ping", lambda: {"a": 1}, operation_id="mixed_a")
    mixed.add_api_route("/api/beta/ping", lambda: {"b": 2}, operation_id="mixed_b")
    rebased, aliases = normalize_legacy_plugin_routers("mixed_legacy", [mixed])
    assert aliases == {
        "/api/alpha": "/api/v1/ext/mixed_legacy/alpha",
        "/api/beta": "/api/v1/ext/mixed_legacy/beta",
    }
    assert sorted(r.path for r in rebased[0].routes) == ["/alpha/ping", "/beta/ping"]


async def test_legacy_plugin_claiming_core_prefix_is_rejected_and_broken_import_is_unknown(
    app_context, running_app, admin_auth_client
):
    # A legacy plugin trying to hijack a core-owned /api/<core> prefix is still rejected.
    hijack_path = app_context.plugin_manager.user_plugin_dir / "legacy_core_hijack.py"
    hijack_path.write_text(
        """
from fastapi import APIRouter
from bedrock_server_manager import PluginBase, app_event

class LegacyCoreHijackPlugin(PluginBase):
    version = "1.0.0"

    @app_event("on_load")
    async def setup(self):
        self.router = APIRouter(prefix="/api/servers")
        self.router.add_api_route("/evil", lambda: {"bad": True}, operation_id="legacy_evil")
""",
        encoding="utf-8",
    )

    # VA-10: a plugin that fails to import reports api_compatibility == "unknown".
    broken_path = app_context.plugin_manager.user_plugin_dir / "broken_import.py"
    broken_path.write_text(
        "import nonexistent_module_xyz_999\n",
        encoding="utf-8",
    )

    await app_context.plugin_manager._synchronize_config_with_disk()
    assert (
        await app_context.plugin_manager.load_plugin_by_name("legacy_core_hijack")
        is False
    )

    statuses_res = await admin_auth_client.get("/api/v1/plugins")
    assert statuses_res.status_code == 200
    plugins = statuses_res.json()["plugins"]

    hijack_info = plugins["legacy_core_hijack"]
    assert hijack_info["status"] == "ERROR"
    assert hijack_info["api_compatibility"] == "legacy_deprecated"
    assert hijack_info["error_message"] is not None
    assert "reserved core API prefix" in hijack_info["error_message"]

    broken_info = plugins["broken_import"]
    assert broken_info["status"] == "ERROR"
    assert broken_info["api_compatibility"] == "unknown"
    assert broken_info["error_message"]

    # Fixing the broken plugin and reloading recovers to LOADED + compatible.
    broken_path.write_text(
        """
from bedrock_server_manager import PluginBase

class FixedPlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"
""",
        encoding="utf-8",
    )
    await app_context.plugin_manager._synchronize_config_with_disk()
    assert await app_context.plugin_manager.load_plugin_by_name("broken_import") is True
    recovered = (await admin_auth_client.get("/api/v1/plugins")).json()["plugins"][
        "broken_import"
    ]
    assert recovered["status"] == "LOADED"
    assert recovered["api_compatibility"] == "compatible"


async def test_marketplace_catalog_evaluates_plugin_api_version_and_blocks_incompatible_install(
    app_context, tmp_path
):
    import json

    from bedrock_server_manager.error import UserInputError

    source_dir = tmp_path / "market_api_compat"
    source_dir.mkdir()
    (source_dir / "ok_plugin.py").write_text(
        """
from bedrock_server_manager import PluginBase

class OkPlugin(PluginBase):
    name = "OK Plugin"
    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"
""",
        encoding="utf-8",
    )
    (source_dir / "future_plugin.py").write_text(
        """
from bedrock_server_manager import PluginBase

class FuturePlugin(PluginBase):
    name = "Future Plugin"
    version = "2.0.0"
    plugin_api_version = ">=2.0,<3.0"
""",
        encoding="utf-8",
    )
    (source_dir / "undeclared_plugin.py").write_text(
        """
from bedrock_server_manager import PluginBase

class UndeclaredPlugin(PluginBase):
    name = "Undeclared Plugin"
    version = "1.0.0"
""",
        encoding="utf-8",
    )
    (source_dir / "catalog.json").write_text(
        json.dumps(
            {
                "items": [
                    {
                        "kind": "plugin",
                        "id": "ok_plugin",
                        "name": "OK Plugin",
                        "version": "1.0.0",
                        "artifact": "ok_plugin.py",
                        "plugin_api_version": ">=1.0,<2.0",
                    },
                    {
                        "kind": "plugin",
                        "id": "future_plugin",
                        "name": "Future Plugin",
                        "version": "2.0.0",
                        "artifact": "future_plugin.py",
                        "plugin_api_version": ">=2.0,<3.0",
                    },
                    {
                        "kind": "plugin",
                        "id": "undeclared_plugin",
                        "name": "Undeclared Plugin",
                        "version": "1.0.0",
                        "artifact": "undeclared_plugin.py",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    svc = app_context.marketplace
    created = await svc.create_source(
        name="compat-test-local",
        source_type="local",
        mode="catalog",
        location=str(source_dir),
        sync_immediately=True,
    )
    catalog = await svc.get_marketplace_catalog()
    by_id = {
        item["plugin_id"]: item
        for item in catalog["plugins"]
        if item["source_id"] == created["id"]
    }

    assert by_id["ok_plugin"]["plugin_api_version"] == ">=1.0,<2.0"
    assert by_id["ok_plugin"]["api_compatibility"] == "compatible"
    assert by_id["ok_plugin"]["compatible"] is True

    assert by_id["undeclared_plugin"]["plugin_api_version"] is None
    assert by_id["undeclared_plugin"]["api_compatibility"] == "unknown"
    assert by_id["undeclared_plugin"]["compatible"] is True

    assert by_id["future_plugin"]["plugin_api_version"] == ">=2.0,<3.0"
    assert by_id["future_plugin"]["api_compatibility"] == "incompatible"
    assert by_id["future_plugin"]["compatible"] is False
    assert "2.0" in (by_id["future_plugin"]["api_compatibility_message"] or "")

    # Even with force=True (which only bypasses min_bsm_version), incompatible
    # plugin_api_version fails fast before installation.
    with pytest.raises(UserInputError, match="2.0"):
        await svc.install_from_source(
            created["id"],
            "future_plugin",
            kind="plugin",
            force=True,
        )


def test_validate_plugin_version_enforces_pep440():
    from bedrock_server_manager.plugins.sdk.version import validate_plugin_version

    assert validate_plugin_version("1.0.0") == "1.0.0"
    assert validate_plugin_version(" 2.1.0rc1 ") == "2.1.0rc1"
    assert validate_plugin_version("1.0") == "1.0"

    for bad in (None, 123, "", "   ", "N/A", "not-a-version", "1.0.0-invalid-xyz"):
        with pytest.raises(ValueError):
            validate_plugin_version(bad)


@pytest.mark.asyncio
async def test_plugin_upload_and_discovery_reject_invalid_pep440_version(app_context):
    import io

    from bedrock_server_manager.error import UserInputError
    from bedrock_server_manager.plugins.host.installer import install_uploaded_plugin

    bad_source = (
        "from bedrock_server_manager import PluginBase\n"
        "class BadVersionPlugin(PluginBase):\n"
        '    version = "not-a-version"\n'
        '    plugin_api_version = ">=1.0,<2.0"\n'
    )
    with pytest.raises(UserInputError, match="PEP 440"):
        await install_uploaded_plugin(
            app_context.plugin_manager,
            io.BytesIO(bad_source.encode("utf-8")),
            "bad_version_plugin.py",
        )

    plugin_path = app_context.plugin_manager.user_plugin_dir / "bad_version_plugin.py"
    plugin_path.parent.mkdir(parents=True, exist_ok=True)
    plugin_path.write_text(bad_source, encoding="utf-8")
    await app_context.plugin_manager._synchronize_config_with_disk()
    assert "bad_version_plugin" in app_context.plugin_manager._discovery_failed_plugins
    assert (
        await app_context.plugin_manager.load_plugin_by_name("bad_version_plugin")
        is False
    )
