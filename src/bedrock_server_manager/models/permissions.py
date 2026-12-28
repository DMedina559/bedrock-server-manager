"""Serializable permissions API and HTTP contracts."""

from typing import Self

from pydantic import Field, model_validator

from .common import (
    APIRequest,
    APIResponse,
    BatchOperationResponse,
    NonEmptyStr,
    PermissionLevel,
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


class PlayerPermission(APIResponse):
    xuid: str
    name: str
    permission_level: str
    alias: str | None = None


class PlayerPermissionPayload(APIRequest):
    """Represent a single player's permission entry sent from the client."""

    xuid: Xuid
    name: NonEmptyStr | None = None
    permission: PermissionLevel


class PermissionsSetPayload(APIRequest):
    """Request model for setting multiple player permissions."""

    players: list[PlayerPermissionPayload] = Field(
        ..., min_length=1, description="List of player permission entries."
    )

    @model_validator(mode="after")
    def unique_xuids(self) -> Self:
        _validate_unique_xuids([player.xuid for player in self.players])
        return self


class SetPermissionsRequest(PermissionsSetPayload):
    server_name: ServerName


class SetPermissionsResponse(BatchOperationResponse):
    pass


class PermissionsRemovePayload(APIRequest):
    """Request model for removing multiple player permissions by XUID."""

    players: list[NonEmptyStr] = Field(
        ...,
        min_length=1,
        description="List of player XUIDs to remove from permissions.",
    )

    @model_validator(mode="after")
    def unique_xuids(self) -> Self:
        _validate_unique_xuids(self.players)
        return self


class RemovePermissionsRequest(PermissionsRemovePayload):
    server_name: ServerName


class RemovePermissionsResponse(BatchOperationResponse):
    pass


class GetPermissionsRequest(APIRequest):
    server_name: ServerName


class GetPermissionsResponse(SuccessResponse):
    permissions: list[PlayerPermission]
