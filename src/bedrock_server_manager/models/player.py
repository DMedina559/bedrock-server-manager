"""Serializable player API and HTTP contracts."""

from typing import Self

from pydantic import Field, model_validator

from .common import (
    APIRequest,
    BatchResultResponse,
    NonEmptyStr,
    PartialResponse,
    PlayerInfo,
    PlayerScanDetails,
    PlayerScanError,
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


class PlayerPayload(APIRequest):
    """Single player entry for adding or updating the global player database."""

    name: NonEmptyStr
    xuid: Xuid


class AddPlayersPayload(APIRequest):
    """Request model for manually adding or updating players in the database."""

    players: list[PlayerPayload] = Field(
        ...,
        min_length=1,
        description="List of players to add or update in the global player database.",
    )

    @model_validator(mode="after")
    def unique_xuids(self) -> Self:
        _validate_unique_xuids([player.xuid for player in self.players])
        return self


class AddPlayersManuallyRequest(AddPlayersPayload):
    pass


class AddPlayersManuallyResponse(BatchResultResponse):
    """Batch response for adding or updating global players."""


class UpdatePlayerPayload(APIRequest):
    """Request model for updating an existing player's gamertag or XUID."""

    name: NonEmptyStr
    xuid: Xuid


class UpdatePlayerRequest(UpdatePlayerPayload):
    current_xuid: NonEmptyStr


class UpdatePlayerResponse(SuccessResponse):
    """Response model for updating an existing player."""

    player: PlayerInfo


class RemovePlayersPayload(APIRequest):
    """Request model for removing players from the global player database by XUID."""

    players: list[NonEmptyStr] = Field(
        ...,
        min_length=1,
        description="List of player XUIDs to remove from the global player database.",
    )

    @model_validator(mode="after")
    def unique_xuids(self) -> Self:
        _validate_unique_xuids(self.players)
        return self


class RemovePlayersRequest(RemovePlayersPayload):
    pass


class RemovePlayersResponse(BatchResultResponse):
    """Batch response for removing global players."""


class GetAllKnownPlayersRequest(APIRequest):
    pass


class GetAllKnownPlayersResponse(SuccessResponse):
    players: list[PlayerInfo]


class ScanAndUpdatePlayerDbRequest(APIRequest):
    pass


class ScanAndUpdatePlayerDbResponse(PartialResponse):
    details: PlayerScanDetails


__all__ = [
    "PlayerScanDetails",
    "PlayerScanError",
    "PlayerPayload",
    "AddPlayersPayload",
    "AddPlayersManuallyRequest",
    "AddPlayersManuallyResponse",
    "UpdatePlayerPayload",
    "UpdatePlayerRequest",
    "UpdatePlayerResponse",
    "RemovePlayersPayload",
    "RemovePlayersRequest",
    "RemovePlayersResponse",
    "GetAllKnownPlayersRequest",
    "GetAllKnownPlayersResponse",
    "ScanAndUpdatePlayerDbRequest",
    "ScanAndUpdatePlayerDbResponse",
]
