# bedrock_server_manager/plugins/default/world_operation_notifications.py
"""
Plugin to send in-game notifications before world operations like export, import, or reset.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from bedrock_server_manager import PluginBase, PluginScope, app_event
from bedrock_server_manager.logging import log_operation_error
from bedrock_server_manager.models import (
    GetServerSummaryRequest,
    SendCommandRequest,
)


class PluginSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    notify_export: bool = Field(
        default=True, description="Warn players before exporting a world."
    )
    notify_import: bool = Field(
        default=True, description="Warn players before importing a world."
    )
    notify_reset: bool = Field(
        default=True, description="Warn players before resetting a world."
    )


class WorldOperationNotificationsPlugin(PluginBase):
    """
    Notifies in-game players before significant world operations (export, import, reset)
    are performed on a running server, providing a heads-up for potential disruptions.
    """

    settings_model = PluginSettings

    name = "World Operation Notifications"
    version = "1.4.0"
    plugin_api_version = ">=1.0,<2.0"
    permissions = [PluginScope.SERVERS_COMMAND, PluginScope.SERVERS_READ]
    description = "Notifies in-game players before significant world operations (export, import, reset) are performed on a running server."
    author = "dmedina559"

    @app_event("on_load")
    async def plugin_loaded(self):
        """Logs a message when the plugin is loaded."""
        self.logger.debug(
            "Plugin loaded. Will send notifications for world operations."
        )

    async def _send_ingame_warning(self, server_name: str, message: str, context: str):
        """Helper to send an in-game "say" command if the server is running."""
        if await self._is_server_running(server_name):
            try:
                # Ensure the message is formatted as a "say" command.
                if not message.lower().startswith("say "):
                    command = f"say {message}"
                else:
                    command = message

                await self.api.server.send_command(
                    request=SendCommandRequest(server_name=server_name, command=command)
                )
                self.logger.debug(
                    "Sent %s warning to '%s': %s", context, server_name, message
                )
            except Exception as e:
                log_operation_error(
                    self.logger,
                    "Failed to send %s warning to '%s': %s",
                    context,
                    server_name,
                    e,
                    error=e,
                )
        else:
            self.logger.debug(
                "Server '%s' not running, skipping %s warning.", server_name, context
            )

    async def _safe_player_count(self, server_name: str) -> int:
        try:
            summary = await self.api.server.get_summary(
                request=GetServerSummaryRequest(server_name=server_name)
            )
            return summary.summary.player_count if summary.status == "success" else 0
        except Exception as exc:
            self.logger.debug(
                "Could not fetch player summary for '%s': %s", server_name, exc
            )
            return 0

    @app_event("before_world_export")
    async def send_export_warning(self, **kwargs: Any):
        """Notifies players before a world export begins."""

        if not await self.get_plugin_setting("notify_export", default=True):
            return

        server_name = kwargs.get("server_name")
        if not server_name:
            return
        server_name = str(server_name)
        export_dir = kwargs.get("export_dir")
        self.logger.debug(
            "Handling before_world_export for '%s' to '%s'.", server_name, export_dir
        )
        player_count = await self._safe_player_count(server_name)
        if player_count > 0:
            await self._send_ingame_warning(
                server_name,
                "World export starting...",
                "world export",
            )

    @app_event("before_world_import")
    async def send_import_warning(self, **kwargs: Any):
        """Notifies players before a world import begins."""

        if not await self.get_plugin_setting("notify_import", default=True):
            return

        server_name = kwargs.get("server_name")
        if not server_name:
            return
        server_name = str(server_name)
        file_path = kwargs.get("file_path")
        self.logger.debug(
            "Handling before_world_import for '%s' from '%s'.", server_name, file_path
        )
        player_count = await self._safe_player_count(server_name)
        if player_count > 0:
            await self._send_ingame_warning(
                server_name,
                "World import starting... Current world will be replaced.",
                "world import",
            )

    @app_event("before_world_reset")
    async def send_reset_warning(self, **kwargs: Any):
        """Sends a critical warning before a world reset operation."""

        if not await self.get_plugin_setting("notify_reset", default=True):
            return

        server_name = kwargs.get("server_name")
        if not server_name:
            return
        server_name = str(server_name)
        self.logger.debug("Handling before_world_reset for '%s'.", server_name)
        self.logger.debug(
            "Critical operation: World reset initiated for server '%s'.", server_name
        )
        player_count = await self._safe_player_count(server_name)
        if player_count > 0:
            await self._send_ingame_warning(
                server_name,
                "CRITICAL WARNING: Server world is being reset NOW!",
                "world reset",
            )
