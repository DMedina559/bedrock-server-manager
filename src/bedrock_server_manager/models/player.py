"""Serializable player API and HTTP contracts."""

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, model_validator

from .ban import BanInfo
from .common import (
    APIRequest,
    APIResponse,
    BatchOperationResponse,
    BatchResultResponse,
    NonEmptyStr,
    PartialResponse,
    PermissionLevel,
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


class PlayerGroupBadge(APIResponse):
    """Compact player group badge attached to player records."""

    id: int
    name: str
    color: str | None = None
    is_public: bool = False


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
    groups: list[PlayerGroupBadge] = Field(default_factory=list)
    active_warnings: int = Field(default=0, ge=0)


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
    offset: int = Field(default=0, ge=0)
    server_name: ServerName | None = None
    since: str | None = None
    until: str | None = None


class GetPlayerHistoryResponse(SuccessResponse):
    """Response model for a player's session history, playtime totals, and past gamertags."""

    player_id: int
    total_sessions: int = Field(ge=0)
    total_playtime_seconds: int = Field(ge=0)
    filtered_total: int = Field(default=0, ge=0)
    per_server: list[PlayerServerPlaytime] = Field(default_factory=list)
    sessions: list[PlayerSessionInfo] = Field(default_factory=list)
    name_history: list[PlayerNameHistoryEntry] = Field(default_factory=list)


LeaderboardMetric = Literal["playtime", "sessions"]


class PlayerLeaderboardEntry(APIResponse):
    """Ranked player entry for playtime or session count leaderboards."""

    rank: int = Field(ge=1)
    player_id: int
    name: str
    xuid: str | None = None
    alias: str | None = None
    total_playtime_seconds: int = Field(ge=0)
    total_sessions: int = Field(ge=0)
    last_seen_at: str | None = None


class GetPlayerLeaderboardRequest(APIRequest):
    """Request model for player playtime/sessions leaderboard."""

    metric: LeaderboardMetric = "playtime"
    server_name: ServerName | None = None
    window_days: int | None = Field(default=None, ge=1, le=3650)
    limit: int = Field(default=25, ge=1, le=100)


class GetPlayerLeaderboardResponse(SuccessResponse):
    """Response model for player playtime/sessions leaderboard."""

    metric: LeaderboardMetric
    server_name: str | None = None
    window_days: int | None = None
    entries: list[PlayerLeaderboardEntry] = Field(default_factory=list)


class InactivePlayerInfo(APIResponse):
    """Summary of an inactive player candidate."""

    player_id: int
    name: str
    xuid: str | None = None
    alias: str | None = None
    last_server: str | None = None
    last_seen_at: str | None = None
    days_inactive: int = Field(ge=0)


class GetPlayerActivityRequest(APIRequest):
    """Request model for fleet-wide or per-server player activity analytics."""

    server_name: ServerName | None = None
    inactive_days: int = Field(default=30, ge=1, le=3650)
    inactive_limit: int = Field(default=50, ge=1, le=200)


class GetPlayerActivityResponse(SuccessResponse):
    """Response model for player activity analytics, peak concurrency, and inactive players."""

    server_name: str | None = None
    total_known_players: int = Field(ge=0)
    active_7d: int = Field(ge=0)
    active_30d: int = Field(ge=0)
    total_playtime_seconds: int = Field(ge=0)
    total_sessions: int = Field(ge=0)
    peak_concurrent_30d: int = Field(ge=0)
    peak_concurrent_at: str | None = None
    inactive_days: int = Field(ge=1)
    inactive_players: list[InactivePlayerInfo] = Field(default_factory=list)


PlayerStatusFilter = Literal["online", "offline", "pending"]
PlayerSortField = Literal["name", "last_seen", "first_seen", "warnings"]


class GetAllKnownPlayersRequest(APIRequest):
    """Request model for listing/searching/paginating known players."""

    q: str | None = None
    status: PlayerStatusFilter | None = None
    group_id: int | None = Field(default=None, ge=1)
    server_name: ServerName | None = None
    linked_only: bool = False
    sort: PlayerSortField | None = None
    limit: int | None = Field(default=None, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


class GetAllKnownPlayersResponse(SuccessResponse):
    players: list[KnownPlayerInfo]
    total: int = Field(default=0, ge=0)


class MergePlayerPayload(APIRequest):
    """Request payload for merging a source player record into a target player record."""

    target_player_id: PlayerId


class MergePlayerRequest(MergePlayerPayload):
    source_player_id: PlayerId


class MergePlayerResponse(SuccessResponse):
    """Response model for merging two duplicate player records."""

    merged_from_id: int
    player: KnownPlayerInfo


class ScanAndUpdatePlayerDbRequest(APIRequest):
    include_allowlist: bool = True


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


ModerationAction = Literal["ban", "unban", "kick", "warn", "dispute", "void", "restore"]
ModerationStatus = Literal["active", "disputed", "voided"]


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
    status: ModerationStatus = "active"
    resolution_note: str | None = None
    resolved_by: str | None = None
    resolved_at: str | None = None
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


class UpdatePlayerModerationPayload(APIRequest):
    """Request payload for updating a moderation event's resolution status."""

    status: ModerationStatus
    resolution_note: Annotated[str, Field(strict=True, max_length=500)] | None = None


class UpdatePlayerModerationRequest(UpdatePlayerModerationPayload):
    player_id: PlayerId
    event_id: Annotated[int, Field(strict=True, ge=1)]
    actor_user_id: int | None = None
    actor_username: str | None = None


class UpdatePlayerModerationResponse(SuccessResponse):
    """Response model for updating a moderation event's resolution status."""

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


PlayerGroupId = Annotated[int, Field(strict=True, ge=1)]
PlayerGroupName = Annotated[str, Field(strict=True, min_length=1, max_length=80)]
PlayerGroupColor = Annotated[str, Field(strict=True, pattern=r"^#[0-9a-fA-F]{6}$")]
PlayerGroupDescription = Annotated[str, Field(strict=True, max_length=500)]
PlayerGroupApplyAction = Literal[
    "allowlist_add",
    "allowlist_remove",
    "permissions_set",
    "permissions_remove",
    "ban_add",
    "ban_remove",
]


class PlayerGroupInfo(APIResponse):
    """Managed player group record with member IDs."""

    id: int
    name: str
    color: str | None = None
    description: str | None = None
    is_public: bool = False
    created_at: str
    member_count: int = Field(ge=0)
    member_ids: list[int] = Field(default_factory=list)


class ListPlayerGroupsRequest(APIRequest):
    pass


class ListPlayerGroupsResponse(SuccessResponse):
    groups: list[PlayerGroupInfo] = Field(default_factory=list)


class CreatePlayerGroupPayload(APIRequest):
    """Request payload for creating a managed player group."""

    name: PlayerGroupName
    color: PlayerGroupColor | None = None
    description: PlayerGroupDescription | None = None
    is_public: bool = False
    player_ids: list[PlayerId] = Field(default_factory=list)


class CreatePlayerGroupRequest(CreatePlayerGroupPayload):
    pass


class CreatePlayerGroupResponse(SuccessResponse):
    group: PlayerGroupInfo


class UpdatePlayerGroupPayload(APIRequest):
    """Request payload for updating a managed player group."""

    name: PlayerGroupName | None = None
    color: PlayerGroupColor | None = None
    description: PlayerGroupDescription | None = None
    is_public: bool | None = None


class UpdatePlayerGroupRequest(UpdatePlayerGroupPayload):
    group_id: PlayerGroupId


class UpdatePlayerGroupResponse(SuccessResponse):
    group: PlayerGroupInfo


class DeletePlayerGroupRequest(APIRequest):
    group_id: PlayerGroupId


class DeletePlayerGroupResponse(SuccessResponse):
    group_id: int


class SetPlayerGroupMembersPayload(APIRequest):
    """Request payload for replacing, adding, or removing members on a player group."""

    player_ids: list[PlayerId] | None = None
    add_player_ids: list[PlayerId] | None = None
    remove_player_ids: list[PlayerId] | None = None

    @model_validator(mode="after")
    def validate_mode(self) -> Self:
        has_replace = self.player_ids is not None
        has_delta = (
            self.add_player_ids is not None or self.remove_player_ids is not None
        )
        if has_replace and has_delta:
            raise ValueError(
                "Provide either 'player_ids' or 'add_player_ids'/'remove_player_ids', not both."
            )
        if not has_replace and not has_delta:
            raise ValueError(
                "Provide 'player_ids' or at least one of 'add_player_ids' / 'remove_player_ids'."
            )
        return self


class SetPlayerGroupMembersRequest(SetPlayerGroupMembersPayload):
    group_id: PlayerGroupId


class SetPlayerGroupMembersResponse(SuccessResponse):
    group: PlayerGroupInfo


class ApplyPlayerGroupPayload(APIRequest):
    """Request payload for bulk-applying a player group to one or more servers."""

    servers: list[ServerName] = Field(..., min_length=1)
    action: PlayerGroupApplyAction
    ignores_player_limit: bool = False
    permission: PermissionLevel | None = None
    reason: Annotated[str, Field(strict=True, max_length=255)] | None = None
    duration_seconds: int | None = Field(default=None, ge=60, le=315360000)
    expires_at: str | None = None

    @model_validator(mode="after")
    def validate_action_fields(self) -> Self:
        if self.action == "permissions_set" and self.permission is None:
            raise ValueError(
                "'permission' is required when action is 'permissions_set'."
            )
        if self.expires_at is not None and self.duration_seconds is not None:
            raise ValueError(
                "Provide either 'expires_at' or 'duration_seconds', not both."
            )
        return self


class ApplyPlayerGroupRequest(ApplyPlayerGroupPayload):
    group_id: PlayerGroupId
    actor_user_id: int | None = None
    actor_username: str | None = None


class PlayerGroupApplyServerResult(APIResponse):
    """Per-server outcome of applying a player group."""

    server_name: str
    status: Literal["success", "partial", "skipped", "error"]
    applied: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    error: str | None = None


class ApplyPlayerGroupResponse(SuccessResponse):
    """Aggregate response for bulk-applying a player group across servers."""

    group_id: int
    action: PlayerGroupApplyAction
    results: list[PlayerGroupApplyServerResult] = Field(default_factory=list)


class PlayerServerAccessInfo(APIResponse):
    """Allowlist, permission, and ban summary for one player on one server."""

    server_name: str
    allowlisted: bool = False
    ignores_player_limit: bool = False
    permission_level: str | None = None
    banned: bool = False
    ban_reason: str | None = None
    ban_expires_at: str | None = None
    ban_unban_schedule_id: str | None = None


class GetPlayerAccessRequest(APIRequest):
    player_id: PlayerId


class GetPlayerAccessResponse(SuccessResponse):
    """Cross-server access matrix for a single player."""

    player_id: int
    name: str
    xuid: str | None = None
    global_ban: BanInfo | None = None
    servers: list[PlayerServerAccessInfo] = Field(default_factory=list)


class PlayerServerAccessUpdate(APIRequest):
    """Per-server access mutation for a single player."""

    server_name: ServerName
    allowlisted: bool | None = None
    ignores_player_limit: bool | None = None
    permission_level: PermissionLevel | Literal["none"] | None = None
    banned: bool | None = None
    ban_reason: Annotated[str, Field(strict=True, max_length=255)] | None = None
    ban_duration_seconds: int | None = Field(default=None, ge=60, le=315360000)
    ban_expires_at: str | None = None


class UpdatePlayerAccessPayload(APIRequest):
    """Request payload for updating one player's access across multiple servers."""

    servers: list[PlayerServerAccessUpdate] = Field(..., min_length=1)


class UpdatePlayerAccessRequest(UpdatePlayerAccessPayload):
    player_id: PlayerId
    actor_user_id: int | None = None
    actor_username: str | None = None


class UpdatePlayerAccessResponse(SuccessResponse):
    """Response model for updating one player's cross-server access matrix."""

    player_id: int
    updated_servers: list[str] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)
    servers: list[PlayerServerAccessInfo] = Field(default_factory=list)


class MyPlayerInfo(APIResponse):
    """Player-facing profile summary excluding administrative alias, notes, and plugin custom metadata."""

    id: int
    name: str
    xuid: str | None = None
    user_id: int | None = None
    linked_username: str | None = None
    is_online: bool = False
    online_servers: list[str] = Field(default_factory=list)
    last_server: str | None = None
    last_seen_at: str | None = None
    first_seen_at: str | None = None
    groups: list[PlayerGroupBadge] = Field(default_factory=list)
    active_warnings: int = Field(default=0, ge=0)


class PlayerProfilePluginSection(APIResponse):
    """Player-facing profile section contributed by an enabled plugin via ``@player_profile_provider``."""

    plugin_name: str
    provider_name: str
    title: str
    description: str | None = None
    data: dict[str, JsonValue] = Field(default_factory=dict)


class MyPlayerBanInfo(APIResponse):
    """Player-facing ban summary excluding staff identifiers and internal schedule IDs."""

    is_global: bool = False
    server_name: str | None = None
    reason: str | None = None
    banned_at: str | None = None
    expires_at: str | None = None


class MyPlayerServerAccessInfo(APIResponse):
    """Player-facing per-server access summary excluding internal schedule IDs."""

    server_name: str
    allowlisted: bool = False
    ignores_player_limit: bool = False
    permission_level: str | None = None
    banned: bool = False
    ban_reason: str | None = None
    ban_expires_at: str | None = None


class MyPlayerModerationEventInfo(APIResponse):
    """Player-facing moderation event excluding staff usernames and internal resolution notes."""

    id: int
    server_name: str | None = None
    action: ModerationAction
    reason: str | None = None
    expires_at: str | None = None
    status: ModerationStatus = "active"
    resolved_at: str | None = None
    created_at: str


class MyPlayerProfile(APIResponse):
    """Self-service player profile view for an authenticated user's linked player."""

    player: MyPlayerInfo
    total_sessions: int = Field(default=0, ge=0)
    total_playtime_seconds: int = Field(default=0, ge=0)
    per_server: list[PlayerServerPlaytime] = Field(default_factory=list)
    recent_sessions: list[PlayerSessionInfo] = Field(default_factory=list)
    name_history: list[PlayerNameHistoryEntry] = Field(default_factory=list)
    global_ban: MyPlayerBanInfo | None = None
    server_access: list[MyPlayerServerAccessInfo] = Field(default_factory=list)
    moderation_events: list[MyPlayerModerationEventInfo] = Field(default_factory=list)
    plugin_sections: list[PlayerProfilePluginSection] = Field(default_factory=list)


class GetMyPlayerProfileRequest(APIRequest):
    """Request model for reading the current user's linked player profile(s)."""

    user_id: int = Field(..., ge=1)


class GetMyPlayerProfileResponse(SuccessResponse):
    """Response model for the authenticated user's linked player profile(s)."""

    players: list[MyPlayerProfile] = Field(default_factory=list)


class PrunePlayerModerationPayload(APIRequest):
    """Request payload for pruning old or voided player moderation events."""

    older_than_days: int = Field(default=0, ge=0, le=3650)
    voided_only: bool = False
    dry_run: bool = False


class PrunePlayerModerationRequest(PrunePlayerModerationPayload):
    pass


class PrunePlayerModerationResponse(SuccessResponse):
    """Response model for pruning player moderation events."""

    pruned_count: int = Field(default=0, ge=0)
    dry_run: bool = False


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
    "LeaderboardMetric",
    "PlayerLeaderboardEntry",
    "GetPlayerLeaderboardRequest",
    "GetPlayerLeaderboardResponse",
    "InactivePlayerInfo",
    "GetPlayerActivityRequest",
    "GetPlayerActivityResponse",
    "GetAllKnownPlayersRequest",
    "GetAllKnownPlayersResponse",
    "PlayerStatusFilter",
    "PlayerSortField",
    "MergePlayerPayload",
    "MergePlayerRequest",
    "MergePlayerResponse",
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
    "PlayerGroupBadge",
    "PlayerGroupId",
    "PlayerGroupName",
    "PlayerGroupColor",
    "PlayerGroupDescription",
    "PlayerGroupApplyAction",
    "PlayerGroupInfo",
    "ListPlayerGroupsRequest",
    "ListPlayerGroupsResponse",
    "CreatePlayerGroupPayload",
    "CreatePlayerGroupRequest",
    "CreatePlayerGroupResponse",
    "UpdatePlayerGroupPayload",
    "UpdatePlayerGroupRequest",
    "UpdatePlayerGroupResponse",
    "DeletePlayerGroupRequest",
    "DeletePlayerGroupResponse",
    "SetPlayerGroupMembersPayload",
    "SetPlayerGroupMembersRequest",
    "SetPlayerGroupMembersResponse",
    "ApplyPlayerGroupPayload",
    "ApplyPlayerGroupRequest",
    "PlayerGroupApplyServerResult",
    "ApplyPlayerGroupResponse",
    "PlayerServerAccessInfo",
    "GetPlayerAccessRequest",
    "GetPlayerAccessResponse",
    "PlayerServerAccessUpdate",
    "UpdatePlayerAccessPayload",
    "UpdatePlayerAccessRequest",
    "UpdatePlayerAccessResponse",
    "MyPlayerInfo",
    "PlayerProfilePluginSection",
    "MyPlayerBanInfo",
    "MyPlayerServerAccessInfo",
    "MyPlayerModerationEventInfo",
    "MyPlayerProfile",
    "GetMyPlayerProfileRequest",
    "GetMyPlayerProfileResponse",
    "PrunePlayerModerationPayload",
    "PrunePlayerModerationRequest",
    "PrunePlayerModerationResponse",
]
