"""Administrator scheduler configuration, execution group, and target endpoints."""

import logging

from fastapi import APIRouter, Depends, Query, Response, Security

from ...api import scheduler as api
from ...context import AppContext
from ...models.common import SuccessResponse
from ...models.scheduler import (
    ControlExecutionGroupPayload,
    ControlExecutionGroupRequest,
    ControlSchedulePayload,
    ControlScheduleRequest,
    DeleteScheduleRequest,
    ExecutionGroupDetail,
    GetExecutionGroupRequest,
    ListExecutionGroupsRequest,
    ListExecutionGroupsResponse,
    ListSchedulesRequest,
    ListSchedulesResponse,
    ListTargetOptionsRequest,
    ListTargetOptionsResponse,
    RetryExecutionGroupRequest,
    SaveScheduleRequest,
)
from ...state.settings import ScheduledTask
from ..deps import get_app_context
from ..deps.auth import require_permissions
from ..schemas import UserResponse
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/scheduler",
    tags=["Scheduler"],
)


@router.get(
    "/schedules", operation_id="list_schedules", response_model=ListSchedulesResponse
)
async def list_schedules(
    response: Response,
    server_name: str | None = None,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_READ]
    ),
    context: AppContext = Depends(get_app_context),
) -> ListSchedulesResponse:
    """List scheduled tasks.

    Requires unrestricted resource access and the ``scheduler:read`` capability.
    Principals restricted to specific servers cannot query or inspect schedules,
    even when filtering by an assigned server name.
    """
    response.headers["Cache-Control"] = "no-store"
    return await api.list_schedules(
        ListSchedulesRequest(server_name=server_name), app_context=context
    )


@router.put(
    "/schedules/{schedule_id}",
    operation_id="save_schedule",
    response_model=SuccessResponse,
)
async def save_schedule(
    schedule_id: str,
    configuration: ScheduledTask,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
) -> SuccessResponse:
    result = await api.save_schedule(
        SaveScheduleRequest(schedule_id=schedule_id, configuration=configuration),
        app_context=context,
    )
    logger.info("User '%s' saved schedule '%s'.", user.username, schedule_id)
    return result


@router.delete(
    "/schedules/{schedule_id}",
    operation_id="delete_schedule",
    response_model=SuccessResponse,
)
async def delete_schedule(
    schedule_id: str,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_DELETE]
    ),
    context: AppContext = Depends(get_app_context),
) -> SuccessResponse:
    result = await api.delete_schedule(
        DeleteScheduleRequest(schedule_id=schedule_id), app_context=context
    )
    logger.info("User '%s' deleted schedule '%s'.", user.username, schedule_id)
    return result


@router.post(
    "/schedules/{schedule_id}/action",
    operation_id="control_schedule",
    response_model=SuccessResponse,
)
async def control_schedule(
    schedule_id: str,
    payload: ControlSchedulePayload,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
) -> SuccessResponse:
    result = await api.control_schedule(
        ControlScheduleRequest(schedule_id=schedule_id, **payload.model_dump()),
        app_context=context,
    )
    logger.info(
        "User '%s' triggered '%s' on schedule '%s'.",
        user.username,
        payload.action,
        schedule_id,
    )
    return result


@router.get(
    "/schedules/{schedule_id}/groups",
    operation_id="list_schedule_groups",
    response_model=ListExecutionGroupsResponse,
)
async def list_schedule_groups(
    schedule_id: str,
    response: Response,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_READ]
    ),
    context: AppContext = Depends(get_app_context),
) -> ListExecutionGroupsResponse:
    """List execution groups for a schedule."""
    response.headers["Cache-Control"] = "no-store"
    return await api.list_schedule_groups(
        ListExecutionGroupsRequest(schedule_id=schedule_id, limit=limit, offset=offset),
        app_context=context,
    )


@router.get(
    "/groups/{group_id}",
    operation_id="get_execution_group",
    response_model=ExecutionGroupDetail,
)
async def get_execution_group(
    group_id: str,
    response: Response,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_READ]
    ),
    context: AppContext = Depends(get_app_context),
) -> ExecutionGroupDetail:
    """Get detailed per-target execution state for a single execution group."""
    response.headers["Cache-Control"] = "no-store"
    return await api.get_execution_group(
        GetExecutionGroupRequest(group_id=group_id), app_context=context
    )


@router.post(
    "/groups/{group_id}/retry",
    operation_id="retry_execution_group",
    response_model=ExecutionGroupDetail,
)
async def retry_execution_group(
    group_id: str,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
) -> ExecutionGroupDetail:
    """Retry failed, interrupted, skipped, or cancelled targets in an execution group in-place."""
    result = await api.retry_execution_group(
        RetryExecutionGroupRequest(group_id=group_id), app_context=context
    )
    logger.info(
        "User '%s' retried scheduler execution group '%s'.", user.username, group_id
    )
    return result


@router.post(
    "/groups/{group_id}/action",
    operation_id="control_execution_group",
    response_model=ExecutionGroupDetail,
)
async def control_execution_group(
    group_id: str,
    payload: ControlExecutionGroupPayload,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_MANAGE]
    ),
    context: AppContext = Depends(get_app_context),
) -> ExecutionGroupDetail:
    """Pause, resume, or cancel an active or paused execution group."""
    result = await api.control_execution_group(
        ControlExecutionGroupRequest(group_id=group_id, action=payload.action),
        app_context=context,
    )
    logger.info(
        "User '%s' triggered '%s' on scheduler execution group '%s'.",
        user.username,
        payload.action,
        group_id,
    )
    return result


@router.get(
    "/targets/{resource_type}",
    operation_id="list_scheduler_targets",
    response_model=ListTargetOptionsResponse,
)
async def list_scheduler_targets(
    resource_type: str,
    response: Response,
    user: UserResponse = Security(
        require_permissions, scopes=[Permission.SCHEDULER_READ]
    ),
    context: AppContext = Depends(get_app_context),
) -> ListTargetOptionsResponse:
    """Enumerate selectable options for a registered target resource adapter."""
    response.headers["Cache-Control"] = "no-store"
    return await api.list_scheduler_targets(
        ListTargetOptionsRequest(resource_type=resource_type), app_context=context
    )
