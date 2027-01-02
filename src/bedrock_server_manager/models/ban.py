"""Serializable ban API and HTTP contracts."""

from datetime import datetime
from typing import Self

from pydantic import Field, model_validator

from .common import (
    APIRequest,
    APIResponse,
    BatchOperationResponse,
    BatchResultResponse,
    NonEmptyStr,
    ServerName,
    SuccessResponse,
    Xuid,
)


def _validate_unique_xuids(xuids: list[str]) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for raw_xuid in xuids:
        key = raw_xuid.strip()
        if key in seen:
            duplicates.append(raw_xuid)
        seen.add(key)
    if duplicates:
        raise ValueError(f"Duplicate XUIDs are not allowed: {', '.join(duplicates)}")


def _validate_iso_timestamp(value: str) -> str:
    raw = value.strip()
    if not raw:
        raise ValueError("expires_at must be a non-empty ISO-8601 timestamp.")
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(
            "expires_at must be a valid ISO-8601 timestamp with timezone offset."
        ) from exc
    if parsed.tzinfo is None:
        raise ValueError("expires_at must include a timezone offset or trailing 'Z'.")
    return raw


class BanInfo(APIResponse):
    id: int | None = None
    server_name: str | None = None
    is_global: bool = False
    player_name: str
    xuid: str
    reason: str | None = None
    banned_at: str | None = None
    expires_at: str | None = None
    banned_by: str | None = None
    unban_schedule_id: str | None = None
    alias: str | None = None


class BanPlayerPayload(APIRequest):
    """Single player entry for server or global ban batch addition."""

    xuid: Xuid
    name: NonEmptyStr
    reason: str | None = None
    expires_at: str | None = None
    duration_seconds: int | None = Field(default=None, ge=60, le=315360000)

    @model_validator(mode="after")
    def validate_expiry(self) -> Self:
        if self.expires_at is not None and self.duration_seconds is not None:
            raise ValueError(
                "Provide either 'expires_at' or 'duration_seconds', not both."
            )
        if self.expires_at is not None:
            _validate_iso_timestamp(self.expires_at)
        return self


class BanAddRequest(APIRequest):
    """Request model for adding or updating server or global bans."""

    players: list[BanPlayerPayload] = Field(
        ..., min_length=1, description="List of players to ban."
    )

    @model_validator(mode="after")
    def unique_xuids(self) -> Self:
        _validate_unique_xuids([player.xuid for player in self.players])
        return self


class BanRemoveRequest(APIRequest):
    """Request model for removing server or global bans by XUID."""

    players: list[NonEmptyStr] = Field(
        ..., min_length=1, description="List of player XUIDs to unban."
    )
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def unique_xuids(self) -> Self:
        _validate_unique_xuids(self.players)
        return self


class AddServerBanRequest(BanAddRequest):
    server_name: ServerName
    actor_user_id: int | None = None
    actor_username: str | None = None


class AddServerBanResponse(BatchOperationResponse):
    pass


class RemoveServerBanRequest(BanRemoveRequest):
    server_name: ServerName
    actor_user_id: int | None = None
    actor_username: str | None = None


class RemoveServerBanResponse(BatchOperationResponse):
    pass


class GetServerBansRequest(APIRequest):
    server_name: ServerName
    include_global: bool = False
    include_expired: bool = True


class GetServerBansResponse(SuccessResponse):
    bans: list[BanInfo]


class AddGlobalBanRequest(BanAddRequest):
    actor_user_id: int | None = None
    actor_username: str | None = None


class AddGlobalBanResponse(BatchResultResponse):
    """Batch response for adding or updating global bans."""


class RemoveGlobalBanRequest(BanRemoveRequest):
    actor_user_id: int | None = None
    actor_username: str | None = None


class RemoveGlobalBanResponse(BatchResultResponse):
    """Batch response for removing global bans."""


class GetGlobalBansRequest(APIRequest):
    include_expired: bool = True


class GetGlobalBansResponse(SuccessResponse):
    bans: list[BanInfo]
