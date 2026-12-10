"""Server backup directory configuration layered over unified snapshot backups."""

import logging
import os
from typing import TYPE_CHECKING

from ...backups.server import UnifiedServerBackups
from ...error import ConfigurationError

if TYPE_CHECKING:
    from ..bedrock_server import BedrockServer


class ServerBackups(UnifiedServerBackups):
    """Create and restore unified .bsmbackup snapshots for a server."""

    def __init__(self, server: "BedrockServer") -> None:
        self.server = server
        self.logger = logging.LoggerAdapter(
            logging.getLogger(__name__), {"server_name": server.server_name}
        )

    @property
    def server_backup_directory(self) -> str | None:
        root = self.server.settings.get("paths.backups")
        return os.path.join(root, self.server.server_name) if root else None

    def _directory(self) -> str:
        directory = self.server_backup_directory
        if not directory:
            raise ConfigurationError(
                f"Backup directory is not configured for '{self.server.server_name}'."
            )
        return directory
