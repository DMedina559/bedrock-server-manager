"""Centralized credentials subsystem facade mounted on ``AppContext.credentials``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from ..error import UserInputError
from ..foundation.concurrency import run_in_thread
from .backup import BackupCredentials
from .jwt import JwtCredentials
from .mfa import MfaCredentials
from .plugins import PluginCredentialsStore

if TYPE_CHECKING:
    from ..context import AppContext

HostCredentialKind = Literal["jwt", "mfa", "backup"]


class CredentialsService:
    """Coordinate host and plugin credential storage, metadata, and rotation."""

    def __init__(self, context: "AppContext"):
        self.context = context
        self.jwt = JwtCredentials(context)
        self.mfa = MfaCredentials(context)
        self._backup: BackupCredentials | None = None
        self.plugins = PluginCredentialsStore(
            context,
            models_provider=lambda: context.plugin_service.credentials_models,
            lifecycle_lock_provider=lambda: (
                context._plugin_manager._lifecycle_lock
                if context._plugin_manager is not None
                else None
            ),
        )

    @property
    def backup(self) -> BackupCredentials:
        """Return the host backup encryption keyring store."""
        if (
            self._backup is None
            or str(self._backup.config_dir) != self.context.config_dir
        ):
            self._backup = BackupCredentials(self.context.config_dir)
        return self._backup

    async def host_overview(self) -> dict[str, Any]:
        """Return fault-isolated, non-secret status metadata for all host credentials."""
        try:
            jwt_meta: dict[str, Any] = await self.jwt.metadata()
        except Exception as error:
            jwt_meta = {
                "configured": False,
                "updated_at": None,
                "fingerprint": None,
                "active_sessions_count": 0,
                "error": f"JWT credential unreadable: {type(error).__name__}",
            }

        try:
            mfa_meta: dict[str, Any] = await self.mfa.metadata()
        except Exception as error:
            mfa_meta = {
                "configured": False,
                "updated_at": None,
                "fingerprint": None,
                "enrolled_accounts_count": 0,
                "error": f"MFA credential unreadable: {type(error).__name__}",
            }

        try:
            backup_raw = await run_in_thread(self.backup.metadata)
            backup_meta: dict[str, Any] = {
                "configured": backup_raw["active"] is not None,
                "active_key_id": backup_raw["active"],
                "key_count": len(backup_raw["keys"]),
                "keys": backup_raw["keys"],
                "updated_at": backup_raw["updated_at"],
            }
        except Exception as error:
            backup_meta = {
                "configured": False,
                "active_key_id": None,
                "key_count": 0,
                "keys": [],
                "updated_at": None,
                "error": f"Backup keyring unreadable: {type(error).__name__}",
            }

        return {
            "jwt": jwt_meta,
            "mfa": mfa_meta,
            "backup": backup_meta,
        }

    async def rotate_host(self, kind: HostCredentialKind) -> dict[str, Any]:
        """Rotate a host credential safely according to its domain semantics."""
        if kind == "jwt":
            result = await self.jwt.rotate()
            return {"kind": "jwt", **result}
        if kind == "mfa":
            result = await self.mfa.rotate()
            return {"kind": "mfa", **result}
        if kind == "backup":
            record = await run_in_thread(self.backup.rotate)
            meta = await run_in_thread(self.backup.metadata)
            return {
                "kind": "backup",
                "configured": True,
                "active_key_id": record.key_id,
                "key_count": len(meta["keys"]),
                "updated_at": meta["updated_at"],
            }
        raise UserInputError(f"Unknown host credential kind '{kind}'.")

    async def backup_emergency_kit(self, key_id: str | None = None) -> str:
        """Export one backup recovery emergency kit."""
        return await run_in_thread(self.backup.emergency_kit, key_id)
