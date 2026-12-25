"""Serializable contracts shared by API and HTTP domains; no runtime dependencies."""

from collections.abc import Mapping
from enum import StrEnum
from functools import lru_cache
from importlib.resources import files
from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    StringConstraints,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue

NonEmptyStr = Annotated[str, Field(strict=True, min_length=1, pattern=r".*\S.*")]
_MAX_UINT64 = (1 << 64) - 1


def validate_xuid(value: str) -> str:
    """Validate an Xbox User ID as an unsigned 64-bit integer string."""
    stripped = value.strip()
    if not stripped or not stripped.isascii() or not stripped.isdigit():
        raise ValueError(
            "XUID must be an unsigned 64-bit integer (0 to 18446744073709551615)."
        )
    if int(stripped) > _MAX_UINT64:
        raise ValueError(
            "XUID must be an unsigned 64-bit integer (0 to 18446744073709551615)."
        )
    return stripped


Xuid = Annotated[
    str,
    Field(
        strict=True,
        min_length=1,
        max_length=20,
        pattern=r"^\d{1,20}$",
        examples=["2535412345678901"],
    ),
    AfterValidator(validate_xuid),
]
ServerName = Annotated[
    str,
    Field(strict=True, min_length=1, pattern=r"^[a-zA-Z0-9_-]+$", examples=["example"]),
]
ResourceID = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
UserRole = Literal["admin", "moderator", "user"]
ContentCategory = Literal["worlds", "addons"]


class LifecyclePhase(StrEnum):
    STARTING = "starting"
    READY = "ready"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


def validate_password_size(value: SecretStr) -> SecretStr:
    if len(value.get_secret_value().encode("utf-8")) > 1024:
        raise ValueError("Password must be at most 1024 UTF-8 bytes.")
    return value


Password = Annotated[
    SecretStr, Field(min_length=1), AfterValidator(validate_password_size)
]


_BASE_COMMON_PASSWORDS = frozenset(
    {
        "password",
        "password1",
        "password123",
        "12345678",
        "123456789",
        "qwerty123",
        "abcdefgh",
        "letmein123",
        "minecraft",
        "changeme",
        "passwordpassword",
        "password123456789",
        "123456789012345",
        "12345678901234567890",
        "qwertyuiopasdfgh",
        "letmeinletmeinletmein",
        "bedrockservermanager",
        "minecraftminecraft",
        "changemechangeme",
    }
)


@lru_cache(maxsize=1)
def _load_common_passwords() -> frozenset[str]:
    """Lazily load immutable packaged public password blocklist (>= 8 chars)."""
    return _BASE_COMMON_PASSWORDS | frozenset(
        line.casefold()
        for line in files("bedrock_server_manager")
        .joinpath("data/common-passwords.txt")
        .read_text(encoding="utf-8")
        .splitlines()
        if len(line) >= 8
    )


def __getattr__(name: str) -> frozenset[str]:
    if name == "COMMON_PASSWORDS":
        return _load_common_passwords()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def validate_new_password(value: SecretStr) -> SecretStr:
    text = value.get_secret_value()
    if len(text) < 8:
        raise ValueError(
            "Use at least 8 characters; a memorable passphrase works well."
        )
    if text.casefold() in _load_common_passwords() or len(set(text)) < 4:
        raise ValueError("Choose a less common password or passphrase.")
    return validate_password_size(value)


NewPassword = Annotated[
    SecretStr,
    Field(min_length=8, max_length=1024),
    AfterValidator(validate_new_password),
]


class DataContract(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        hide_input_in_errors=True,
        strict=True,
        frozen=True,
        revalidate_instances="always",
        validate_default=True,
        allow_inf_nan=False,
    )


class StateRevision(DataContract):
    """Optional for legacy producers; compare revisions only within an epoch."""

    epoch: str | None = None
    revision: int | None = Field(default=None, ge=1, le=2**53 - 1)

    @model_validator(mode="after")
    def validate_revision_pair(self) -> Self:
        if self.epoch is not None and not self.epoch.strip():
            raise ValueError("epoch must not be blank")
        if (self.epoch is None) != (self.revision is None):
            raise ValueError("epoch and revision must be supplied together")
        return self


class FailureInfo(DataContract):
    code: Literal[
        "validation_error",
        "not_found",
        "conflict",
        "forbidden",
        "unauthorized",
        "http_error",
        "operation_canceled",
        "invalid_server_name",
        "server_start_failed",
        "server_stop_failed",
        "server_error",
        "application_error",
        "internal_error",
        "unavailable",
        "operation_incomplete",
        "file_error",
        "storage_error",
        "configuration_error",
        "network_error",
        "system_error",
    ]
    message: str
    details: dict[str, JsonValue] = Field(default_factory=dict)


class ClassifiedFailure(DataContract):
    error: FailureInfo
    status_code: int = Field(ge=400, le=599)
    expected: bool


class CompletedItem(DataContract):
    outcome: Literal["completed"] = "completed"
    path: str | None = None
    reason: None = None
    error: None = None


class SkippedItem(DataContract):
    outcome: Literal["skipped"] = "skipped"
    path: None = None
    reason: str
    error: None = None


class FailedItem(DataContract):
    outcome: Literal["failed"] = "failed"
    path: None = None
    reason: str | None = None
    error: FailureInfo


ItemResult = Annotated[
    CompletedItem | SkippedItem | FailedItem, Field(discriminator="outcome")
]


class CleanupResult(DataContract):
    deleted: list[str] = Field(default_factory=list)
    retained: list[str] = Field(default_factory=list)
    failures: dict[str, FailureInfo] = Field(default_factory=dict)

    outcome: Literal["completed", "partial", "failed", "noop"] = "noop"

    @model_validator(mode="before")
    @classmethod
    def derive_outcome(cls, data: object) -> object:
        if isinstance(data, dict):
            data = dict(data)
            failures, deleted = data.get("failures", {}), data.get("deleted", [])
            expected = (
                "partial"
                if failures and deleted
                else "failed" if failures else "completed" if deleted else "noop"
            )
            if "outcome" in data and data["outcome"] != expected:
                raise ValueError("Cleanup outcome must match its items.")
            data["outcome"] = expected
        return data

    @model_validator(mode="after")
    def coherent_outcome(self) -> Self:
        expected = (
            "partial"
            if self.failures and self.deleted
            else "failed" if self.failures else "completed" if self.deleted else "noop"
        )
        if self.outcome != expected:
            raise ValueError("Cleanup outcome must match its items.")
        if set(self.deleted) & (set(self.retained) | self.failures.keys()):
            raise ValueError("Deleted paths cannot also be retained or failed.")
        return self


class DeliveryResult(DataContract):
    targeted: int = Field(default=0, ge=0)
    sent: int = Field(default=0, ge=0)
    unavailable: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def coherent_counts(self) -> Self:
        if self.targeted != self.sent + self.unavailable + self.failed:
            raise ValueError("Every targeted recipient must have an outcome.")
        return self

    @classmethod
    def combine(cls, items: list["DeliveryResult"]) -> "DeliveryResult":
        return cls(
            **{
                key: sum(getattr(item, key) for item in items)
                for key in cls.model_fields
            }
        )


class BanMutation(DataContract):
    outcome: Literal["added", "updated", "removed"]
    message: str


class ResourceFailure(DataContract):
    resource: str
    error: FailureInfo


class PlayerScanError(DataContract):
    server: str
    error: FailureInfo


class PlayerScanDetails(DataContract):
    total_entries_in_logs: int = Field(ge=0)
    unique_players_submitted_for_saving: int = Field(ge=0)
    actually_saved_or_updated_in_db: int = Field(ge=0)
    scan_errors: list[PlayerScanError] = Field(default_factory=list)

    @model_validator(mode="after")
    def coherent_counts(self) -> Self:
        if not (
            self.actually_saved_or_updated_in_db
            <= self.unique_players_submitted_for_saving
            <= self.total_entries_in_logs
        ):
            raise ValueError("Saved, unique, and discovered counts must be coherent.")
        return self


class CommittedMutationResult(DataContract):
    committed: Literal[True] = True
    action: str
    resource: str
    recovery_error: FailureInfo


class APIRequest(DataContract):
    """Strict input validation before side effects."""


class APIResponse(DataContract):
    """Validated transport output."""


class APIErrorResponse(FailureInfo, APIResponse):
    """Safe serialized failure; Python callers receive exceptions."""


PermissionLevel = Annotated[
    Literal["visitor", "member", "operator"],
    BeforeValidator(lambda value: value.lower() if isinstance(value, str) else value),
]
PackType = Annotated[
    Literal["behavior", "resource"],
    BeforeValidator(lambda value: value.lower() if isinstance(value, str) else value),
]


class SuccessResponse(APIResponse):
    status: Literal["success"] = "success"
    message: str | None = None


class PartialResponse(APIResponse):
    status: Literal["success", "partial"] = "success"
    message: str | None = None


class BatchResultResponse(APIResponse):
    """Standardized batch response for multi-item mutations."""

    status: Literal["success", "partial", "skipped", "failed"] = "success"
    message: str
    applied: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    failed: dict[str, FailureInfo] = Field(default_factory=dict)

    @staticmethod
    def _expected_status(
        applied: list[str], skipped: list[str], failed: Mapping[str, object]
    ) -> Literal["success", "partial", "skipped", "failed"]:
        if failed:
            return "partial" if (applied or skipped) else "failed"
        if applied and skipped:
            return "partial"
        if skipped:
            return "skipped"
        return "success"

    @model_validator(mode="before")
    @classmethod
    def derive_status(cls, data: object) -> object:
        if isinstance(data, dict) and "status" not in data:
            data = dict(data)
            data["status"] = cls._expected_status(
                data.get("applied", []),
                data.get("skipped", []),
                data.get("failed", {}),
            )
        return data

    @model_validator(mode="after")
    def coherent_batch_result(self) -> Self:
        expected = self._expected_status(self.applied, self.skipped, self.failed)
        if self.status != expected:
            raise ValueError(
                f"Batch status '{self.status}' does not match items (expected '{expected}')."
            )
        applied_set = set(self.applied)
        skipped_set = set(self.skipped)
        failed_set = set(self.failed.keys())
        if (
            (applied_set & skipped_set)
            or (applied_set & failed_set)
            or (skipped_set & failed_set)
        ):
            raise ValueError(
                "Batch result keys must be disjoint across applied, skipped, and failed."
            )
        return self


class BatchOperationResponse(BatchResultResponse):
    """Standardized batch response for multi-player access control mutations."""

    server_name: ServerName


def action_response_schema(schema: JsonSchemaValue, model: type[BaseModel]) -> None:
    """Describe successful data requirements that do not apply to skipped work."""
    fields = getattr(model, "required_on_success", ())
    if fields:
        schema["allOf"] = [
            {
                "if": {"properties": {"status": {"const": "success"}}},
                "then": {
                    "required": list(fields),
                    "properties": {
                        field: {"not": {"type": "null"}} for field in fields
                    },
                },
            }
        ]


class ActionResponse(APIResponse):
    model_config = ConfigDict(json_schema_extra=action_response_schema)

    status: Literal["success", "skipped", "partial"] = "success"
    message: str
    required_on_success: ClassVar[tuple[str, ...]] = ()

    @model_validator(mode="after")
    def check_success_data(self) -> Self:
        if self.status == "success":
            for field in self.required_on_success:
                if getattr(self, field) is None:
                    raise ValueError(f"Successful response requires {field}")
        return self


class PlayerInfo(APIResponse):
    name: str
    xuid: str


class ServerSummary(StateRevision):
    players_available: bool = True
    name: str
    status: str
    version: str
    player_count: int = Field(default=0, ge=0)
    players: list[PlayerInfo] = Field(default_factory=list)

    @model_validator(mode="after")
    def coherent_player_count(self) -> Self:
        if self.player_count != len(self.players):
            raise ValueError("player_count must match the player list")
        return self


class ErrorEnvelope(APIResponse):
    error: APIErrorResponse


__all__ = [
    "DataContract",
    "FailureInfo",
    "ClassifiedFailure",
    "CompletedItem",
    "SkippedItem",
    "FailedItem",
    "ItemResult",
    "CleanupResult",
    "DeliveryResult",
    "BanMutation",
    "BatchOperationResponse",
    "BatchResultResponse",
    "ResourceFailure",
    "PlayerScanError",
    "PlayerScanDetails",
    "CommittedMutationResult",
    "Password",
    "NewPassword",
    "validate_password_size",
    "validate_new_password",
    "ResourceID",
    "UserRole",
    "ContentCategory",
    "APIRequest",
    "APIResponse",
    "APIErrorResponse",
    "NonEmptyStr",
    "Xuid",
    "validate_xuid",
    "ServerName",
    "PermissionLevel",
    "PackType",
    "SuccessResponse",
    "ActionResponse",
    "PlayerInfo",
    "StateRevision",
    "ServerSummary",
    "ErrorEnvelope",
    "PartialResponse",
    "action_response_schema",
]
