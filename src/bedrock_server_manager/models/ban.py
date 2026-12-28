"""Serializable ban API and HTTP contracts."""

from typing import Self

from pydantic import Field, model_validator

from .common import (
    APIRequest,
    APIResponse,
    BatchOperationResponse,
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


class BanInfo(APIResponse):
    player_name: str
    xuid: str
    reason: str | None = None
    banned_at: str | None = None
    alias: str | None = None


class BanPlayerPayload(APIRequest):
    """Single player entry for server ban batch addition."""

    xuid: Xuid
    name: NonEmptyStr
    reason: str | None = None


class BanAddRequest(APIRequest):
    """Request model for adding or updating server bans."""

    players: list[BanPlayerPayload] = Field(
        ..., min_length=1, description="List of players to ban."
    )

    @model_validator(mode="after")
    def unique_xuids(self) -> Self:
        _validate_unique_xuids([player.xuid for player in self.players])
        return self


class BanRemoveRequest(APIRequest):
    """Request model for removing server bans by XUID."""

    players: list[NonEmptyStr] = Field(
        ..., min_length=1, description="List of player XUIDs to unban."
    )

    @model_validator(mode="after")
    def unique_xuids(self) -> Self:
        _validate_unique_xuids(self.players)
        return self


class AddServerBanRequest(BanAddRequest):
    server_name: ServerName


class AddServerBanResponse(BatchOperationResponse):
    pass


class RemoveServerBanRequest(BanRemoveRequest):
    server_name: ServerName


class RemoveServerBanResponse(BatchOperationResponse):
    pass


class GetServerBansRequest(APIRequest):
    server_name: ServerName


class GetServerBansResponse(SuccessResponse):
    bans: list[BanInfo]
