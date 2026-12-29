"""HTTP control of the hosting runtime; no process spawning API."""

import asyncio
import ipaddress
import logging
import time
from typing import Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Security,
)
from fastapi.security import APIKeyHeader, SecurityScopes

from ...error import DependencyUnavailableError
from ..deps.auth import get_current_user_optional, require_permissions
from ..hosting.runtime import (
    RestartRateLimitError,
    RestartRequest,
    RestartResponse,
    RuntimeStatus,
    ShutdownRequest,
    ShutdownResponse,
    WebRuntime,
)
from ..security.access_metadata import describe_access
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/runtime", tags=["Runtime"])
HEALTH_PERMISSION = Permission.HEALTH_READ
SHUTDOWN_PERMISSION = Permission.RUNTIME_SHUTDOWN
RESTART_PERMISSION = Permission.RUNTIME_RESTART
ACCOUNT_SCHEMES = ["OAuth2PasswordBearer", "APIKeyCookie", "IntegrationToken"]
HEALTH_ACCESS = [
    {
        "condition": "Account credential",
        "schemes": ACCOUNT_SCHEMES,
        "permissions": [HEALTH_PERMISSION],
    },
    {
        "condition": "Loopback supervisor",
        "schemes": ["LocalReadiness"],
        "permissions": [],
    },
]
SHUTDOWN_ACCESS = [
    {
        "condition": "Administrator credential",
        "schemes": ACCOUNT_SCHEMES,
        "permissions": [SHUTDOWN_PERMISSION],
    },
    {
        "condition": "Local shutdown credential",
        "schemes": ["APIKeyHeader"],
        "permissions": [],
    },
]
RESTART_ACCESS = [
    {
        "condition": "Administrator credential",
        "schemes": ACCOUNT_SCHEMES,
        "permissions": [RESTART_PERMISSION],
    },
    {
        "condition": "Local restart credential",
        "schemes": ["LocalRestart"],
        "permissions": [],
    },
]
local_key = APIKeyHeader(name="X-BSM-Shutdown-Token", auto_error=False)
restart_key = APIKeyHeader(
    name="X-BSM-Restart-Token", scheme_name="LocalRestart", auto_error=False
)
readiness_key = APIKeyHeader(
    name="X-BSM-Readiness-Token", scheme_name="LocalReadiness", auto_error=False
)


def get_web_runtime(request: Request) -> WebRuntime:
    runtime = getattr(request.app.state, "web_runtime", None)
    if not isinstance(runtime, WebRuntime):
        raise DependencyUnavailableError(
            "This ASGI host does not expose lifecycle control"
        )
    return runtime


def _require_loopback_peer(request: Request, detail: str) -> None:
    peers = (request.scope.get("bsm.peer"), request.scope.get("client"))
    try:
        local = all(
            peer is not None and ipaddress.ip_address(peer[0]).is_loopback
            for peer in peers
        )
    except ValueError:
        local = False
    if not local:
        raise HTTPException(status_code=403, detail=detail)


async def shutdown_actor(
    request: Request,
    token: str | None = Security(local_key),
    user=Security(get_current_user_optional),
) -> Literal["local_cli", "administrator"]:
    runtime = getattr(request.app.state, "web_runtime", None)
    if token is not None:
        _require_loopback_peer(request, "Local shutdown access required")
        if isinstance(runtime, WebRuntime) and runtime.authenticate_local(token):
            return "local_cli"
        raise HTTPException(status_code=401, detail="Invalid shutdown credential")
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    await require_permissions(
        request, SecurityScopes(scopes=[SHUTDOWN_PERMISSION]), user
    )
    return "administrator"


async def restart_actor(
    request: Request,
    token: str | None = Security(restart_key),
    user=Security(get_current_user_optional),
) -> Literal["local_cli", "administrator"]:
    runtime = getattr(request.app.state, "web_runtime", None)
    if token is not None:
        _require_loopback_peer(request, "Local restart access required")
        if isinstance(runtime, WebRuntime) and runtime.authenticate_restart(token):
            return "local_cli"
        raise HTTPException(status_code=401, detail="Invalid restart credential")
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    await require_permissions(
        request, SecurityScopes(scopes=[RESTART_PERMISSION]), user
    )
    return "administrator"


@router.get(
    "",
    operation_id="get_web_runtime",
    response_model=RuntimeStatus,
    dependencies=[Security(require_permissions, scopes=[Permission.RUNTIME_READ])],
)
async def runtime_status(
    runtime: WebRuntime = Depends(get_web_runtime),
) -> RuntimeStatus:
    return runtime.snapshot()


@router.post(
    "/shutdown",
    operation_id="shutdown_web_runtime",
    status_code=202,
    response_model=ShutdownResponse,
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["administrator-or-local-shutdown-token"],
    allowed_roles=["admin"],
    credential_alternatives=SHUTDOWN_ACCESS,
)
async def shutdown_runtime(
    request: ShutdownRequest,
    http_request: Request,
    background: BackgroundTasks,
    actor: Literal["local_cli", "administrator"] = Depends(shutdown_actor),
    runtime: WebRuntime = Depends(get_web_runtime),
) -> ShutdownResponse:
    receipt, cancelled_restart_id = runtime.accept_shutdown_with_cancellation(actor)
    logger.info("Web runtime shutdown requested by '%s'.", actor)
    if cancelled_restart_id is not None:
        runtime.pop_cancelled_restart()
        app_context = getattr(http_request.app.state, "app_context", None)
        diagnostics = getattr(app_context, "_diagnostics", None)
        if diagnostics is not None and diagnostics.accepting:
            diagnostics.record(
                "runtime",
                "runtime_restart",
                started=time.monotonic(),
                error=asyncio.CancelledError(),
                owner=actor,
                operation_id=cancelled_restart_id,
                code="runtime_restart_cancelled",
            )
    background.add_task(runtime.signal_exit)
    return receipt


@router.post(
    "/restart",
    operation_id="restart_web_runtime",
    status_code=202,
    response_model=RestartResponse,
)
@describe_access(
    "custom",
    authentication="required",
    additional_checks=["administrator-or-local-restart-token"],
    allowed_roles=["admin"],
    credential_alternatives=RESTART_ACCESS,
)
async def restart_runtime(
    request: RestartRequest,
    http_request: Request,
    background: BackgroundTasks,
    actor: Literal["local_cli", "administrator"] = Depends(restart_actor),
    runtime: WebRuntime = Depends(get_web_runtime),
) -> RestartResponse:
    started = time.monotonic()
    app_context = getattr(http_request.app.state, "app_context", None)
    diagnostics = getattr(app_context, "_diagnostics", None)
    try:
        receipt, newly_accepted, restart_id = runtime.accept_restart_with_status(actor)
    except RestartRateLimitError as error:
        logger.warning("Web runtime restart rate-limited for '%s'.", actor)
        if diagnostics is not None and diagnostics.accepting:
            diagnostics.record(
                "runtime",
                "runtime_restart_request",
                started=started,
                error=error,
                owner=actor,
                code="runtime_restart_rate_limited",
            )
        raise HTTPException(
            status_code=429,
            detail=str(error),
            headers={"Retry-After": str(error.retry_after_seconds)},
        ) from error
    if newly_accepted:
        logger.info("Web runtime restart requested by '%s' (id=%s).", actor, restart_id)
    if newly_accepted and diagnostics is not None and diagnostics.accepting:
        diagnostics.record(
            "runtime",
            "runtime_restart_request",
            started=started,
            owner=actor,
            operation_id=restart_id,
            code="runtime_restart_requested",
        )
    background.add_task(runtime.signal_restart)
    return receipt


async def require_health_access(
    request: Request,
    token: str | None = Security(readiness_key),
    user=Security(get_current_user_optional),
) -> None:
    """Accept a user credential or the scoped local readiness capability."""
    if token is None:
        if user is None:
            raise HTTPException(
                status_code=401,
                detail="Not authenticated",
                headers={"WWW-Authenticate": "Bearer"},
            )
        await require_permissions(
            request, SecurityScopes(scopes=[HEALTH_PERMISSION]), user
        )
        return
    runtime = getattr(request.app.state, "web_runtime", None)
    if not isinstance(runtime, WebRuntime):
        raise DependencyUnavailableError(
            "This ASGI host does not expose local readiness"
        )
    _require_loopback_peer(request, "Local readiness access required")
    if not runtime.authenticate_readiness(token):
        raise HTTPException(status_code=401, detail="Invalid readiness credential")
