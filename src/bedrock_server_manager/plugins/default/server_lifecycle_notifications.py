# bedrock_server_manager/plugins/default/server_lifecycle_notifications.py
"""
Plugin to send in-game messages and manage delays during server lifecycle events.
"""

import asyncio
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
    stop_warning_delay: int = Field(
        default=3,
        ge=0,
        le=300,
        description="Seconds to warn connected players before stopping.",
    )
    post_stop_settle_delay: int = Field(
        default=1,
        ge=0,
        le=60,
        description="Seconds to wait after stopping for resources to settle.",
    )
    post_start_settle_delay: int = Field(
        default=1,
        ge=0,
        le=60,
        description="Seconds to wait after starting for initialization.",
    )


class ServerLifecycleNotificationsPlugin(PluginBase):
    """
    Enhances server management by sending in-game notifications and introducing
    delays at critical server lifecycle points (e.g., stop, start, update, delete).
    This gives players warnings and can help ensure smoother transitions.
    """

    settings_model = PluginSettings

    version = "1.4.0"
    plugin_api_version = ">=1.0,<2.0"
    permissions = [PluginScope.SERVERS_COMMAND, PluginScope.SERVERS_READ]
    description = "Enhances server management by sending in-game notifications and introducing delays at critical server lifecycle points."
    author = "dmedina559"
    name = "Server Lifecycle Notifications"

    @app_event("on_load")
    async def plugin_loaded(self) -> None:
        """Logs plugin activation."""
        self.logger.debug(
            "Plugin loaded. Will manage server lifecycle notifications and delays."
        )

    async def _send_ingame_message(
        self, server_name: str, message: str, context: str
    ) -> None:
        """Helper to send an in-game message if the server is running."""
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
                    "Sent %s message to '%s': %s", context, server_name, message
                )
            except Exception as e:
                log_operation_error(
                    self.logger,
                    "Failed to send %s message to '%s': %s",
                    context,
                    server_name,
                    e,
                    error=e,
                )
        else:
            self.logger.debug(
                "Server '%s' not running, skipping %s message.", server_name, context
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

    @app_event("before_server_stop", timeout_seconds=330)
    async def send_shutdown_warning(self, **kwargs: Any) -> None:
        """Sends a shutdown warning and waits before the server stops."""
        delay = await self.get_plugin_setting("stop_warning_delay", default=3)
        server_name = kwargs.get("server_name")
        if not server_name:
            return
        server_name = str(server_name)
        self.logger.debug("Handling before_server_stop for '%s'.", server_name)

        player_count = await self._safe_player_count(server_name)
        if player_count > 0:
            is_running = await self._is_server_running(server_name)
            if is_running:
                warning_message = f"Server is stopping in {delay} seconds..."
                await self._send_ingame_message(
                    server_name, warning_message, "shutdown warning"
                )

                self.logger.debug(
                    "Waiting %ss before '%s' stops.",
                    delay,
                    server_name,
                )
                await asyncio.sleep(delay)

    @app_event("after_server_stop")
    async def wait_after_stop(self, **kwargs: Any) -> None:
        """Waits for a short period after a server stops, e.g., for port release."""

        delay = await self.get_plugin_setting("post_stop_settle_delay", default=1)
        server_name = kwargs.get("server_name")
        result = kwargs.get("result")
        self.logger.debug("Handling after_server_stop for '%s'.", server_name)
        if getattr(result, "status", None) == "success":
            self.logger.debug(
                "Waiting %ss after '%s' stopped.",
                delay,
                server_name,
            )
            await asyncio.sleep(delay)

    @app_event("before_delete_server_data")
    async def send_delete_warning(self, **kwargs: Any) -> None:
        """Sends a final warning before server data is deleted if the server is running."""

        server_name = kwargs.get("server_name")
        if not server_name:
            return
        server_name = str(server_name)
        self.logger.debug("Handling before_delete_server_data for '%s'.", server_name)

        player_count = await self._safe_player_count(server_name)
        if player_count > 0:
            await self._send_ingame_message(
                server_name,
                "WARNING: Server data is being deleted permanently!",
                "data deletion warning",
            )

    @app_event("before_server_update")
    async def send_update_notification(self, **kwargs: Any) -> None:
        """Notifies players before a server update begins."""

        server_name = kwargs.get("server_name")
        if not server_name:
            return
        server_name = str(server_name)
        target_version = kwargs.get("target_version")
        self.logger.debug(
            "Handling before_server_update for '%s' to v%s.",
            server_name,
            target_version,
        )

        player_count = await self._safe_player_count(server_name)
        if player_count > 0:
            await self._send_ingame_message(
                server_name,
                "Server is updating now, please wait...",
                "update notification",
            )

    @app_event("after_server_start")
    async def wait_after_start(self, **kwargs: Any) -> None:
        """Waits for a short period after a server starts to allow initialization."""

        delay = await self.get_plugin_setting("post_start_settle_delay", default=1)
        server_name = kwargs.get("server_name")
        result = kwargs.get("result")
        self.logger.debug("Handling after_server_start for '%s'.", server_name)
        if getattr(result, "status", None) == "success":
            self.logger.debug(
                "Waiting %ss after '%s' started.",
                delay,
                server_name,
            )
            await asyncio.sleep(delay)
