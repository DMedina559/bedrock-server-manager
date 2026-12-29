"""Administrator-managed schedules, execution groups, and target adapter queries."""

from ..context import AppContext
from ..models.common import SuccessResponse
from ..models.scheduler import (
    ControlExecutionGroupRequest,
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
from ..plugins.bridge.api_bridge import api_method
from ..plugins.sdk.scopes import PluginScope


@api_method("list_schedules", required_scope=PluginScope.SCHEDULER_READ)
async def list_schedules(
    request: ListSchedulesRequest, *, app_context: AppContext
) -> ListSchedulesResponse:
    """Read schedule configuration, availability, task metadata, and recent groups."""
    return await app_context.scheduler.snapshot(request.server_name)


@api_method("save_schedule", expose_to_plugins=False)
async def save_schedule(
    request: SaveScheduleRequest, *, app_context: AppContext
) -> SuccessResponse:
    """Create or replace a named schedule; newly configured jobs start at their next slot."""
    await app_context.scheduler.save(request)
    return SuccessResponse(message="Schedule saved.")


@api_method("delete_schedule", expose_to_plugins=False)
async def delete_schedule(
    request: DeleteScheduleRequest, *, app_context: AppContext
) -> SuccessResponse:
    """Remove a named schedule without deleting archives or stopping an active run."""
    await app_context.scheduler.delete(request.schedule_id)
    return SuccessResponse(message="Schedule removed.")


@api_method("control_schedule", expose_to_plugins=False)
async def control_schedule(
    request: ControlScheduleRequest, *, app_context: AppContext
) -> SuccessResponse:
    """Queue a manual run/retry or pause/resume a revision-checked schedule."""
    await app_context.scheduler.control(request)
    return SuccessResponse(message="Schedule action accepted.")


@api_method("list_schedule_groups", required_scope=PluginScope.SCHEDULER_READ)
async def list_schedule_groups(
    request: ListExecutionGroupsRequest, *, app_context: AppContext
) -> ListExecutionGroupsResponse:
    """List paginated execution group summaries for a schedule."""
    return await app_context.scheduler.list_groups(
        request.schedule_id, limit=request.limit, offset=request.offset
    )


@api_method("get_execution_group", required_scope=PluginScope.SCHEDULER_READ)
async def get_execution_group(
    request: GetExecutionGroupRequest, *, app_context: AppContext
) -> ExecutionGroupDetail:
    """Read detailed per-target execution state for an execution group."""
    return await app_context.scheduler.get_group(request.group_id)


@api_method("retry_execution_group", expose_to_plugins=False)
async def retry_execution_group(
    request: RetryExecutionGroupRequest, *, app_context: AppContext
) -> ExecutionGroupDetail:
    """Retry failed, interrupted, skipped, or cancelled targets in an execution group in-place."""
    return await app_context.scheduler.retry_group(request.group_id)


@api_method("control_execution_group", expose_to_plugins=False)
async def control_execution_group(
    request: ControlExecutionGroupRequest, *, app_context: AppContext
) -> ExecutionGroupDetail:
    """Pause, resume, or cancel an execution group."""
    return await app_context.scheduler.control_group(request)


@api_method("list_scheduler_targets", required_scope=PluginScope.SCHEDULER_READ)
async def list_scheduler_targets(
    request: ListTargetOptionsRequest, *, app_context: AppContext
) -> ListTargetOptionsResponse:
    """Enumerate selectable resource options for a registered target adapter."""
    return await app_context.scheduler.list_targets(request.resource_type)
