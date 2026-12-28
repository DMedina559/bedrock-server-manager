"""Reject new mutations while the web runtime is stopping."""

from fastapi.responses import JSONResponse

from ...error import DependencyUnavailableError
from ...failures import classify_failure
from ...models.common import APIErrorResponse, ErrorEnvelope
from ...services.lifecycle import LifecyclePhase
from ..hosting.runtime import WebRuntime
from ..versions import strip_api_version
from .ingress import route_path

_EXEMPT_LIFECYCLE_PATHS = frozenset({"/api/runtime/shutdown", "/api/runtime/restart"})


async def reject_new_mutations(request, call_next):
    control = getattr(request.app.state, "web_runtime", None)
    path = strip_api_version(route_path(request.scope))
    if isinstance(control, WebRuntime):
        snapshot = control.snapshot()
        if (
            snapshot.phase == LifecyclePhase.STOPPING
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and path.startswith("/api/")
            and path not in _EXEMPT_LIFECYCLE_PATHS
        ):
            message = (
                "Web runtime is restarting"
                if snapshot.restart_requested
                else "Web runtime is shutting down"
            )
            failure = classify_failure(DependencyUnavailableError(message))
            return JSONResponse(
                status_code=503,
                content=ErrorEnvelope(
                    error=APIErrorResponse.model_validate(failure.error.model_dump())
                ).model_dump(mode="json"),
            )
    return await call_next(request)
