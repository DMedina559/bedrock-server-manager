"""Serializable scheduler configuration, execution groups, and target models."""

from typing import Literal

from pydantic import Field, JsonValue, field_validator

from ..scheduler.targets import TargetOption
from ..state.settings import ScheduledTask
from .common import APIRequest, APIResponse


class ScheduleConfigurationView(ScheduledTask):
    """Read saved definitions even if this host has lost their timezone data."""

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        return value


class TargetExecutionEntry(APIResponse):
    """Per-target execution state inside an :class:`ExecutionGroupDetail`."""

    execution_id: str
    group_id: str
    schedule_id: str
    target_key: str
    target_payload: dict[str, JsonValue] | None = None
    sequence_index: int = 0
    status: str
    attempts: int = 0
    retry_count: int = 0
    not_before: str | None = None
    next_retry_at: str | None = None
    idempotency_key: str
    started_at: str | None = None
    finished_at: str | None = None
    correlation_id: str | None = None
    error: str | None = None
    task_name: str | None = None
    options_snapshot: dict[str, JsonValue] | None = None
    config_revision: str | None = None


class ExecutionGroupSummary(APIResponse):
    """Aggregate summary of a single multi-target schedule occurrence."""

    group_id: str
    schedule_id: str
    slot: str
    trigger_type: str = "scheduled"
    status: str
    execution_mode: str = "parallel"
    delay_seconds: int = 0
    max_concurrency: int | None = None
    continue_on_failure: bool = True
    total_targets: int = 0
    completed_targets: int = 0
    failed_targets: int = 0
    skipped_targets: int = 0
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    correlation_id: str | None = None
    error: str | None = None
    task_name: str | None = None
    options_snapshot: dict[str, JsonValue] | None = None
    config_revision: str | None = None


class ExecutionGroupDetail(ExecutionGroupSummary):
    """Detailed execution group including all child per-target executions."""

    targets: list[TargetExecutionEntry] = Field(default_factory=list)


class ScheduleEntry(APIResponse):
    schedule_id: str
    configuration: ScheduleConfigurationView
    available: bool
    missing_targets: list[str] = Field(default_factory=list)
    next_run_at: str | None = None
    revision: str | None = None
    next_attempt_at: str | None = None
    retry_exhausted: bool = False
    blocked_reason: str | None = None
    last_evaluated_at: str | None = None
    last_status: str | None = None
    last_success_at: str | None = None
    last_error: str | None = None
    attempts: int = 0
    recent_groups: list[ExecutionGroupSummary] = Field(default_factory=list)


class ListSchedulesRequest(APIRequest):
    server_name: str | None = None


class ListSchedulesResponse(APIResponse):
    server_time: str | None = None
    host_timezone: str | None = None
    timezone_database_available: bool = True
    timezones: list[str] = Field(default_factory=list)
    schedules: list[ScheduleEntry] = Field(default_factory=list)
    task_types: list[str] = Field(default_factory=list)
    task_definitions: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)
    target_adapters: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)


class SaveScheduleRequest(APIRequest):
    schedule_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")
    configuration: ScheduledTask


class DeleteScheduleRequest(APIRequest):
    schedule_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")


class ControlSchedulePayload(APIRequest):
    action: Literal["run_now", "pause", "resume", "retry"]
    revision: str | None = None


class ControlScheduleRequest(ControlSchedulePayload):
    schedule_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")


class ListExecutionGroupsRequest(APIRequest):
    schedule_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class ListExecutionGroupsResponse(APIResponse):
    schedule_id: str
    groups: list[ExecutionGroupSummary] = Field(default_factory=list)


class GetExecutionGroupRequest(APIRequest):
    group_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")


class RetryExecutionGroupRequest(APIRequest):
    group_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")


class ControlExecutionGroupPayload(APIRequest):
    action: Literal["pause", "resume", "cancel"]


class ControlExecutionGroupRequest(ControlExecutionGroupPayload):
    group_id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")


class ListTargetOptionsRequest(APIRequest):
    resource_type: str = Field(
        pattern=r"^[a-zA-Z0-9_.-]+(?::[a-zA-Z0-9_.-]+)?$", max_length=160
    )


class ListTargetOptionsResponse(APIResponse):
    resource_type: str
    label: str
    description: str = ""
    options: list[TargetOption] = Field(default_factory=list)
