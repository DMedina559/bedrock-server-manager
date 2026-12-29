# src/bedrock_server_manager/services/server_service.py
"""
Service managing server domain state mutations and business rules.
"""

from typing import TYPE_CHECKING, Awaitable, Callable, Dict, Optional

from pydantic import JsonValue

from ..error import ConfigParseError
from ..models.common import BanMutation
from ..state.models import BanItem, ServerConfigState
from ..state.updates import ServerUpdate

if TYPE_CHECKING:
    from ..db.storage import Storage
    from ..state.app_state import AppState


class ServerService:
    """Handle business logic and mutations for Bedrock servers."""

    def __init__(
        self,
        state: "AppState",
        storage: "Storage",
        ban_changed: Callable[[str], None] | None = None,
    ):
        self.state = state
        self.storage = storage
        self._ban_changed = ban_changed

    async def register_or_update_server(
        self,
        server_name: str,
        installed_version: Optional[str] = None,
        status: Optional[str] = None,
        autoupdate: Optional[bool] = None,
        autostart: Optional[bool] = None,
        target_version: Optional[str] = None,
        custom: Optional[Dict[str, JsonValue]] = None,
    ) -> ServerConfigState:
        """Register or updates server state model while maintaining dirty tracking."""
        values: dict[str, object] = {"server_name": server_name}
        for name, value in (
            ("installed_version", installed_version),
            ("status", status),
            ("autoupdate", autoupdate),
            ("autostart", autostart),
            ("target_version", target_version),
            ("custom", custom),
        ):
            if value is not None:
                values[name] = value
        return await self.apply_update(ServerUpdate.model_validate(values))

    async def apply_update(
        self,
        request: ServerUpdate,
        *,
        before_publish: Callable[[], Awaitable[None]] | None = None,
        durable: bool = False,
    ) -> ServerConfigState:
        request = ServerUpdate.model_validate(request)

        def build(existing: ServerConfigState | None) -> ServerConfigState:
            self.state.servers.maintenance(request.server_name).check()
            data = existing.model_dump() if existing else {}
            data.update(request.model_dump(exclude_unset=True))
            return ServerConfigState.model_validate(data)

        return await self.storage.commit_record(
            request.server_name,
            get_lock=self.state.servers.get_lock,
            get=self.state.servers.get,
            build=build,
            save=self.storage.server_repo.save_server,
            publish=self.state.servers.publish,
            before_publish=before_publish,
            durable=durable,
        )

    async def update_setting(
        self, server_name: str, key: str, value: JsonValue
    ) -> None:
        """Apply a single configuration path to the latest validated snapshot."""
        parts = key.split(".")
        roots = {
            "server_info": {"installed_version", "status"},
            "settings": {"autoupdate", "autostart", "target_version"},
        }

        def build(existing: ServerConfigState | None) -> ServerConfigState:
            self.state.servers.maintenance(server_name).check()
            record = existing or ServerConfigState(server_name=server_name)
            data = record.model_dump()
            if parts[0] == "custom":
                current = data
                for part in parts[:-1]:
                    current = current.setdefault(part, {})
                    if not isinstance(current, dict):
                        raise ConfigParseError(
                            "Configuration path conflicts with an existing value."
                        )
                current[parts[-1]] = value
            elif len(parts) == 2 and parts[1] in roots.get(parts[0], set()):
                data[parts[1]] = value
            else:
                raise ConfigParseError(
                    "Unknown server configuration path. Use custom for extension settings."
                )
            return ServerConfigState.model_validate(data)

        await self.storage.commit_record(
            server_name,
            get_lock=self.state.servers.get_lock,
            get=self.state.servers.get,
            build=build,
            save=self.storage.server_repo.save_server,
            publish=self.state.servers.publish,
        )

    async def set_autostart(self, server_name: str, enabled: bool) -> None:
        """Set server autostart flag."""
        await self.register_or_update_server(server_name, autostart=enabled)

    async def set_autoupdate(self, server_name: str, enabled: bool) -> None:
        """Set server autoupdate flag."""
        await self.register_or_update_server(server_name, autoupdate=enabled)

    async def add_server_ban(
        self,
        server_name: str,
        player_name: str,
        xuid: str,
        reason: Optional[str] = None,
    ) -> BanMutation:
        """Adds or updates a server ban record."""
        async with self.storage.transaction() as session:
            result = await self.storage.ban_repo.add_or_update_ban(
                session, server_name, player_name, xuid, reason
            )
        if self._ban_changed is not None:
            self._ban_changed(server_name)
        return result

    async def remove_server_ban(self, server_name: str, xuid: str) -> BanMutation:
        """Remove a server ban record by XUID."""
        async with self.storage.transaction() as session:
            result = await self.storage.ban_repo.remove_ban(session, server_name, xuid)
        if self._ban_changed is not None:
            self._ban_changed(server_name)
        return result

    async def add_server_bans(
        self,
        server_name: str,
        players: list[tuple[str, str, Optional[str]]],
    ) -> tuple[list[str], list[str]]:
        """Add or update multiple server ban records in one transaction."""
        async with self.storage.transaction() as session:
            applied, skipped = await self.storage.ban_repo.add_or_update_bans_batch(
                session, server_name, players
            )
        if applied and self._ban_changed is not None:
            self._ban_changed(server_name)
        return applied, skipped

    async def remove_server_bans(
        self, server_name: str, xuids: list[str]
    ) -> tuple[list[str], list[str]]:
        """Remove multiple server ban records by XUID in one transaction."""
        async with self.storage.transaction() as session:
            applied, skipped = await self.storage.ban_repo.remove_bans_batch(
                session, server_name, xuids
            )
        if applied and self._ban_changed is not None:
            self._ban_changed(server_name)
        return applied, skipped

    async def get_server_bans(self, server_name: str) -> list[BanItem]:
        """Return all bans for a specific server."""
        async with self.storage.transaction() as session:
            return await self.storage.ban_repo.get_bans(session, server_name)
