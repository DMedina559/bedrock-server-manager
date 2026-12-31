"""FastAPI router for system info, metrics, and health endpoints."""

import logging

from fastapi import APIRouter, Depends, Query, Request, Security

from ...api import storage as storage_api
from ...api import system as system_api
from ...context import AppContext
from ...models import (
    GetApplicationHealthRequest,
    GetApplicationHealthResponse,
    GetApplicationMetricsRequest,
    GetApplicationMetricsResponse,
    GetApplicationStorageRequest,
    GetApplicationStorageResponse,
    GetServerStorageRequest,
    GetServerStorageResponse,
    GetSystemAndAppInfoRequest,
    GetSystemAndAppInfoResponse,
)
from ...services.lifecycle import LifecyclePhase
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions
from ..hosting.runtime import WebRuntime
from ..schemas import UserResponse
from ..security.access_metadata import describe_access
from ..security.access_policy import Permission
from .runtime import HEALTH_ACCESS, require_health_access

logger = logging.getLogger(__name__)

router = APIRouter()
health_probe_router = APIRouter(include_in_schema=False)


@router.get(
    "/info",
    operation_id="get_system_info",
    tags=["Application"],
    response_model=GetSystemAndAppInfoResponse,
)
@describe_access("public", authentication="none", additional_checks=[])
async def get_system_info(
    app_context: AppContext = Depends(get_app_context),
) -> GetSystemAndAppInfoResponse:
    """Return general system and application information."""
    from ...api.application import get_system_and_app_info

    return get_system_and_app_info(
        request=GetSystemAndAppInfoRequest(), app_context=app_context
    )


@router.get(
    "/metrics",
    operation_id="get_application_metrics",
    tags=["Application"],
    response_model=GetApplicationMetricsResponse,
)
async def get_application_metrics(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.RUNTIME_METRICS]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetApplicationMetricsResponse:
    """Authenticated application and host performance observations."""
    return await system_api.get_application_metrics(
        GetApplicationMetricsRequest(), app_context=app_context
    )


@router.get(
    "/storage",
    operation_id="get_application_storage",
    tags=["Application"],
    response_model=GetApplicationStorageResponse,
)
async def get_application_storage(
    refresh: bool = Query(
        default=False, description="Bypass storage cache and rescan disk."
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SERVERS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetApplicationStorageResponse:
    """Return cached async storage breakdown across servers, backups, content, downloads, and host disks."""
    return await storage_api.get_application_storage(
        GetApplicationStorageRequest(refresh=refresh), app_context=app_context
    )


@router.get(
    "/server/{server_name}/storage",
    operation_id="get_server_storage",
    tags=["Server Management"],
    response_model=GetServerStorageResponse,
)
async def get_server_storage(
    refresh: bool = Query(
        default=False, description="Bypass storage cache and rescan disk."
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SERVERS_READ]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> GetServerStorageResponse:
    """Return cached async storage breakdown for one server, its worlds, addons, logs, and backups."""
    return await storage_api.get_server_storage(
        GetServerStorageRequest(server_name=server_name, refresh=refresh),
        app_context=app_context,
    )


async def _build_application_health(
    request: Request,
    app_context: AppContext,
) -> GetApplicationHealthResponse:
    """Build health and process identity for a user or local supervisor."""
    health = await system_api.get_application_health(
        GetApplicationHealthRequest(), app_context=app_context
    )
    runtime = getattr(request.app.state, "web_runtime", None)
    if isinstance(runtime, WebRuntime):
        snapshot = runtime.snapshot()
        health = health.model_copy(update={"instance_id": snapshot.instance_id})
        if snapshot.phase != LifecyclePhase.READY:
            health = health.model_copy(
                update={
                    "ready": False,
                    "lifecycle": snapshot.phase,
                    "health": "degraded",
                    "checks": {
                        **health.checks,
                        "lifecycle": health.checks["lifecycle"].model_copy(
                            update={
                                "healthy": False,
                                "message": "Web runtime is not ready",
                            }
                        ),
                    },
                }
            )
    return health


@router.get(
    "/health",
    operation_id="get_application_health",
    tags=["Application"],
    response_model=GetApplicationHealthResponse,
    dependencies=[Depends(require_health_access)],
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["local-readiness-or-account", "local-readiness-peer"],
    allowed_roles=["user", "moderator", "admin"],
    credential_alternatives=HEALTH_ACCESS,
)
async def get_application_health(
    request: Request,
    app_context: AppContext = Depends(get_app_context),
) -> GetApplicationHealthResponse:
    """Return health and process identity for a user or local supervisor."""
    return await _build_application_health(request=request, app_context=app_context)


@health_probe_router.get(
    "/api/health",
    operation_id="get_application_health_probe",
    response_model=GetApplicationHealthResponse,
    dependencies=[Depends(require_health_access)],
    include_in_schema=False,
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["local-readiness-or-account", "local-readiness-peer"],
    allowed_roles=["user", "moderator", "admin"],
    credential_alternatives=HEALTH_ACCESS,
)
async def get_application_health_probe(
    request: Request,
    app_context: AppContext = Depends(get_app_context),
) -> GetApplicationHealthResponse:
    """Unversioned health probe alias for supervisors and infrastructure checks."""
    return await _build_application_health(request=request, app_context=app_context)
