"""Unversioned HTTP API version discovery endpoint."""

from fastapi import APIRouter

from ...config import get_installed_version
from ...plugins.sdk.version import PLUGIN_API_VERSION
from ..security.access_metadata import describe_access
from ..versions import (
    LATEST_API_VERSION,
    ApiVersionsResponse,
    get_api_versions,
)

router = APIRouter(tags=["Application"])


@router.get(
    "/api/versions",
    operation_id="get_api_versions",
    response_model=ApiVersionsResponse,
)
@describe_access("public", authentication="none", additional_checks=[])
async def get_api_versions_endpoint() -> ApiVersionsResponse:
    """Return supported HTTP API versions, OpenAPI URLs, and Plugin API version."""
    registry = get_api_versions()
    return ApiVersionsResponse(
        latest=LATEST_API_VERSION,
        supported=list(registry.keys()),
        versions={name: spec.to_info() for name, spec in registry.items()},
        plugin_api_version=PLUGIN_API_VERSION,
        app_version=get_installed_version(),
    )
