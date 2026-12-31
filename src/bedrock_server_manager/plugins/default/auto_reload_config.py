# bedrock_server_manager/plugins/default/auto_reload_config.py
"""
Plugin that automatically reloads server configurations after changes.
"""

from typing import Any

from bedrock_server_manager import PluginBase, PluginScope, app_event
from bedrock_server_manager.models import (
    BatchOperationResponse,
    SendCommandRequest,
)


class AutoReloadPlugin(PluginBase):
    """Automatically sends a ``reload`` command to a running server after its
    configuration files (e.g., allowlist.json, permissions.json) are modified,
    ensuring changes take effect immediately without manual intervention.
    """

    version = "1.4.0"
    plugin_api_version = ">=1.0,<2.0"
    permissions = [PluginScope.SERVERS_COMMAND, PluginScope.SERVERS_READ]
    description = "Automatically sends a `reload` command to a running server after its configuration files (e.g., allowlist.json, permissions.json) are modified."
    author = "dmedina559"
    name = "Auto Reload Config"

    @app_event("on_load")
    async def plugin_loaded(self):
        """Logs a message when the plugin is loaded."""
        self.logger.debug(
            "Plugin loaded. Will send reload commands after config changes if server is running."
        )

    async def _send_reload_command(self, server_name: str, command: str, context: str):
        """Sends a given command to a server if it's running."""
        if await self._is_server_running(server_name):
            try:
                self.logger.info(
                    "%s changed for '%s', triggering reload.",
                    context.capitalize(),
                    server_name,
                )
                await self.api.server.send_command(
                    request=SendCommandRequest(server_name=server_name, command=command)
                )
                self.logger.debug(
                    "Reload command delivered to server '%s'.", server_name
                )
            except Exception as e:
                self.logger.warning(
                    "Could not reload configuration for server '%s': %s",
                    server_name,
                    e,
                    exc_info=True,
                )
        else:
            self.logger.debug(
                "Server '%s' is not running, skipping reload after %s change.",
                server_name,
                context,
            )

    @app_event("after_allowlist_change")
    async def send_allowlist_reload_command(self, **kwargs: Any):
        """Triggers an ``allowlist reload`` if the allowlist was successfully modified."""

        server_name = str(kwargs.get("server_name"))
        result = kwargs.get("result")
        self.logger.debug("Handling after_allowlist_change for '%s'.", server_name)

        if isinstance(result, BatchOperationResponse) and result.applied:
            await self._send_reload_command(
                server_name,
                "allowlist reload",
                "allowlist",
            )
        else:
            self.logger.debug(
                "Allowlist operation for '%s' applied no changes, skipping reload.",
                server_name,
            )

    @app_event("after_permission_change")
    async def send_permission_reload_command(self, **kwargs: Any):
        """Triggers a ``permission reload`` if permissions were successfully modified."""

        server_name = str(kwargs.get("server_name"))
        result = kwargs.get("result")
        self.logger.debug("Handling after_permission_change for '%s'.", server_name)

        if isinstance(result, BatchOperationResponse) and result.applied:
            await self._send_reload_command(
                server_name,
                "permission reload",
                "permission",
            )
        else:
            self.logger.debug(
                "Permission operation for '%s' applied no changes, skipping reload.",
                server_name,
            )

    @app_event("after_packet_limit_config_change")
    async def send_packet_limit_reload_command(self, **kwargs: Any):
        """Triggers ``reloadpacketlimitconfig`` after ``packetlimitconfig.json`` changes."""
        server_name = str(kwargs.get("server_name"))
        result = kwargs.get("result")
        self.logger.debug(
            "Handling after_packet_limit_config_change for '%s'.", server_name
        )

        if getattr(result, "status", None) == "success":
            await self._send_reload_command(
                server_name,
                "reloadpacketlimitconfig",
                "packet limit config",
            )
