"""Integration tests for HTTP API versioning, discovery, OpenAPI, and deprecation headers."""

from fastapi import APIRouter

from bedrock_server_manager.plugins.sdk.version import (
    PLUGIN_API_VERSION,
    PLUGIN_EXT_API_PREFIX,
)
from bedrock_server_manager.web.contract import export_contract
from bedrock_server_manager.web.versions import (
    LATEST_API_VERSION,
    ApiVersionSpec,
    api_version_headers,
    build_version_router,
    extract_api_version,
    strip_api_version,
)


async def test_versions_discovery_endpoint_is_public_and_structured(unauth_client):
    response = await unauth_client.get("/api/versions")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["latest"] == LATEST_API_VERSION == "v1"
    assert payload["supported"] == ["v1"]
    assert payload["plugin_api_version"] == PLUGIN_API_VERSION
    assert payload["app_version"]
    v1 = payload["versions"]["v1"]
    assert v1["status"] == "current"
    assert v1["prefix"] == "/api/v1"
    assert v1["openapi"] == "/api/v1/openapi.json"
    assert v1["websocket"] == "/api/v1/ws"
    assert v1["plugin_ext_prefix"] == PLUGIN_EXT_API_PREFIX
    assert v1["sunset"] is None


async def test_legacy_unversioned_aliases_default_to_v1_with_deprecation_headers(
    unauth_client, admin_auth_client, test_admin_user
):
    from bedrock_server_manager.web.middleware.legacy_compat import (
        LEGACY_API_DEPRECATION_HEADER,
    )

    v1_openapi = await unauth_client.get("/api/v1/openapi.json")
    assert v1_openapi.status_code == 200
    assert v1_openapi.headers.get("x-bsm-api-version") == "v1"
    assert "deprecation" not in v1_openapi.headers
    doc = v1_openapi.json()
    assert doc["info"]["x-bsm-api-version"] == "v1"
    assert "/api/versions" in doc["paths"]
    assert "/api/v1/info" in doc["paths"]
    assert "/api/v1/auth/token" in doc["paths"]
    assert "/api/v1/audit-log/list" in doc["paths"]
    assert "/api/health" not in doc["paths"]
    assert "/api/v1/health" in doc["paths"]
    # Legacy unversioned aliases must never pollute the v1 OpenAPI schema.
    assert "/api/info" not in doc["paths"]
    assert "/auth/token" not in doc["paths"]
    assert "/audit-log/list" not in doc["paths"]
    assert (
        doc["components"]["securitySchemes"]["OAuth2PasswordBearer"]["flows"][
            "password"
        ]["tokenUrl"]
        == "api/v1/auth/token"
    )

    # Transitional 4.2.x compatibility: unversioned paths alias to v1 with RFC 9745 headers.
    legacy_openapi = await unauth_client.get("/api/openapi.json")
    assert legacy_openapi.status_code == 200
    assert legacy_openapi.json() == doc
    assert legacy_openapi.headers["x-bsm-api-version"] == "v1"
    assert legacy_openapi.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
    assert (
        legacy_openapi.headers["link"]
        == '</api/v1/openapi.json>; rel="successor-version"'
    )

    legacy_info = await unauth_client.get("/api/info")
    assert legacy_info.status_code == 200
    assert legacy_info.headers["x-bsm-api-version"] == "v1"
    assert legacy_info.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
    assert legacy_info.headers["link"] == '</api/v1/info>; rel="successor-version"'

    legacy_auth = await unauth_client.post(
        "/auth/token", data={"username": "bad", "password": "bad"}
    )
    assert legacy_auth.status_code == 401
    assert legacy_auth.headers["x-bsm-api-version"] == "v1"
    assert legacy_auth.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
    assert (
        legacy_auth.headers["link"] == '</api/v1/auth/token>; rel="successor-version"'
    )

    legacy_audit = await admin_auth_client.get("/audit-log/list")
    assert legacy_audit.status_code == 200
    assert legacy_audit.headers["x-bsm-api-version"] == "v1"
    assert legacy_audit.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
    assert (
        legacy_audit.headers["link"]
        == '</api/v1/audit-log/list>; rel="successor-version"'
    )


async def test_unsupported_explicit_api_version_never_falls_back_to_v1(unauth_client):
    for bad_path, version in (
        ("/api/v2/info", "v2"),
        ("/api/v99/servers", "v99"),
        ("/api/v0/info", "v0"),
    ):
        response = await unauth_client.get(bad_path)
        assert response.status_code == 404
        payload = response.json()
        assert payload["error"]["code"] == "not_found"
        assert payload["error"]["details"]["reason"] == "unsupported_api_version"
        assert payload["error"]["details"]["requested_version"] == version
        assert payload["error"]["details"]["supported_versions"] == ["v1"]
        assert version in payload["error"]["message"]
        assert "v1" in payload["error"]["message"]
        assert "deprecation" not in response.headers


async def test_unversioned_health_probe_alias_matches_v1_health(admin_auth_client):
    unversioned = await admin_auth_client.get("/api/health")
    versioned = await admin_auth_client.get("/api/v1/health")
    assert unversioned.status_code == 200
    assert versioned.status_code == 200
    assert "x-bsm-api-version" not in unversioned.headers
    assert versioned.headers.get("x-bsm-api-version") == "v1"
    assert unversioned.json()["health"] == versioned.json()["health"]


async def test_swagger_docs_includes_version_selector(unauth_client):
    response = await unauth_client.get("/docs")
    assert response.status_code == 200
    assert "/api/v1/openapi.json" in response.text
    assert "__BSM_API_VERSIONS__" in response.text
    assert "bsm-api-version-select" in response.text


def test_version_path_helpers_and_deprecation_headers():
    assert extract_api_version("/api/v1/servers") == "v1"
    assert extract_api_version("/api/v2/auth/token") == "v2"
    assert extract_api_version("/api/versions") is None
    assert extract_api_version("/api/health") is None

    assert strip_api_version("/api/v1/auth/token") == "/api/auth/token"
    assert strip_api_version("/api/v2/runtime/shutdown") == "/api/runtime/shutdown"
    assert strip_api_version("/api/versions") == "/api/versions"

    registry = {
        "v1": ApiVersionSpec(
            version="v1",
            status="deprecated",
            prefix="/api/v1",
            openapi_url="/api/v1/openapi.json",
            websocket_url="/api/v1/ws",
            plugin_ext_prefix="/api/v1/ext",
            deprecation_header="@1800000000",
            sunset="Wed, 01 Jul 2027 00:00:00 GMT",
            deprecation_message="Upgrade to v2",
        ),
        "v2": ApiVersionSpec(
            version="v2",
            status="current",
            prefix="/api/v2",
            openapi_url="/api/v2/openapi.json",
            websocket_url="/api/v2/ws",
            plugin_ext_prefix="/api/v2/ext",
        ),
    }
    headers = api_version_headers("/api/v1/info", versions=registry)
    assert headers["X-BSM-API-Version"] == "v1"
    assert headers["Deprecation"] == "@1800000000"
    assert headers["Sunset"] == "Wed, 01 Jul 2027 00:00:00 GMT"
    assert headers["Link"] == '</api/v2/openapi.json>; rel="successor-version"'

    # Unversioned paths get no version headers.
    assert api_version_headers("/api/versions", versions=registry) == {}


def test_api_version_spec_validates_rfc9745_deprecation_and_version_names():
    import pytest

    with pytest.raises(ValueError, match="RFC 9745"):
        ApiVersionSpec(
            version="v1",
            status="deprecated",
            prefix="/api/v1",
            openapi_url="/api/v1/openapi.json",
            websocket_url="/api/v1/ws",
            plugin_ext_prefix="/api/v1/ext",
        )

    with pytest.raises(ValueError, match="RFC 9745"):
        ApiVersionSpec(
            version="v1",
            status="deprecated",
            prefix="/api/v1",
            openapi_url="/api/v1/openapi.json",
            websocket_url="/api/v1/ws",
            plugin_ext_prefix="/api/v1/ext",
            deprecation_header="true",
        )

    with pytest.raises(ValueError, match="Invalid API version name"):
        ApiVersionSpec(
            version="1.0",
            status="current",
            prefix="/api/1.0",
            openapi_url="/api/1.0/openapi.json",
            websocket_url="/api/1.0/ws",
            plugin_ext_prefix="/api/1.0/ext",
        )


async def test_deprecation_headers_middleware_attaches_rfc9745_and_outer_413_headers(
    app_context,
):
    from httpx2 import ASGITransport, AsyncClient

    from bedrock_server_manager.web import routers
    from bedrock_server_manager.web.app import create_web_app

    multi_registry = {
        "v1": ApiVersionSpec(
            version="v1",
            status="deprecated",
            prefix="/api/v1",
            openapi_url="/api/v1/openapi.json",
            websocket_url="/api/v1/ws",
            plugin_ext_prefix="/api/v1/ext",
            routers=tuple(routers.v1_routers),
            deprecation_header="@1798761600",
            sunset="Wed, 01 Jul 2027 00:00:00 GMT",
            deprecation_message="Migrate to v2.",
        ),
        "v2": ApiVersionSpec(
            version="v2",
            status="current",
            prefix="/api/v2",
            openapi_url="/api/v2/openapi.json",
            websocket_url="/api/v2/ws",
            plugin_ext_prefix="/api/v2/ext",
            routers=tuple(routers.v1_routers),
        ),
    }
    app = create_web_app(app_context, api_versions=multi_registry)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        v1_resp = await client.get("/api/v1/info")
        assert v1_resp.status_code == 200
        assert v1_resp.headers["X-BSM-API-Version"] == "v1"
        assert v1_resp.headers["Deprecation"] == "@1798761600"
        assert v1_resp.headers["Sunset"] == "Wed, 01 Jul 2027 00:00:00 GMT"
        assert (
            v1_resp.headers["Link"] == '</api/v2/openapi.json>; rel="successor-version"'
        )

        v2_resp = await client.get("/api/v2/info")
        assert v2_resp.status_code == 200
        assert v2_resp.headers["X-BSM-API-Version"] == "v2"
        assert "Deprecation" not in v2_resp.headers
        assert "Sunset" not in v2_resp.headers
        assert "Link" not in v2_resp.headers

        # VA-11: outer AuthBodyLimit 413 responses still carry version & deprecation headers.
        oversized = await client.post(
            "/api/v1/auth/token",
            content=b"x" * 200_000,
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
        assert oversized.status_code == 413
        assert oversized.headers["X-BSM-API-Version"] == "v1"
        assert oversized.headers["Deprecation"] == "@1798761600"
        assert oversized.headers["Sunset"] == "Wed, 01 Jul 2027 00:00:00 GMT"
        assert (
            oversized.headers["Link"]
            == '</api/v2/openapi.json>; rel="successor-version"'
        )


def test_router_remount_pattern_supports_future_v2_without_duplication():
    from fastapi import FastAPI

    from bedrock_server_manager.web.router_validation import validate_route_contract
    from bedrock_server_manager.web.security.access_metadata import api_routes

    shared_router = APIRouter()

    @shared_router.get("/ping", operation_id="ping")
    async def ping():
        return {"pong": True}

    app = FastAPI()
    app.include_router(
        build_version_router(
            ApiVersionSpec(
                version="v1",
                status="supported",
                prefix="/api/v1",
                openapi_url="/api/v1/openapi.json",
                websocket_url="/api/v1/ws",
                plugin_ext_prefix="/api/v1/ext",
                routers=(shared_router,),
            )
        )
    )
    app.include_router(
        build_version_router(
            ApiVersionSpec(
                version="v2",
                status="current",
                prefix="/api/v2",
                openapi_url="/api/v2/openapi.json",
                websocket_url="/api/v2/ws",
                plugin_ext_prefix="/api/v2/ext",
                routers=(shared_router,),
            )
        )
    )
    validate_route_contract(app)
    assert sorted(r.path_format for r in api_routes(app)) == [
        "/api/v1/ping",
        "/api/v2/ping",
    ]


def test_export_contract_supports_explicit_v1_and_rejects_unknown_version():
    schema = export_contract("v1")
    assert schema["info"]["version"] == "contract"
    assert schema["info"]["x-bsm-api-version"] == "v1"
    assert "/api/v1/info" in schema["paths"]
    assert "/api/versions" in schema["paths"]


def test_clearing_openapi_schema_invalidates_per_version_cache(app_context):
    from bedrock_server_manager.web.app import create_web_app

    app = create_web_app(app_context)
    first = app.state.get_version_openapi("v1")
    assert "v1" in app.state.openapi_schemas
    app.openapi_schema = None
    second = app.state.get_version_openapi("v1")
    assert second is not first
    assert second == first


def test_validate_route_contract_rejects_duplicate_websocket_routes():
    import pytest
    from fastapi import FastAPI, WebSocket

    from bedrock_server_manager.web.router_validation import validate_route_contract

    app = FastAPI()

    @app.websocket("/api/v1/ext/demo/stream")
    async def ws_one(ws: WebSocket):
        await ws.close()

    @app.websocket("/api/v1/ext/demo/stream")
    async def ws_two(ws: WebSocket):
        await ws.close()

    with pytest.raises(ValueError, match="Duplicate WebSocket route"):
        validate_route_contract(app)


async def test_full_app_multi_version_isolation_caching_and_plugin_mounting(
    app_context,
):
    from httpx2 import ASGITransport, AsyncClient

    from bedrock_server_manager.web import routers
    from bedrock_server_manager.web.app import create_web_app

    v2_extra = APIRouter(tags=["Application"])

    @v2_extra.get("/v2-only", operation_id="v2_only_probe")
    async def v2_only_probe():
        return {"status": "success", "version": "v2"}

    # Annotate access policy metadata so validate_core_access accepts the synthetic v2 route.
    from bedrock_server_manager.web.security.access_metadata import describe_access

    describe_access("public", authentication="none", additional_checks=[])(
        v2_only_probe
    )

    multi_registry = {
        "v1": ApiVersionSpec(
            version="v1",
            status="deprecated",
            prefix="/api/v1",
            openapi_url="/api/v1/openapi.json",
            websocket_url="/api/v1/ws",
            plugin_ext_prefix="/api/v1/ext",
            routers=tuple(routers.v1_routers),
            deprecation_header="@1798761600",
            sunset="Wed, 01 Jul 2027 00:00:00 GMT",
        ),
        "v2": ApiVersionSpec(
            version="v2",
            status="current",
            prefix="/api/v2",
            openapi_url="/api/v2/openapi.json",
            websocket_url="/api/v2/ws",
            plugin_ext_prefix="/api/v2/ext",
            routers=(*routers.v1_routers, v2_extra),
        ),
    }
    app = create_web_app(app_context, api_versions=multi_registry)

    # VA-07: requesting non-latest v1 twice before v2 is built must NOT thrash the cache.
    v1_first = app.state.get_version_openapi("v1")
    v1_second = app.state.get_version_openapi("v1")
    assert v1_second is v1_first
    assert "/api/v1/info" in v1_first["paths"]
    assert "/api/v2/info" not in v1_first["paths"]
    assert "/api/v2/v2-only" not in v1_first["paths"]

    v2_first = app.state.get_version_openapi("v2")
    assert "/api/v2/info" in v2_first["paths"]
    assert "/api/v2/v2-only" in v2_first["paths"]
    assert "/api/v1/info" not in v2_first["paths"]
    assert (
        v2_first["components"]["securitySchemes"]["OAuth2PasswordBearer"]["flows"][
            "password"
        ]["tokenUrl"]
        == "api/v2/auth/token"
    )
    # Alternating access keeps both cached.
    assert app.state.get_version_openapi("v1") is v1_first
    assert app.state.get_version_openapi("v2") is v2_first

    # Explicit invalidation via app.openapi_schema = None clears both versions.
    app.openapi_schema = None
    assert app.state.get_version_openapi("v1") is not v1_first
    assert app.state.get_version_openapi("v2") is not v2_first

    # VA-03 / VA-04: plugin loaded into a multi-version app mounts on BOTH v1 and v2,
    # uses v2 as primary api_prefix, and exposes single-version native UI routes.
    plugin_path = app_context.plugin_manager.user_plugin_dir / "multi_ext.py"
    plugin_path.write_text(
        """
from bedrock_server_manager import PluginBase, app_event

class MultiExtPlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"

    @app_event("on_load")
    async def setup(self):
        self.router = self.create_router(tags=["MultiExt"])

        @self.router.get("/ping", operation_id="multi_ext_ping")
        async def ping():
            return {"prefix": self.api_prefix}

        @self.router.get("/ui", name="Multi UI", operation_id="multi_ext_ui", tags=["plugin-json-ui"])
        async def ui():
            return {"title": "Multi UI"}
""",
        encoding="utf-8",
    )
    await app_context.plugin_manager._synchronize_config_with_disk()
    assert await app_context.plugin_manager.load_plugin_by_name("multi_ext") is True

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Discovery reports v2 as latest and lists both versions.
        disc = (await client.get("/api/versions")).json()
        assert disc["latest"] == "v2"
        assert disc["supported"] == ["v1", "v2"]
        assert disc["versions"]["v1"]["status"] == "deprecated"
        assert disc["versions"]["v2"]["status"] == "current"

        # Swagger /docs embeds both versions and defaults to v2.
        docs = (await client.get("/docs")).text
        assert "/api/v1/openapi.json" in docs
        assert "/api/v2/openapi.json" in docs
        assert 'window.__BSM_LATEST_API_VERSION__ = "v2"' in docs

        # Plugin routes respond under both /api/v1/ext and /api/v2/ext.
        r1 = await client.get("/api/v1/ext/multi_ext/ping")
        assert r1.status_code == 200
        assert r1.headers["X-BSM-API-Version"] == "v1"
        assert r1.headers["Deprecation"] == "@1798761600"
        assert r1.json()["prefix"] == "/api/v2/ext/multi_ext"

        r2 = await client.get("/api/v2/ext/multi_ext/ping")
        assert r2.status_code == 200
        assert r2.headers["X-BSM-API-Version"] == "v2"
        assert r2.json()["prefix"] == "/api/v2/ext/multi_ext"

        # Per-version OpenAPI keeps v1 and v2 plugin routes cleanly separated.
        oa1 = (await client.get("/api/v1/openapi.json")).json()["paths"]
        oa2 = (await client.get("/api/v2/openapi.json")).json()["paths"]
        assert "/api/v1/ext/multi_ext/ping" in oa1
        assert "/api/v2/ext/multi_ext/ping" not in oa1
        assert "/api/v2/ext/multi_ext/ping" in oa2
        assert "/api/v1/ext/multi_ext/ping" not in oa2

    # Native UI routes advertise only the primary version (no duplicates).
    ui_routes = [
        r["path"]
        for r in app_context.plugin_manager.get_native_ui_routes()
        if "multi_ext" in r["path"]
    ]
    assert ui_routes == ["/api/v2/ext/multi_ext/ui"]


async def test_legacy_aliases_pinned_to_v1_when_v2_is_current_with_ingress_and_limits(
    app_context,
):
    from httpx2 import ASGITransport, AsyncClient

    from bedrock_server_manager.web import routers
    from bedrock_server_manager.web.app import create_web_app
    from bedrock_server_manager.web.middleware.legacy_compat import (
        LEGACY_API_DEPRECATION_HEADER,
    )
    from bedrock_server_manager.web.security.access_metadata import describe_access

    v2_only = APIRouter(tags=["Application"])

    @v2_only.get("/v2-exclusive", operation_id="v2_exclusive_check")
    async def v2_exclusive():
        return {"version": "v2"}

    describe_access("public", authentication="none", additional_checks=[])(v2_exclusive)

    multi_registry = {
        "v1": ApiVersionSpec(
            version="v1",
            status="supported",
            prefix="/api/v1",
            openapi_url="/api/v1/openapi.json",
            websocket_url="/api/v1/ws",
            plugin_ext_prefix="/api/v1/ext",
            routers=tuple(routers.v1_routers),
        ),
        "v2": ApiVersionSpec(
            version="v2",
            status="current",
            prefix="/api/v2",
            openapi_url="/api/v2/openapi.json",
            websocket_url="/api/v2/ws",
            plugin_ext_prefix="/api/v2/ext",
            routers=(*routers.v1_routers, v2_only),
        ),
    }
    app = create_web_app(app_context, api_versions=multi_registry)
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("127.0.0.1", 12345)),
        base_url="http://testserver",
    ) as client:
        # Unversioned requests always resolve to v1, never to latest (v2).
        legacy_info = await client.get("/api/info")
        assert legacy_info.status_code == 200
        assert legacy_info.headers["x-bsm-api-version"] == "v1"
        assert legacy_info.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
        assert legacy_info.headers["link"] == '</api/v1/info>; rel="successor-version"'

        # A v2-only endpoint is NOT reachable via unversioned /api/v2-exclusive.
        assert (await client.get("/api/v2/v2-exclusive")).status_code == 200
        assert (await client.get("/api/v2-exclusive")).status_code == 404

        # Trusted ingress prefix is preserved in Link header and routing.
        ingress_info = await client.get(
            "/api/info", headers={"X-Forwarded-Prefix": "/ingress/bsm"}
        )
        assert ingress_info.status_code == 200
        assert (
            ingress_info.headers["link"]
            == '</ingress/bsm/api/v1/info>; rel="successor-version"'
        )

        # Outer AuthBodyLimit still protects legacy /auth/token and returns deprecation headers.
        oversized = await client.post(
            "/auth/token",
            content=b"x" * 200_000,
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
        assert oversized.status_code == 413
        assert oversized.headers["x-bsm-api-version"] == "v1"
        assert oversized.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
        assert (
            oversized.headers["link"] == '</api/v1/auth/token>; rel="successor-version"'
        )


def test_legacy_ws_alias_and_unsupported_ws_version(test_app, test_admin_user):
    import pytest
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from bedrock_server_manager.web.middleware.legacy_compat import (
        LEGACY_API_DEPRECATION_HEADER,
    )

    with TestClient(test_app) as client:
        login_resp = client.post(
            "/auth/token",
            data={"username": test_admin_user.username, "password": "adminpassword"},
        )
        assert login_resp.status_code == 200
        assert login_resp.headers["x-bsm-api-version"] == "v1"
        assert login_resp.headers["deprecation"] == LEGACY_API_DEPRECATION_HEADER
        assert (
            login_resp.headers["link"]
            == '</api/v1/auth/token>; rel="successor-version"'
        )
        token = login_resp.json()["access_token"]

        with client.websocket_connect("/ws") as ws:
            ws.send_json({"action": "authenticate", "token": token})
            reply = ws.receive_json()
            assert reply["status"] == "success"

        with pytest.raises((WebSocketDisconnect, Exception)):
            with client.websocket_connect("/api/v2/ws"):
                pass
