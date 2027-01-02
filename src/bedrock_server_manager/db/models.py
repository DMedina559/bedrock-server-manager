"""
Database models for Bedrock Server Manager.

This module defines the SQLAlchemy ORM models representing the application's
database schema. It includes models for users, settings, servers, plugins,
registration tokens, players, and audit logs.
"""

from datetime import datetime, timezone
from uuid import uuid4

from pydantic import JsonValue
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class User(Base):
    """Represent a user in the system."""

    __tablename__ = "users"

    auth_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    access_id: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, default=lambda: uuid4().hex
    )

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    username: Mapped[str | None] = mapped_column(
        String(80), nullable=True, unique=True, index=True
    )
    hashed_password: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str | None] = mapped_column(String(50), nullable=True, default="user")
    theme: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default="default"
    )
    is_active: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=True)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)


class Setting(Base):
    """Represent a configuration setting.

    Settings are global configurations for the application.

    :ivar id: The primary key.

    :ivar key: The configuration key (dot-notation).

    :ivar value: The configuration value, stored as JSON.
    """

    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    value: Mapped[JsonValue] = mapped_column(JSON, nullable=True)


class PluginSetting(Base):
    """Plugin-owned configuration, retained independently of plugin registration."""

    __tablename__ = "plugin_settings"

    plugin_name: Mapped[str] = mapped_column(String(255), primary_key=True)
    settings: Mapped[dict[str, JsonValue]] = mapped_column(JSON, nullable=False)


class Server(Base):
    """Represent a registered Bedrock server."""

    __tablename__ = "servers"

    access_id: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, default=lambda: uuid4().hex
    )

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    server_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True, index=True
    )
    installed_version: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default="UNKNOWN"
    )
    status: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default="UNKNOWN"
    )
    autoupdate: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True, default=False
    )
    autostart: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True, default=False
    )
    target_version: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default="UNKNOWN"
    )
    custom: Mapped[JsonValue] = mapped_column(JSON, nullable=True, default=dict)
    last_player_activity_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    bans: Mapped[list["ServerBan"]] = relationship(
        "ServerBan",
        back_populates="server",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )


class ServerBan(Base):
    """Represent a player banned from a specific Bedrock server."""

    __tablename__ = "server_bans"
    __table_args__ = (
        UniqueConstraint("server_id", "xuid", name="uq_server_bans_server_xuid"),
    )

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    server_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("servers.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    player_name: Mapped[str | None] = mapped_column(
        String(80), nullable=True, index=True
    )
    xuid: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    banned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=lambda: datetime.now(timezone.utc),
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    banned_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    unban_schedule_id: Mapped[str | None] = mapped_column(
        String(100), nullable=True, index=True
    )

    server: Mapped["Server | None"] = relationship(
        "Server", back_populates="bans", lazy="raise"
    )
    banned_by: Mapped["User | None"] = relationship("User", lazy="raise")


class Plugin(Base):
    """Represent a registered plugin."""

    __tablename__ = "plugins"

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    plugin_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True, index=True
    )
    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False)
    version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    author: Mapped[str | None] = mapped_column(String(255), nullable=True)


class RegistrationToken(Base):
    """Represent a token used for user registration.

    :ivar id: The primary key.
    :ivar token_digest: SHA-256 hex digest of the unique registration token.
    :ivar role: The role that will be assigned to the user who registers with this token.
    :ivar expires: Timestamp (unix epoch) indicating when the token expires.
    """

    __tablename__ = "registration_tokens"

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    token_digest: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    role: Mapped[str | None] = mapped_column(String(50), nullable=True)
    permission_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    permissions: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    expires: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class Player(Base):
    """Represent a known or pending player.

    :ivar id: The primary key.
    :ivar player_name: The player's gamertag/name.
    :ivar xuid: The player's unique Xbox User ID (``None`` until verified).
    :ivar alias: Optional administrative nickname or preferred name.
    :ivar notes: Optional plain-text administrative notes.
    :ivar user_id: Optional linked BSM user account ID.
    :ivar first_seen_at: UTC timestamp when the player was first observed online.
    :ivar last_seen_at: UTC timestamp of the player's most recent observed activity.
    :ivar last_server: Most recent server name the player was observed on.
    :ivar custom: Plugin-extensible per-player JSON metadata.
    """

    __tablename__ = "players"

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    player_name: Mapped[str | None] = mapped_column(
        String(80), nullable=True, unique=True, index=True
    )
    xuid: Mapped[str | None] = mapped_column(
        String(20), nullable=True, unique=True, index=True
    )
    alias: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    first_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_server: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    custom: Mapped[dict[str, JsonValue] | None] = mapped_column(
        JSON, nullable=True, default=dict
    )

    user: Mapped["User | None"] = relationship("User", lazy="raise")
    sessions: Mapped[list["PlayerSession"]] = relationship(
        "PlayerSession",
        back_populates="player",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )


class PlayerSession(Base):
    """Track individual player connection sessions on Bedrock servers.

    :ivar id: The primary key.
    :ivar player_id: Foreign key referencing ``players.id``.
    :ivar server_name: Name of the server the player connected to.
    :ivar connected_at: UTC timestamp when the session began.
    :ivar disconnected_at: UTC timestamp when the session ended (``None`` if active).
    :ivar duration_seconds: Completed session duration in seconds.
    :ivar disconnect_reason: How the session ended (e.g. ``observed``, ``server_exit``).
    """

    __tablename__ = "player_sessions"
    __table_args__ = (
        Index(
            "ix_player_sessions_player_connected",
            "player_id",
            "connected_at",
        ),
        Index(
            "ix_player_sessions_server_open",
            "server_name",
            "disconnected_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    player_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("players.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    server_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    connected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    disconnected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    disconnect_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

    player: Mapped["Player"] = relationship(
        "Player", back_populates="sessions", lazy="raise"
    )


class PlayerServerStats(Base):
    """Materialized lifetime per-server playtime and session rollups per player.

    :ivar id: The primary key.
    :ivar player_id: Foreign key referencing ``players.id``.
    :ivar server_name: Name of the server.
    :ivar total_sessions: Cumulative completed sessions on this server.
    :ivar total_playtime_seconds: Cumulative completed playtime in seconds.
    :ivar first_seen_at: Earliest recorded session start on this server.
    :ivar last_seen_at: Latest recorded session end on this server.
    """

    __tablename__ = "player_server_stats"
    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "server_name",
            name="uq_player_server_stats_player_server",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    player_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("players.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    server_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    total_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_playtime_seconds: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0
    )
    first_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    player: Mapped["Player"] = relationship("Player", lazy="raise")


class PlayerNameHistory(Base):
    """DB-backed history of gamertag changes for known players.

    :ivar id: The primary key.
    :ivar player_id: Foreign key referencing ``players.id``.
    :ivar xuid: Player XUID at the time of rename, when known.
    :ivar old_name: Previous gamertag.
    :ivar new_name: New gamertag that replaced ``old_name``.
    :ivar changed_at: UTC timestamp when the rename was recorded.
    :ivar source: Origin of the rename (``observed`` or ``manual``).
    """

    __tablename__ = "player_name_history"
    __table_args__ = (
        Index(
            "ix_player_name_history_player_changed",
            "player_id",
            "changed_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    player_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("players.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    xuid: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    old_name: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    new_name: Mapped[str] = mapped_column(String(80), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        default=lambda: datetime.now(timezone.utc),
    )
    source: Mapped[str] = mapped_column(
        String(20), nullable=False, default="observed", server_default="observed"
    )

    player: Mapped["Player"] = relationship("Player", lazy="raise")


class PlayerModerationEvent(Base):
    """Record moderation actions taken against a player (ban, unban, kick, warn).

    :ivar id: The primary key.
    :ivar player_id: Optional foreign key referencing ``players.id``.
    :ivar xuid: Player XUID when known.
    :ivar player_name: Gamertag snapshot at the time of the moderation event.
    :ivar server_name: Target server name, or ``None`` for global moderation actions.
    :ivar action: Moderation action type (``ban``, ``unban``, ``kick``, ``warn``).
    :ivar reason: Optional administrative reason for the action.
    :ivar expires_at: Optional UTC expiration timestamp for temporary bans.
    :ivar actor_user_id: Optional BSM user ID who issued the action.
    :ivar actor_username: Denormalized username or system label of the actor.
    :ivar created_at: UTC timestamp when the event was recorded.
    """

    __tablename__ = "player_moderation_events"
    __table_args__ = (
        Index(
            "ix_player_moderation_events_player_created",
            "player_id",
            "created_at",
        ),
        Index(
            "ix_player_moderation_events_xuid_created",
            "xuid",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    player_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("players.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    xuid: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    player_name: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    server_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    actor_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_username: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="active",
        server_default="active",
        index=True,
    )
    resolution_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        default=lambda: datetime.now(timezone.utc),
    )

    player: Mapped["Player | None"] = relationship("Player", lazy="raise")
    actor: Mapped["User | None"] = relationship("User", lazy="raise")


class PlayerGroup(Base):
    """Managed player group for organizing players and bulk access operations.

    :ivar id: The primary key.
    :ivar name: Unique group name (e.g. ``Staff``, ``VIP``, ``Builders``).
    :ivar color: Optional hex color string (e.g. ``#3b82f6``).
    :ivar description: Optional plain-text description of the group.
    :ivar is_public: Whether the group badge is visible on player self-service profiles.
    :ivar created_at: UTC timestamp when the group was created.
    """

    __tablename__ = "player_groups"

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    name: Mapped[str] = mapped_column(
        String(80), nullable=False, unique=True, index=True
    )
    color: Mapped[str | None] = mapped_column(String(16), nullable=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    members: Mapped[list["PlayerGroupMember"]] = relationship(
        "PlayerGroupMember",
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )


class PlayerGroupMember(Base):
    """Association row linking a :class:`Player` to a :class:`PlayerGroup`."""

    __tablename__ = "player_group_members"

    group_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("player_groups.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    player_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("players.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    group: Mapped["PlayerGroup"] = relationship(
        "PlayerGroup", back_populates="members", lazy="raise"
    )
    player: Mapped["Player"] = relationship("Player", lazy="raise")


class DiagnosticHistoryRow(Base):
    """Bounded sanitized diagnostic history, separate from domain and audit records."""

    __tablename__ = "diagnostic_history"
    __table_args__ = (
        Index("ix_diagnostic_history_instance_time", "instance_id", "timestamp", "id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    timestamp: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    subsystem: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    correlation_id: Mapped[str | None] = mapped_column(
        String(160), nullable=True, index=True
    )
    owner: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    code: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    operation_id: Mapped[str | None] = mapped_column(
        String(160), nullable=True, index=True
    )
    record: Mapped[dict[str, JsonValue]] = mapped_column(JSON, nullable=False)


class AuditLog(Base):
    """Represent an entry in the audit log."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(
        Integer, nullable=False, primary_key=True, index=True
    )
    timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
        default=lambda: datetime.now(timezone.utc),
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    action: Mapped[str | None] = mapped_column(String(255), nullable=True)
    details: Mapped[JsonValue] = mapped_column(JSON, nullable=True)

    user: Mapped["User"] = relationship("User", lazy="raise")


class Schedule(Base):
    """Task definitions and durable coalescing/retry cursor."""

    __tablename__ = "schedules"
    schedule_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    configuration: Mapped[dict] = mapped_column(JSON, nullable=False)
    state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class ExecutionGroup(Base):
    """Parent occurrence tracking a single scheduled or manual fan-out run."""

    __tablename__ = "execution_groups"
    __table_args__ = (
        Index(
            "ix_execution_groups_schedule_created_group",
            "schedule_id",
            "created_at",
            "group_id",
        ),
    )

    group_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    schedule_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    slot: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    trigger_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="scheduled"
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    task_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    options_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    config_revision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    execution_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="parallel"
    )
    delay_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_concurrency: Mapped[int | None] = mapped_column(Integer, nullable=True)
    continue_on_failure: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    total_targets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_targets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_targets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_targets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)


class TargetExecution(Base):
    """Child per-target execution state, lease, backoff, and idempotency record."""

    __tablename__ = "target_executions"
    __table_args__ = (
        Index(
            "ix_target_executions_group_seq",
            "group_id",
            "sequence_index",
        ),
        Index(
            "ix_target_executions_status_not_before",
            "status",
            "not_before",
        ),
    )

    execution_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    group_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("execution_groups.group_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    schedule_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    target_key: Mapped[str] = mapped_column(String(200), nullable=False)
    target_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sequence_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    not_before: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True
    )
    next_retry_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(255), nullable=False, index=True
    )
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)


class AccessRevision(Base):
    """Monotonic revision for committed authorization mutations."""

    __tablename__ = "access_revision"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AccountServerAccess(Base):
    """Absent accounts keep existing unrestricted role access."""

    __tablename__ = "account_server_access"
    owner_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    assigned_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class AccountPermissions(Base):
    """Optional explicit permission policy per account; absent row inherits role."""

    __tablename__ = "account_permissions"
    owner_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="role")
    permissions: Mapped[list[str]] = mapped_column(JSON, nullable=False)


class ServerAccessGrant(Base):
    """Grants refer to immutable identities, never reusable names or row IDs."""

    __tablename__ = "server_access_grants"
    owner_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    server_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    permissions: Mapped[list[str]] = mapped_column(JSON, nullable=False)


class IntegrationToken(Base):
    """Only a digest is stored. Opaque credentials are shown once on creation."""

    __tablename__ = "integration_tokens"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    permissions: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    server_ids: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_used_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class LoginSession(Base):
    """Revocable login family; JWT renewal never extends its absolute expiry."""

    __tablename__ = "login_sessions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    user_agent: Mapped[str] = mapped_column(String(512), nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_seen_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    verified_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    verified_device_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    authentication_method: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unknown"
    )
    factor_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    revoked_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AccountSecurity(Base):
    """Encrypted TOTP material and one-use recovery digests, never raw codes."""

    __tablename__ = "account_security"
    owner_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    totp_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_until: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_counter: Mapped[int] = mapped_column(Integer, nullable=False, default=-1)
    recovery_hashes: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AuthThrottle(Base):
    """Persistent fixed-window budgets shared across workers and restarts."""

    __tablename__ = "auth_throttle"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window: Mapped[int] = mapped_column(BigInteger, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)


class AuthSecurityEvent(Base):
    __tablename__ = "auth_security_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    timestamp: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    details: Mapped[dict] = mapped_column(JSON, nullable=False)


class TrustedDevice(Base):
    """Revocable remembered second factor; never a substitute for a password."""

    __tablename__ = "trusted_devices"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    auth_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    user_agent: Mapped[str] = mapped_column(String(512), nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_used_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class PasskeyCredential(Base):
    """WebAuthn public-key credential bound to an account's immutable owner_id."""

    __tablename__ = "passkey_credentials"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    credential_id: Mapped[str] = mapped_column(
        String(768), nullable=False, unique=True, index=True
    )
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    sign_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    transports: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    aaguid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    backup_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    backup_state: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_used_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class PasskeyChallenge(Base):
    """Single-use, short-lived WebAuthn ceremony challenge shared across workers."""

    __tablename__ = "passkey_challenges"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    challenge: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    rp_id: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)


class MarketplaceSource(Base):
    """Represent a configured BSM Marketplace or repository source."""

    __tablename__ = "marketplace_sources"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: uuid4().hex
    )
    name: Mapped[str] = mapped_column(
        String(120), nullable=False, unique=True, index=True
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="catalog")
    location: Mapped[str] = mapped_column(String(1024), nullable=False)
    ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allow_insecure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    has_credentials: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    credential_revision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    etag: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cached_catalog: Mapped[list[dict[str, JsonValue]] | None] = mapped_column(
        JSON, nullable=True
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


class MarketplaceInstallation(Base):
    """Track source provenance and installed artifact metadata for a marketplace item."""

    __tablename__ = "marketplace_installations"

    plugin_name: Mapped[str] = mapped_column(String(255), primary_key=True)
    source_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("marketplace_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_plugin_id: Mapped[str] = mapped_column(String(255), nullable=False)
    installed_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    installed_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    installed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
