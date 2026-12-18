# src/bedrock_server_manager/state/app_state.py
"""
Central AppState class holding in-memory domain states.
"""

from dataclasses import dataclass, field

from .models import PluginState, RuntimeState, SchedulerState, ServerState, UserState
from .settings import SettingsState


@dataclass
class AppState:
    settings: SettingsState = field(default_factory=SettingsState)
    servers: ServerState = field(default_factory=ServerState)
    plugins: PluginState = field(default_factory=PluginState)
    users: UserState = field(default_factory=UserState)
    runtime: RuntimeState = field(default_factory=RuntimeState)
    scheduler: SchedulerState = field(default_factory=SchedulerState)

    def is_dirty(self) -> bool:
        """Return True if any persistent sub-state has pending modifications."""
        return (
            self.settings.is_dirty
            or self.servers.is_dirty
            or self.plugins.is_dirty
            or self.users.is_dirty
        )

    def clear_dirty(self) -> None:
        """Clears dirty tracking flags across all persistent sub-states."""
        self.settings.clear_dirty()
        self.servers.clear_dirty()
        self.plugins.clear_dirty()
        self.users.clear_dirty()
