"""Request-owned access snapshots. No secrets enter tasks or socket records."""

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from ...error import APICancelledError
from ...permissions import NON_DELEGATABLE as NON_DELEGATABLE
from ...permissions import PERSONAL_PERMISSIONS as PERSONAL_PERMISSIONS
from ...permissions import SERVER_PERMISSIONS as SERVER_PERMISSIONS
from ...permissions import STEP_UP_PERMISSIONS as STEP_UP_PERMISSIONS
from .access_policy import Permission

__all__ = [
    "NON_DELEGATABLE",
    "PERSONAL_PERMISSIONS",
    "SERVER_PERMISSIONS",
    "STEP_UP_PERMISSIONS",
    "Permission",
    "Authorization",
    "server_collection",
    "current_authorization",
    "assigned_session",
    "SERVER_EVENTS",
    "operation_permissions",
    "read_only_preview",
]


@dataclass(frozen=True)
class Authorization:
    user_id: int
    username: str
    owner_id: str
    permissions: frozenset[str]
    servers: dict[str, str]
    grants: dict[str, frozenset[str]] | None
    token_id: str | None = None
    credential_name: str | None = None
    credential_expires_at: int | None = None
    token_servers: frozenset[str] | None = None
    revision: str = ""
    session_id: str | None = None
    mfa_enrollment_required: bool = False
    permission_mode: Literal["role", "custom"] = "role"

    @property
    def resource_restricted(self) -> bool:
        return self.grants is not None or self.token_servers is not None

    @property
    def restricted(self) -> bool:
        return (
            self.token_id is not None
            or self.resource_restricted
            or self.mfa_enrollment_required
        )

    def allows(self, permission: str, server_name: str | None = None) -> bool:
        if permission not in self.permissions:
            return False
        if server_name is None:
            return not (
                self.resource_restricted and permission not in PERSONAL_PERMISSIONS
            )
        if not self.resource_restricted:
            return True
        identity = self.servers.get(server_name)
        if identity is None:
            return False
        if self.token_servers is not None and identity not in self.token_servers:
            return False
        return self.grants is None or permission in self.grants.get(
            identity, frozenset()
        )


def server_collection(endpoint):
    """Mark a collection whose handler filters each resource explicitly."""
    endpoint.__bsm_server_collection__ = True
    return endpoint


current_authorization: ContextVar[Authorization | None] = ContextVar(
    "http_authorization", default=None
)


def assigned_session(endpoint):
    """Permit ordinary assigned accounts to renew/logout, never integration tokens."""
    endpoint.__bsm_assigned_session__ = True
    return endpoint


SERVER_EVENTS = frozenset(
    {
        "event:after_server_status_change",
        "event:after_server_start",
        "event:after_server_stop",
        "event:before_server_stop",
        "event:after_delete_server_data",
        "event:after_server_update",
        "event:after_server_install",
        "event:after_server_players_change",
    }
)

operation_permissions: ContextVar[frozenset[str]] = ContextVar(
    "http_operation_permissions", default=frozenset()
)


def read_only_preview(endpoint):
    """Exempt only explicitly marked advisory previews from mutation step-up."""
    endpoint.__bsm_read_only_preview__ = True
    return endpoint


async def capture_http_task_access(kwargs: dict) -> object:
    """Capture active HTTP authorization and build a start-time revalidation hook."""
    from ...services.tasks.protocols import CapturedTaskAccess

    authorization = current_authorization.get()
    resource_name = getattr(kwargs.get("request"), "server_name", None) or kwargs.get(
        "server_name"
    )
    context = kwargs.get("app_context")
    resource_id = None
    if authorization and isinstance(resource_name, str):
        resource_id = authorization.servers.get(resource_name)
        if resource_id is None and context is not None:
            resource_id = await context.access_service.server_identity(resource_name)
    captured_permissions = tuple(sorted(operation_permissions.get()))

    async def _revalidate() -> None:
        if authorization is not None and context is not None:
            refreshed = await context.access_service.task_start_authorization(
                authorization,
                list(captured_permissions),
                resource_name,
                resource_id,
            )
            if refreshed is None:
                raise APICancelledError(
                    "Authorization changed before the task started."
                )
            current_authorization.set(refreshed)

    return CapturedTaskAccess(
        server_id=resource_id,
        token_id=authorization.token_id if authorization else None,
        owner_id=authorization.owner_id if authorization else None,
        permissions=captured_permissions,
        revalidate=_revalidate if authorization is not None else None,
    )


def _register_task_access_capture() -> None:
    from ...services.tasks.protocols import register_default_task_access_capture

    register_default_task_access_capture(capture_http_task_access)  # type: ignore[arg-type]


_register_task_access_capture()
