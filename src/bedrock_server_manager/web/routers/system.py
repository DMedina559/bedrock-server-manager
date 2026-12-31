"""FastAPI router for system info, metrics, and health endpoints."""

import logging

from fastapi import APIRouter, Depends, Query, Request, Security

from ...api import storage as storage_api
from ...api import system as system_api
from ...context import AppContext
from ...models import (
    DatabaseMaintenancePayload,
    DatabaseMaintenanceRequest,
    DatabaseMaintenanceResponse,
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
    PruneLogsPayload,
    PruneLogsRequest,
    PruneLogsResponse,
    PurgePluginDataRequest,
    PurgePluginDataResponse,
)
from ...services.lifecycle import LifecyclePhase
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions, require_recent_interactive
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
        require_permissions, scopes=[Permission.DIAGNOSTICS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> GetApplicationStorageResponse:
    """Return cached async storage breakdown across servers, backups, content, downloads, plugins, database, logs, and host disks."""
    return await storage_api.get_application_storage(
        GetApplicationStorageRequest(refresh=refresh), app_context=app_context
    )


@router.post(
    "/storage/database/maintenance",
    operation_id="maintain_database_storage",
    tags=["Application"],
    response_model=DatabaseMaintenanceResponse,
)
async def maintain_database_storage(
    request: Request,
    payload: DatabaseMaintenancePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SETTINGS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> DatabaseMaintenanceResponse:
    """Preview or purge old database history rows and compact SQLite storage."""
    if not payload.dry_run:
        await require_recent_interactive(request, current_user, app_context)
    return await storage_api.maintain_database_storage(
        DatabaseMaintenanceRequest.model_validate(payload.model_dump()),
        app_context=app_context,
    )


@router.post(
    "/storage/logs/prune",
    operation_id="prune_storage_logs",
    tags=["Application"],
    response_model=PruneLogsResponse,
)
async def prune_storage_logs(
    payload: PruneLogsPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SETTINGS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> PruneLogsResponse:
    """Preview or prune old rotated application and server log files."""
    return await storage_api.prune_storage_logs(
        PruneLogsRequest.model_validate(payload.model_dump()),
        app_context=app_context,
    )


@router.delete(
    "/storage/plugins/{plugin_name}/data",
    operation_id="purge_plugin_data",
    tags=["Application"],
    response_model=PurgePluginDataResponse,
)
async def purge_plugin_data(
    plugin_name: str,
    request: Request,
    dry_run: bool = Query(
        default=True,
        description="Preview files and bytes to be deleted without removing data.",
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.SETTINGS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> PurgePluginDataResponse:
    """Preview or delete a plugin's data directory (requires step-up auth for active plugins)."""
    pm = getattr(app_context, "plugin_manager", None)
    installed = set(getattr(pm, "plugin_config", {}).keys()) if pm else set()
    if not dry_run and plugin_name.strip() in installed:
        await require_recent_interactive(request, current_user, app_context)
    return await storage_api.purge_plugin_data(
        PurgePluginDataRequest(name=plugin_name, dry_run=dry_run),
        app_context=app_context,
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
