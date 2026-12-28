"""Serializable allowlist API and HTTP contracts."""

from typing import Annotated, Self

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


def _validate_unique_player_names(names: list[str]) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for raw_name in names:
        key = raw_name.strip().lower()
        if key in seen:
            duplicates.append(raw_name)
        seen.add(key)
    if duplicates:
        raise ValueError(
            f"Duplicate player names are not allowed: {', '.join(duplicates)}"
        )


class AllowlistPlayer(APIResponse):
    name: NonEmptyStr
    xuid: str | None = None
    ignoresPlayerLimit: bool = False
    alias: str | None = None


class AllowlistPlayerPayload(APIRequest):
    """Single player entry for allowlist batch addition."""

    name: NonEmptyStr
    ignoresPlayerLimit: bool = False
    xuid: Xuid | None = None
    alias: Annotated[str, Field(strict=True, max_length=80)] | None = None


class AllowlistAddPayload(APIRequest):
    """Request model for adding players to the allowlist."""

    players: list[AllowlistPlayerPayload] = Field(
        ..., min_length=1, description="List of players to add to the allowlist."
    )

    @model_validator(mode="after")
    def unique_player_names(self) -> Self:
        _validate_unique_player_names([player.name for player in self.players])
        return self


class AllowlistRemovePayload(APIRequest):
    """Request model for removing players from the allowlist."""

    players: list[NonEmptyStr] = Field(
        ..., min_length=1, description="List of player gamertags to remove."
    )

    @model_validator(mode="after")
    def unique_player_names(self) -> Self:
        _validate_unique_player_names(self.players)
        return self


class AddToAllowlistRequest(AllowlistAddPayload):
    server_name: ServerName


class AddToAllowlistResponse(BatchOperationResponse):
    pass


class GetAllowlistRequest(APIRequest):
    server_name: ServerName


class GetAllowlistResponse(SuccessResponse):
    players: list[AllowlistPlayer]


class RemoveFromAllowlistRequest(AllowlistRemovePayload):
    server_name: ServerName


class RemoveFromAllowlistResponse(BatchOperationResponse):
    pass
