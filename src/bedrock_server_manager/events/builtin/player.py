"""Core player notifications do not require the plugin API facade."""

from typing import Literal, Self

from pydantic import Field, model_validator

from ..models import EventDefinition, EventModel, EventRecord
from ..publisher import EventPublisher
from ..registry import builtin_events


class PlayerPresence(EventModel):
    name: str = Field(min_length=1)
    xuid: str = Field(min_length=1)


class PlayerSnapshot(EventModel):
    server_name: str = Field(min_length=1)
    player_count: int = Field(ge=0)
    players: list[PlayerPresence]

    @model_validator(mode="after")
    def coherent_count(self) -> Self:
        if self.player_count != len(self.players):
            raise ValueError("Player count must match the player list")
        return self


class PlayerChangeResult(PlayerSnapshot):
    status: Literal["success"] = "success"
    message: str | None = None


class BeforePlayerChange(PlayerSnapshot):
    request: PlayerSnapshot


class AfterPlayerChange(BeforePlayerChange):
    result: PlayerChangeResult


for name, phase, model in (
    ("before_server_players_change", "before", BeforePlayerChange),
    ("after_server_players_change", "after", AfterPlayerChange),
):
    builtin_events.register(
        EventDefinition(name=name, phase=phase), model, allow_variants=True
    )


async def publish_player_snapshot(
    events: EventPublisher, snapshot: PlayerSnapshot
) -> EventRecord:
    """Return the receipt so callers can retry dispatch rejected before delivery."""
    data = snapshot.model_dump(mode="json")
    data["request"] = snapshot
    data["result"] = PlayerChangeResult(**snapshot.model_dump())
    return await events.emit("after_server_players_change", data)


class PlayerTransition(PlayerPresence):
    server_name: str
    generation: str
    sequence: int = Field(ge=0)
    action: Literal["connected", "disconnected"]
    reason: str


for name in ("after_server_player_connected", "after_server_player_disconnected"):
    builtin_events.register(
        EventDefinition(
            name=name,
            phase="after",
            identity_keys=("server_name", "generation", "xuid"),
        ),
        PlayerTransition,
    )


class PlayerFirstJoinPayload(EventModel):
    """Payload emitted when a player connects to a server for the very first time."""

    server_name: str = Field(min_length=1)
    player_id: int
    player_name: str = Field(min_length=1)
    xuid: str | None = None
    connected_at: str


builtin_events.register(
    EventDefinition(
        name="after_server_player_first_join",
        phase="after",
        identity_keys=("server_name", "player_id"),
    ),
    PlayerFirstJoinPayload,
)


class PlayerModerationEventPayload(EventModel):
    """Payload emitted for player moderation actions (ban, unban, kick, warn)."""

    action: Literal["ban", "unban", "kick", "warn", "dispute", "void", "restore"]
    player_name: str = Field(min_length=1)
    xuid: str | None = None
    player_id: int | None = None
    server_name: str | None = None
    is_global: bool = False
    reason: str | None = None
    expires_at: str | None = None
    actor_username: str | None = None


for name in (
    "after_player_banned",
    "after_player_unbanned",
    "after_player_kicked",
    "after_player_warned",
):
    builtin_events.register(
        EventDefinition(
            name=name,
            phase="after",
            identity_keys=("server_name", "xuid", "player_name"),
        ),
        PlayerModerationEventPayload,
    )


class PlayerModerationUpdatedPayload(EventModel):
    """Payload emitted when a moderation event status is changed (active/disputed/voided)."""

    event_id: int
    player_id: int | None = None
    player_name: str = Field(min_length=1)
    xuid: str | None = None
    action: Literal["ban", "unban", "kick", "warn", "dispute", "void", "restore"]
    status: Literal["active", "disputed", "voided"]
    resolution_note: str | None = None
    resolved_by: str | None = None


builtin_events.register(
    EventDefinition(
        name="after_player_moderation_updated",
        phase="after",
        identity_keys=("player_id", "event_id"),
    ),
    PlayerModerationUpdatedPayload,
)


class PlayerGroupChangePayload(EventModel):
    """Payload emitted when a player group is created, updated, deleted, or has members changed."""

    action: Literal["created", "updated", "deleted", "members_changed", "applied"]
    group_id: int
    group_name: str
    member_ids: list[int] = Field(default_factory=list)


builtin_events.register(
    EventDefinition(
        name="after_player_group_changed",
        phase="after",
        identity_keys=("group_id",),
    ),
    PlayerGroupChangePayload,
)


class PlayerRenamedPayload(EventModel):
    """Payload emitted when an observed gamertag rename is recorded for a known XUID."""

    xuid: str = Field(min_length=1)
    old_name: str = Field(min_length=1)
    new_name: str = Field(min_length=1)
    changed_at: str
    synced_servers: list[str] = Field(default_factory=list)


builtin_events.register(
    EventDefinition(
        name="after_player_renamed",
        phase="after",
        identity_keys=("xuid",),
    ),
    PlayerRenamedPayload,
)
