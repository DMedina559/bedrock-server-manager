"""Unversioned HTTP API version discovery endpoint."""

from fastapi import APIRouter, Request

from ...config import get_installed_version
from ...plugins.sdk.version import PLUGIN_API_VERSION
from ..security.access_metadata import describe_access
from ..versions import (
    ApiVersionsResponse,
    get_api_versions,
    resolve_latest_api_version,
)

router = APIRouter(tags=["Application"])


@router.get(
    "/api/versions",
    operation_id="get_api_versions",
    response_model=ApiVersionsResponse,
)
@describe_access("public", authentication="none", additional_checks=[])
async def get_api_versions_endpoint(request: Request) -> ApiVersionsResponse:
    """Return supported HTTP API versions, OpenAPI URLs, and Plugin API version."""
    registry = getattr(request.app.state, "api_versions", None) or get_api_versions()
    return ApiVersionsResponse(
        latest=resolve_latest_api_version(registry),
        supported=list(registry.keys()),
        versions={name: spec.to_info() for name, spec in registry.items()},
        plugin_api_version=PLUGIN_API_VERSION,
        app_version=get_installed_version(),
    )
