"""Serializable player API and HTTP contracts."""

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, model_validator

from .common import (
    APIRequest,
    APIResponse,
    BatchOperationResponse,
    BatchResultResponse,
    NonEmptyStr,
    PartialResponse,
    PlayerScanDetails,
    PlayerScanError,
    ServerName,
    SuccessResponse,
    Xuid,
)

PlayerAlias = Annotated[str, Field(strict=True, max_length=80)]
PlayerNotes = Annotated[str, Field(strict=True, max_length=2000)]
PlayerId = Annotated[int, Field(strict=True, ge=1)]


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


def _validate_unique_names(names: list[str]) -> None:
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


def _validate_unique_player_ids(player_ids: list[int]) -> None:
    seen: set[int] = set()
    duplicates: list[str] = []
    for pid in player_ids:
        if pid in seen:
            duplicates.append(str(pid))
        seen.add(pid)
    if duplicates:
        raise ValueError(
            f"Duplicate player IDs are not allowed: {', '.join(duplicates)}"
        )


class KnownPlayerInfo(APIResponse):
    """Full known or pending player directory record."""

    id: int
    name: str
    xuid: str | None = None
    alias: str | None = None
    notes: str | None = None
    user_id: int | None = None
    linked_username: str | None = None
    is_online: bool = False
    online_servers: list[str] = Field(default_factory=list)
    last_server: str | None = None
    last_seen_at: str | None = None
    first_seen_at: str | None = None
    custom: dict[str, JsonValue] = Field(default_factory=dict)


class PlayerPayload(APIRequest):
    """Single player entry for adding or updating the global player database."""

    name: NonEmptyStr
    xuid: Xuid | None = None
    alias: PlayerAlias | None = None
    notes: PlayerNotes | None = None


class AddPlayersPayload(APIRequest):
    """Request model for manually adding or updating players in the database."""

    players: list[PlayerPayload] = Field(
        ...,
        min_length=1,
        description="List of players to add or update in the global player database.",
    )

    @model_validator(mode="after")
    def unique_identities(self) -> Self:
        _validate_unique_xuids(
            [player.xuid for player in self.players if player.xuid is not None]
        )
        _validate_unique_names([player.name for player in self.players])
        return self


class AddPlayersManuallyRequest(AddPlayersPayload):
    pass


class AddPlayersManuallyResponse(BatchResultResponse):
    """Batch response for adding or updating global players."""


class UpdatePlayerPayload(APIRequest):
    """Request model for updating an existing player's gamertag, XUID, alias, or notes."""

    name: NonEmptyStr
    xuid: Xuid | None = None
    alias: PlayerAlias | None = None
    notes: PlayerNotes | None = None


class UpdatePlayerRequest(UpdatePlayerPayload):
    player_id: PlayerId


class UpdatePlayerResponse(SuccessResponse):
    """Response model for updating an existing player."""

    player: KnownPlayerInfo


class LinkPlayerUserPayload(APIRequest):
    """Request model for linking or unlinking a BSM user account on a player."""

    user_id: PlayerId | None = None


class LinkPlayerUserRequest(LinkPlayerUserPayload):
    player_id: PlayerId


class LinkPlayerUserResponse(SuccessResponse):
    """Response model for linking or unlinking a BSM user account on a player."""

    player: KnownPlayerInfo


class RemovePlayersPayload(APIRequest):
    """Request model for removing players from the global player database by ID."""

    player_ids: list[PlayerId] = Field(
        ...,
        min_length=1,
        description="List of player IDs to remove from the global player database.",
    )

    @model_validator(mode="after")
    def unique_player_ids(self) -> Self:
        _validate_unique_player_ids(self.player_ids)
        return self


class RemovePlayersRequest(RemovePlayersPayload):
    pass


class RemovePlayersResponse(BatchResultResponse):
    """Batch response for removing global players."""


class GetPlayerRequest(APIRequest):
    player_id: PlayerId


class GetPlayerResponse(SuccessResponse):
    player: KnownPlayerInfo


class PlayerSessionInfo(APIResponse):
    """Recorded player session entry on a Bedrock server."""

    id: int
    server_name: str
    connected_at: str
    disconnected_at: str | None = None
    duration_seconds: int = Field(ge=0)
    is_active: bool = False
    disconnect_reason: str | None = None


class PlayerServerPlaytime(APIResponse):
    """Per-server playtime and session summary for a player."""

    server_name: str
    session_count: int = Field(ge=0)
    total_playtime_seconds: int = Field(ge=0)
    last_seen_at: str | None = None


class PlayerNameHistoryEntry(APIResponse):
    """Previously observed gamertag for a player XUID."""

    name: str
    replaced_by: str
    changed_at: str


class GetPlayerHistoryRequest(APIRequest):
    """Request model for reading a player's session history."""

    player_id: PlayerId
    limit: int = Field(default=50, ge=1, le=200)


class GetPlayerHistoryResponse(SuccessResponse):
    """Response model for a player's session history, playtime totals, and past gamertags."""

    player_id: int
    total_sessions: int = Field(ge=0)
    total_playtime_seconds: int = Field(ge=0)
    per_server: list[PlayerServerPlaytime] = Field(default_factory=list)
    sessions: list[PlayerSessionInfo] = Field(default_factory=list)
    name_history: list[PlayerNameHistoryEntry] = Field(default_factory=list)


class GetAllKnownPlayersRequest(APIRequest):
    pass


class GetAllKnownPlayersResponse(SuccessResponse):
    players: list[KnownPlayerInfo]


class ScanAndUpdatePlayerDbRequest(APIRequest):
    pass


class ScanAndUpdatePlayerDbResponse(PartialResponse):
    details: PlayerScanDetails


class GetPlayerCustomValueRequest(APIRequest):
    """Read a custom dot-path key from a player's plugin metadata."""

    player_id: PlayerId
    key: NonEmptyStr


class GetPlayerCustomValueResponse(SuccessResponse):
    """Response model for reading a player custom key."""

    player_id: int
    key: str
    found: bool
    value: JsonValue = None


class PlayerCustomValuePayload(APIRequest):
    """Request payload for writing a custom dot-path key on a player."""

    key: NonEmptyStr
    value: JsonValue


class SetPlayerCustomValueRequest(PlayerCustomValuePayload):
    player_id: PlayerId


class SetPlayerCustomValueResponse(SuccessResponse):
    """Response model for writing a player custom key."""

    player_id: int
    key: str
    custom: dict[str, JsonValue] = Field(default_factory=dict)


class DeletePlayerCustomValueRequest(APIRequest):
    """Delete a custom dot-path key from a player's plugin metadata."""

    player_id: PlayerId
    key: NonEmptyStr


class DeletePlayerCustomValueResponse(SuccessResponse):
    """Response model for deleting a player custom key."""

    player_id: int
    key: str
    deleted: bool
    custom: dict[str, JsonValue] = Field(default_factory=dict)


ModerationAction = Literal["ban", "unban", "kick", "warn"]


class PlayerModerationEventInfo(APIResponse):
    """Recorded moderation event for a player."""

    id: int
    player_id: int | None = None
    xuid: str | None = None
    player_name: str
    server_name: str | None = None
    action: ModerationAction
    reason: str | None = None
    expires_at: str | None = None
    actor_user_id: int | None = None
    actor_username: str | None = None
    created_at: str


class AddPlayerWarningPayload(APIRequest):
    """Request payload for issuing an administrative warning to a player."""

    reason: Annotated[str, Field(strict=True, min_length=1, max_length=500)]
    server_name: ServerName | None = None


class AddPlayerWarningRequest(AddPlayerWarningPayload):
    player_id: PlayerId
    actor_user_id: int | None = None
    actor_username: str | None = None


class AddPlayerWarningResponse(SuccessResponse):
    """Response model for issuing an administrative warning."""

    event: PlayerModerationEventInfo


class GetPlayerModerationRequest(APIRequest):
    """Request model for reading a player's moderation history."""

    player_id: PlayerId
    action: ModerationAction | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class GetPlayerModerationResponse(SuccessResponse):
    """Response model for a player's moderation history."""

    player_id: int
    total: int = Field(ge=0)
    events: list[PlayerModerationEventInfo] = Field(default_factory=list)


class KickPlayersPayload(APIRequest):
    """Request payload for kicking one or more online players from a server."""

    players: list[NonEmptyStr] = Field(
        ..., min_length=1, description="List of online player gamertags to kick."
    )
    reason: Annotated[str, Field(strict=True, max_length=255)] | None = None

    @model_validator(mode="after")
    def unique_names(self) -> Self:
        _validate_unique_names(self.players)
        return self


class KickPlayersRequest(KickPlayersPayload):
    server_name: ServerName
    actor_user_id: int | None = None
    actor_username: str | None = None


class KickPlayersResponse(BatchOperationResponse):
    """Batch response for kicking online players."""


MessageDisplayMode = Literal["tell", "title", "actionbar"]


class MessagePlayersPayload(APIRequest):
    """Request payload for sending a private message/title to online players."""

    players: list[NonEmptyStr] = Field(
        ..., min_length=1, description="List of online player gamertags to message."
    )
    message: Annotated[str, Field(strict=True, min_length=1, max_length=500)]
    mode: MessageDisplayMode = "tell"

    @model_validator(mode="after")
    def unique_names(self) -> Self:
        _validate_unique_names(self.players)
        return self


class MessagePlayersRequest(MessagePlayersPayload):
    server_name: ServerName


class MessagePlayersResponse(BatchOperationResponse):
    """Batch response for messaging online players."""


class TransferPlayersPayload(APIRequest):
    """Request payload for transferring online players to another server or host."""

    players: list[NonEmptyStr] = Field(
        ..., min_length=1, description="List of online player gamertags to transfer."
    )
    host: NonEmptyStr | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    target_server: ServerName | None = None

    @model_validator(mode="after")
    def validate_destination(self) -> Self:
        _validate_unique_names(self.players)
        if self.host is None and self.target_server is None:
            raise ValueError("Provide either 'host' or 'target_server'.")
        return self


class TransferPlayersRequest(TransferPlayersPayload):
    server_name: ServerName


class TransferPlayersResponse(BatchOperationResponse):
    """Batch response for transferring online players."""


__all__ = [
    "PlayerAlias",
    "PlayerNotes",
    "PlayerId",
    "KnownPlayerInfo",
    "PlayerScanDetails",
    "PlayerScanError",
    "PlayerPayload",
    "AddPlayersPayload",
    "AddPlayersManuallyRequest",
    "AddPlayersManuallyResponse",
    "UpdatePlayerPayload",
    "UpdatePlayerRequest",
    "UpdatePlayerResponse",
    "LinkPlayerUserPayload",
    "LinkPlayerUserRequest",
    "LinkPlayerUserResponse",
    "RemovePlayersPayload",
    "RemovePlayersRequest",
    "RemovePlayersResponse",
    "GetPlayerRequest",
    "GetPlayerResponse",
    "PlayerSessionInfo",
    "PlayerServerPlaytime",
    "PlayerNameHistoryEntry",
    "GetPlayerHistoryRequest",
    "GetPlayerHistoryResponse",
    "GetAllKnownPlayersRequest",
    "GetAllKnownPlayersResponse",
    "ScanAndUpdatePlayerDbRequest",
    "ScanAndUpdatePlayerDbResponse",
    "GetPlayerCustomValueRequest",
    "GetPlayerCustomValueResponse",
    "PlayerCustomValuePayload",
    "SetPlayerCustomValueRequest",
    "SetPlayerCustomValueResponse",
    "DeletePlayerCustomValueRequest",
    "DeletePlayerCustomValueResponse",
    "ModerationAction",
    "PlayerModerationEventInfo",
    "AddPlayerWarningPayload",
    "AddPlayerWarningRequest",
    "AddPlayerWarningResponse",
    "GetPlayerModerationRequest",
    "GetPlayerModerationResponse",
    "KickPlayersPayload",
    "KickPlayersRequest",
    "KickPlayersResponse",
    "MessageDisplayMode",
    "MessagePlayersPayload",
    "MessagePlayersRequest",
    "MessagePlayersResponse",
    "TransferPlayersPayload",
    "TransferPlayersRequest",
    "TransferPlayersResponse",
]
