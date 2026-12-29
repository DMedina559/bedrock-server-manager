"""BSM-independent execution planner for multi-target and composite schedules."""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from ..error import UserInputError
from ..foundation.serialization import to_plain_json_data
from .engine import signature
from .tasks import TaskDefinition


def _canonical_json(payload: dict[str, Any]) -> str:
    """Serialize ``payload`` deterministically so types and delimiters never collide."""
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def build_idempotency_key(
    slot: str,
    target_key: str,
    *,
    target_payload: dict[str, Any] | None = None,
) -> str:
    """Build a deterministic, collision-free, index-safe idempotency key."""
    if target_payload is not None:
        digest = hashlib.sha256(_canonical_json(target_payload).encode()).hexdigest()[
            :32
        ]
        return f"{slot[:220]}:{digest}"
    raw = f"{slot}:{target_key}"
    if len(raw) <= 255:
        return raw
    digest = hashlib.sha256(raw.encode()).hexdigest()[:32]
    return f"{slot[:220]}:{digest}"


def build_target_key(target_payload: dict[str, Any] | None) -> str:
    """Build a deterministic string key identifying a single planned target unit."""
    if not target_payload:
        return "global"
    parts = [f"{k}:{target_payload[k]}" for k in sorted(target_payload)]
    key = "|".join(parts)
    ambiguous = any(
        not isinstance(v, str) or "|" in v or ":" in v for v in target_payload.values()
    )
    if not ambiguous and len(key) <= 200:
        return key
    digest = hashlib.sha256(_canonical_json(target_payload).encode()).hexdigest()[:16]
    prefix = key[:180]
    return f"{prefix}#{digest}"


@dataclass(frozen=True)
class PlannedTarget:
    """A single concrete execution unit produced by :class:`ExecutionPlanner`."""

    execution_id: str
    target_key: str
    target_payload: dict[str, Any] | None
    sequence_index: int
    not_before: str | None
    idempotency_key: str

    def to_repo_dict(self) -> dict[str, Any]:
        """Serialize to the dictionary shape expected by repository creation."""
        return {
            "execution_id": self.execution_id,
            "target_key": self.target_key,
            "target_payload": self.target_payload,
            "sequence_index": self.sequence_index,
            "status": "pending",
            "attempts": 0,
            "retry_count": 0,
            "not_before": self.not_before,
            "idempotency_key": self.idempotency_key,
        }


@dataclass(frozen=True)
class ExecutionPlan:
    """Expanded execution group plan ready for durable persistence."""

    group_id: str
    schedule_id: str
    slot: str
    trigger_type: str
    execution_mode: str
    delay_seconds: int
    max_concurrency: int | None
    continue_on_failure: bool
    targets: tuple[PlannedTarget, ...]
    task_name: str = ""
    options_snapshot: dict[str, Any] | None = None
    config_revision: str | None = None


class ExecutionPlanner:
    """Validate target payloads and expand schedules into concrete execution units."""

    def __init__(self, *, max_fan_out: int = 250):
        self.max_fan_out = max(1, int(max_fan_out))

    def validate_targets(
        self,
        definition: TaskDefinition,
        raw_targets: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Validate ``raw_targets`` against ``definition.target_model``."""
        if definition.target_model is None:
            if raw_targets is None or raw_targets == {}:
                return None
            raise UserInputError(
                f"Scheduled task '{definition.name}' does not accept targets"
            )
        if not isinstance(raw_targets, dict) or not raw_targets:
            raise UserInputError(
                f"Scheduled task '{definition.name}' requires target selections"
            )
        try:
            validated = definition.target_model.model_validate_json(
                json.dumps(raw_targets), strict=True
            )
        except ValueError as error:
            raise UserInputError(
                f"Invalid targets for scheduled task '{definition.name}': {error}"
            ) from error
        plain = to_plain_json_data(validated)
        if not isinstance(plain, dict):
            raise UserInputError("Validated target payload must be a JSON object")
        return plain

    def validate_execution(
        self,
        definition: TaskDefinition,
        execution: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Validate execution policy compatibility with ``definition``."""
        policy = {
            "mode": "parallel",
            "delay_seconds": 0,
            "max_concurrency": None,
            "continue_on_failure": True,
            "overlap_policy": "skip",
        }
        if isinstance(execution, dict):
            policy.update(execution)
        mode = str(policy.get("mode") or "parallel")
        if mode not in definition.execution_modes:
            allowed = ", ".join(definition.execution_modes)
            raise UserInputError(
                f"Execution mode '{mode}' is not supported by task '{definition.name}' "
                f"(allowed: {allowed})"
            )
        return policy

    def expand_units(
        self,
        definition: TaskDefinition,
        validated_targets: dict[str, Any] | None,
    ) -> list[tuple[str, dict[str, Any] | None]]:
        """Expand validated target selections into ordered ``(target_key, payload)`` pairs."""
        if definition.target_model is None or validated_targets is None:
            return [("global", None)]

        if not definition.fan_out:
            return [("batch", dict(validated_targets))]

        field_order = list(definition.target_model.model_fields.keys())
        list_fields: list[tuple[str, list[Any]]] = []
        scalar_fields: dict[str, Any] = {}
        for field_name in field_order:
            if field_name not in validated_targets:
                continue
            val = validated_targets[field_name]
            if isinstance(val, list):
                list_fields.append((field_name, list(val)))
            else:
                scalar_fields[field_name] = val

        if not list_fields:
            payload = dict(validated_targets)
            return [(build_target_key(payload), payload)]

        total_count = 1
        for _, items in list_fields:
            total_count *= len(items)
            if total_count > self.max_fan_out:
                raise UserInputError(
                    f"Target selection expands to more than {self.max_fan_out} "
                    "targets; reduce the selection or raise scheduler.max_fan_out"
                )

        units: list[tuple[str, dict[str, Any] | None]] = []
        keys = [name for name, _ in list_fields]
        value_lists = [items for _, items in list_fields]
        for combo in itertools.product(*value_lists):
            payload = dict(scalar_fields)
            for k, v in zip(keys, combo):
                payload[k] = v
            units.append((build_target_key(payload), payload))
        return units

    def plan(
        self,
        schedule_id: str,
        config: dict[str, Any],
        definition: TaskDefinition,
        *,
        slot: str,
        trigger_type: str = "scheduled",
        now: datetime | None = None,
        group_id: str | None = None,
    ) -> ExecutionPlan:
        """Build a complete :class:`ExecutionPlan` with initial ``not_before`` timestamps."""
        moment = now or datetime.now(timezone.utc)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)

        validated_targets = self.validate_targets(definition, config.get("targets"))
        policy = self.validate_execution(definition, config.get("execution"))
        units = self.expand_units(definition, validated_targets)

        mode = str(policy["mode"])
        delay_seconds = int(policy.get("delay_seconds", 0) or 0)
        max_concurrency = policy.get("max_concurrency")
        continue_on_failure = bool(policy.get("continue_on_failure", True))

        planned: list[PlannedTarget] = []
        for idx, (target_key, target_payload) in enumerate(units):
            not_before: str | None = None
            if mode == "staggered" and delay_seconds > 0 and idx > 0:
                not_before = (
                    moment + timedelta(seconds=idx * delay_seconds)
                ).isoformat()
            planned.append(
                PlannedTarget(
                    execution_id=uuid4().hex,
                    target_key=target_key,
                    target_payload=target_payload,
                    sequence_index=idx,
                    not_before=not_before,
                    idempotency_key=build_idempotency_key(
                        slot, target_key, target_payload=target_payload
                    ),
                )
            )

        return ExecutionPlan(
            group_id=group_id or uuid4().hex,
            schedule_id=schedule_id,
            slot=slot,
            trigger_type=trigger_type,
            execution_mode=mode,
            delay_seconds=delay_seconds,
            max_concurrency=max_concurrency,
            continue_on_failure=continue_on_failure,
            targets=tuple(planned),
            task_name=str(config.get("task") or definition.name),
            options_snapshot=dict(config.get("options") or {}),
            config_revision=signature(config),
        )
