# src/bedrock_server_manager/state/models.py
"""
Typed domain state models for ServerState, PluginState, UserState, SchedulerState, and RuntimeState.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from typing import (
    Any,
    ClassVar,
    Dict,
    List,
    Literal,
    Optional,
    Self,
    cast,
)

from pydantic import Field, JsonValue, model_validator

from ..permissions import UserRole
from .maintenance import MaintenanceGuard
from .primitives import (  # noqa: F401
    EntityStateMap,
    PersistentRecord,
    json_equal,
)


class ServerConfigState(PersistentRecord):
    server_name: str
    installed_version: str = "UNKNOWN"
    status: str = "UNKNOWN"
    autoupdate: bool = False
    autostart: bool = False
    target_version: str = "UNKNOWN"
    custom: Dict[str, JsonValue] = Field(default_factory=dict)
    last_player_activity_at: Optional[str] = None


@dataclass
class ServerState(EntityStateMap[ServerConfigState]):
    _model_type: ClassVar[type[PersistentRecord]] = ServerConfigState
    _key_field: ClassVar[str] = "server_name"
    _maintenance: Dict[str, MaintenanceGuard] = field(
        default_factory=dict, init=False, repr=False
    )

    @property
    def servers(self) -> Dict[str, ServerConfigState]:
        """Read-only snapshots; use set() and remove() to mutate live state."""
        return self._snapshots()

    @property
    def dirty_servers(self) -> set[str]:
        return self.dirty_keys

    def remove_dirty_server(self, server_name: str) -> None:
        self.remove_dirty(server_name)

    def maintenance(self, server_name: str) -> MaintenanceGuard:
        return self._maintenance.setdefault(server_name, MaintenanceGuard())


class PluginInfoState(PersistentRecord):
    plugin_name: str
    enabled: bool = False
    version: Optional[str] = None
    author: Optional[str] = None
    permissions: list[str] = Field(default_factory=list)


@dataclass
class PluginState(EntityStateMap[PluginInfoState]):
    _model_type: ClassVar[type[PersistentRecord]] = PluginInfoState
    _key_field: ClassVar[str] = "plugin_name"

    @property
    def plugins(self) -> Dict[str, PluginInfoState]:
        """Read-only snapshots; use set() and remove() to mutate live state."""
        return self._snapshots()

    @property
    def dirty_plugins(self) -> set[str]:
        return self.dirty_keys

    def remove_dirty_plugin(self, plugin_name: str) -> None:
        self.remove_dirty(plugin_name)


class UserInfoState(PersistentRecord):
    id: Optional[int] = None
    username: str
    role: UserRole = "user"
    theme: str = "default"
    is_active: bool = True
    full_name: Optional[str] = None
    email: Optional[str] = None


@dataclass
class UserState(EntityStateMap[UserInfoState]):
    _model_type: ClassVar[type[PersistentRecord]] = UserInfoState
    _key_field: ClassVar[str] = "username"

    @property
    def users(self) -> Dict[str, UserInfoState]:
        """Read-only snapshots; use set() and remove() to mutate live state."""
        return self._snapshots()

    @property
    def dirty_users(self) -> set[str]:
        return self.dirty_keys

    def remove_dirty_user(self, username: str) -> None:
        self.remove_dirty(username)


@dataclass
class SchedulerState:
    """Committed scheduler read model; all writes go through Storage transactions."""

    _records: dict[str, tuple[dict[str, Any], dict[str, Any]]] = field(
        default_factory=dict, repr=False
    )

    @property
    def count(self) -> int:
        return len(self._records)

    @property
    def records(self):
        return deepcopy(self._records)

    def replace_loaded(self, rows) -> None:
        self._records = {
            name: deepcopy((configuration, state))
            for name, configuration, state in rows
        }

    def update_loaded(self, names, rows):
        for name in names:
            self._records.pop(name, None)
        self._records.update(
            {name: deepcopy((config, state)) for name, config, state in rows}
        )


class BanItem(PersistentRecord):
    id: Optional[int] = None
    server_name: Optional[str] = None
    is_global: bool = False
    player_name: str
    xuid: str
    reason: Optional[str] = None
    banned_at: Optional[str] = None
    expires_at: Optional[str] = None
    banned_by: Optional[str] = None
    unban_schedule_id: Optional[str] = None


class RuntimePlayer(PersistentRecord):
    name: str
    xuid: str


class ServerRuntimeInfo(PersistentRecord):
    running: bool = False
    pid: Optional[int] = Field(default=None, gt=0)
    players_available: bool = True
    players_online: int = Field(default=0, ge=0)
    players: List[RuntimePlayer] = Field(default_factory=list)
    cpu_percent: float = Field(default=0.0, ge=0)
    memory_mb: float = Field(default=0.0, ge=0)
    recovered_untracked: bool = False
    process_owned: bool = False
    command_available: bool = False
    output_source: Literal["file", "pipe", "unknown"] = "unknown"
    process_observed_at: float | None = None
    generation: str | None = None
    ready: bool = False
    phase: str | None = None
    output_available: bool = False
    output_error: str | None = None
    output_queued_bytes: int = Field(default=0, ge=0)
    output_dropped_bytes: int = Field(default=0, ge=0)
    exit_code: int | None = None
    exit_reason: str | None = None
    ban_enforcement_available: bool = False
    ban_error: str | None = None

    @model_validator(mode="after")
    def coherent_runtime(self) -> Self:
        if self.players_online != len(self.players):
            raise ValueError("Player count must match the player list.")
        if not self.running and self.pid is not None:
            raise ValueError("Stopped servers cannot retain a process ID.")
        if not self.running:
            # Assignment validation would recursively call this validator.
            object.__setattr__(self, "recovered_untracked", False)
            object.__setattr__(self, "process_owned", False)
            object.__setattr__(self, "command_available", False)
            object.__setattr__(self, "output_source", "unknown")
            object.__setattr__(self, "ready", False)
            object.__setattr__(self, "output_available", False)
        return self


@dataclass
class RuntimeState:
    scheduler: dict[str, JsonValue] = field(default_factory=dict)
    _servers: Dict[str, ServerRuntimeInfo] = field(default_factory=dict)

    @property
    def servers(self) -> Dict[str, ServerRuntimeInfo]:
        return {
            name: value.model_copy(deep=True) for name, value in self._servers.items()
        }

    def get_server_runtime(self, server_name: str) -> ServerRuntimeInfo:
        if server_name not in self._servers:
            return ServerRuntimeInfo()
        return cast(ServerRuntimeInfo, self._servers[server_name].model_copy(deep=True))

    def set_server_runtime(self, server_name: str, runtime: ServerRuntimeInfo) -> None:
        self._servers[server_name] = ServerRuntimeInfo.model_validate(
            runtime
        ).model_copy(deep=True)

    def update_server_runtime(self, server_name: str, **values: object) -> None:
        """Validate and publish one complete runtime update without exposing handles."""
        data = self.get_server_runtime(server_name).model_dump()
        data.update(values)
        if values.get("running") is False:
            data.update(
                pid=None,
                players_available=True,
                players_online=0,
                players=[],
                cpu_percent=0.0,
                memory_mb=0.0,
            )
        record = ServerRuntimeInfo.model_validate(data)
        self.set_server_runtime(server_name, record)

    def remove_server_runtime(self, server_name: str) -> None:
        self._servers.pop(server_name, None)
