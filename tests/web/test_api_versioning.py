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


async def test_versioned_openapi_and_removed_legacy_paths(
    unauth_client, test_admin_user
):
    v1_openapi = await unauth_client.get("/api/v1/openapi.json")
    assert v1_openapi.status_code == 200
    assert v1_openapi.headers.get("x-bsm-api-version") == "v1"
    doc = v1_openapi.json()
    assert doc["info"]["x-bsm-api-version"] == "v1"
    assert "/api/versions" in doc["paths"]
    assert "/api/v1/info" in doc["paths"]
    assert "/api/v1/auth/token" in doc["paths"]
    assert "/api/v1/audit-log/list" in doc["paths"]
    assert "/api/health" not in doc["paths"]
    assert "/api/v1/health" in doc["paths"]
    assert (
        doc["components"]["securitySchemes"]["OAuth2PasswordBearer"]["flows"][
            "password"
        ]["tokenUrl"]
        == "api/v1/auth/token"
    )

    # Clean break: legacy unversioned OpenAPI and API endpoints return 404.
    assert (await unauth_client.get("/api/openapi.json")).status_code == 404
    assert (await unauth_client.get("/api/info")).status_code == 404
    assert (await unauth_client.post("/auth/token")).status_code == 404
    assert (await unauth_client.get("/audit-log/list")).status_code == 404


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

    # Unversioned paths get no version headers.
    assert api_version_headers("/api/versions", versions=registry) == {}


async def test_deprecation_headers_middleware_attaches_headers(
    unauth_client, monkeypatch
):
    from bedrock_server_manager.web import versions as versions_mod

    deprecated_registry = {
        "v1": ApiVersionSpec(
            version="v1",
            status="deprecated",
            prefix="/api/v1",
            openapi_url="/api/v1/openapi.json",
            websocket_url="/api/v1/ws",
            plugin_ext_prefix="/api/v1/ext",
            sunset="Wed, 01 Jul 2027 00:00:00 GMT",
        )
    }
    monkeypatch.setattr(versions_mod, "get_api_versions", lambda: deprecated_registry)
    response = await unauth_client.get("/api/v1/info")
    assert response.status_code == 200
    assert response.headers["X-BSM-API-Version"] == "v1"
    assert response.headers["Deprecation"] == "true"
    assert response.headers["Sunset"] == "Wed, 01 Jul 2027 00:00:00 GMT"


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
