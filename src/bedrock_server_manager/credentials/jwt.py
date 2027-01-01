"""Durable JWT signing credential management under ``config/credentials/jwt.key``."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from sqlalchemy import func, select, update

from ..db.models import LoginSession
from ..error import ConfigurationError
from ..foundation.concurrency import run_in_thread
from .generators import generate_secret, key_fingerprint
from .storage import (
    CREDENTIALS_DIR_NAME,
    atomic_bytes,
    locked_credential_file,
    private_directory,
    protect,
)

if TYPE_CHECKING:
    from ..config.settings import Settings
    from ..context import AppContext

logger = logging.getLogger(__name__)
_LOCK = threading.RLock()
_ASYNC_LOCKS: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    WeakKeyDictionary()
)
PRIVATE_FIELDS = frozenset({"jwt_secret_key", "jwt_key_initialized"})


def _get_async_lock(config_dir: str | Path) -> asyncio.Lock:
    """Return the per-(event-loop, config_dir) lock coordinating JWT operations."""
    loop = asyncio.get_running_loop()
    key = str(Path(config_dir).resolve())
    loop_locks = _ASYNC_LOCKS.setdefault(loop, {})
    lock = loop_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        loop_locks[key] = lock
    return lock


def _parse_key_bytes(data: bytes) -> str:
    if len(data) > 8192:
        raise ValueError("Invalid signing credential")
    text = data.decode("utf-8").strip("\r\n")
    if (
        not 1 <= len(text) <= 4096
        or "\n" in text
        or "\r" in text
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in text)
        or any(ch in "{}" for ch in text)
    ):
        raise ValueError("Invalid signing credential")
    return text


def _read_key(path: Path) -> str:
    if not path.is_file():
        raise ConfigurationError("Signing credential is not a regular file.")
    protect(path)
    with path.open("rb") as stream:
        data = stream.read(8193)
    return _parse_key_bytes(data)


def _write_key(path: Path, key: str) -> None:
    atomic_bytes(path, f"{key}\n".encode("utf-8"))


def _file_key(
    config_dir: str, legacy: str | None, initialized: bool, create: bool
) -> str | None:
    """Serialize initial publication across processes; never replace a live key."""
    with _LOCK:
        root = Path(config_dir)
        candidate = root / CREDENTIALS_DIR_NAME / "jwt.key"
        if (
            not create
            and legacy is None
            and not initialized
            and not candidate.exists()
            and not candidate.is_symlink()
        ):
            return None
        directory = private_directory(root / CREDENTIALS_DIR_NAME)
        path = directory / "jwt.key"
        lock_path = directory / ".jwt.key.lock"
        with locked_credential_file(
            lock_path,
            busy_message="Signing credential is busy; retry startup.",
        ):
            if path.exists() or path.is_symlink():
                key = _read_key(path)
                if legacy is not None and key != legacy:
                    raise ConfigurationError(
                        "Signing credential conflicts with the database; restore matching configuration and database."
                    )
                return key
            if initialized:
                raise ConfigurationError(
                    "Signing credential is missing; restore credentials/jwt.key."
                )
            if legacy is None and not create:
                return None
            key = (
                legacy if legacy is not None else generate_secret("urlsafe", nbytes=32)
            )
            if not isinstance(key, str) or not 1 <= len(key) <= 4096:
                raise ConfigurationError("Legacy signing credential is invalid.")
            _write_key(path, key)
            if _read_key(path) != key:
                raise ConfigurationError("Cannot verify signing credential.")
            return key


def _rotate_file_key(config_dir: str) -> tuple[str, datetime]:
    """Generate and atomically replace ``credentials/jwt.key``."""
    with _LOCK:
        root = Path(config_dir)
        directory = private_directory(root / CREDENTIALS_DIR_NAME)
        path = directory / "jwt.key"
        lock_path = directory / ".jwt.key.lock"
        with locked_credential_file(
            lock_path,
            busy_message="Signing credential is busy; retry shortly.",
        ):
            new_key = generate_secret("urlsafe", nbytes=32)
            _write_key(path, new_key)
            if _read_key(path) != new_key:
                raise ConfigurationError("Cannot verify rotated signing credential.")
            updated_at = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            return new_key, updated_at


async def signing_key(settings: "Settings", *, create: bool = True) -> str | None:
    """Migrate once, commit the nonsecret marker, then retain a process-local key."""
    cached = settings._jwt_signing_credential
    if cached is not None:
        return cached
    lock = _get_async_lock(settings.config_dir)
    async with lock:
        cached = settings._jwt_signing_credential
        if cached is not None:
            return cached
        legacy = settings.get("web.jwt_secret_key")
        initialized = settings.get("web.jwt_key_initialized", False)
        if not initialized and legacy is None:
            async with settings.storage.db.session_manager() as session:
                initialized = (
                    await session.scalar(select(LoginSession.id).limit(1)) is not None
                )
        try:
            key = await run_in_thread(
                _file_key, settings.config_dir, legacy, initialized, create
            )
        except ConfigurationError:
            raise
        except Exception:
            raise ConfigurationError(
                "Cannot read or protect signing credential; restore credentials/jwt.key."
            ) from None
        if key is None:
            return None

        def migrate(candidate: Any) -> None:
            if candidate.web.jwt_secret_key not in (None, legacy):
                raise ConfigurationError(
                    "Signing configuration changed during migration; retry startup."
                )
            candidate.set("web.jwt_secret_key", None)
            candidate.set("web.jwt_key_initialized", True)

        await settings.storage.commit_settings(settings.state, migrate)
        settings._jwt_signing_credential = key
        return key


class JwtCredentials:
    """Host JWT signing credential lifecycle and safe rotation."""

    def __init__(self, context: "AppContext"):
        self.context = context

    @property
    def path(self) -> Path:
        """Absolute path to ``config/credentials/jwt.key``."""
        return Path(self.context.config_dir) / CREDENTIALS_DIR_NAME / "jwt.key"

    async def get_signing_key(self, *, create: bool = True) -> str | None:
        """Return the active JWT signing key, migrating or initializing if requested."""
        return await signing_key(self.context.settings, create=create)

    def _read_metadata_sync(self) -> tuple[bool, datetime | None, str | None]:
        path = self.path
        if not path.exists():
            return False, None, None
        key = _read_key(path)
        updated_at = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        return True, updated_at, key_fingerprint(key)

    async def metadata(self) -> dict[str, Any]:
        """Return non-secret status metadata for ``jwt.key``."""
        configured, updated_at, fingerprint = await run_in_thread(
            self._read_metadata_sync
        )
        now = int(time.time())
        async with self.context.storage.transaction() as session:
            active_sessions = int(
                await session.scalar(
                    select(func.count())
                    .select_from(LoginSession)
                    .where(
                        LoginSession.revoked_at.is_(None),
                        LoginSession.expires_at > now,
                    )
                )
                or 0
            )
        return {
            "configured": configured,
            "updated_at": updated_at,
            "fingerprint": fingerprint,
            "active_sessions_count": active_sessions,
        }

    async def rotate(self) -> dict[str, Any]:
        """Rotate ``jwt.key`` and immediately revoke all active login sessions."""
        lock = _get_async_lock(self.context.config_dir)
        async with lock:
            new_key, updated_at = await run_in_thread(
                _rotate_file_key, self.context.config_dir
            )
            # Immediately align in-memory signing key with durable disk state so a
            # subsequent DB error never leaves this process signing with the retired key.
            self.context.settings._jwt_signing_credential = new_key

            def mark_initialized(candidate: Any) -> None:
                candidate.set("web.jwt_secret_key", None)
                candidate.set("web.jwt_key_initialized", True)

            try:
                await self.context.settings.storage.commit_settings(
                    self.context.settings.state, mark_initialized
                )

                now = int(time.time())
                async with self.context.storage.transaction() as session:
                    result = await session.execute(
                        update(LoginSession)
                        .where(LoginSession.revoked_at.is_(None))
                        .values(revoked_at=now)
                    )
                    sessions_revoked = int(getattr(result, "rowcount", 0) or 0)
            finally:
                if self.context._connection_manager is not None:
                    cm = self.context._connection_manager
                    for client in list(cm.active_connections.values()):
                        if (
                            client.authorization is None
                            or client.authorization.token_id is None
                        ):
                            try:
                                await cm._authorization_changed(client)
                            except Exception as error:
                                logger.warning(
                                    "Failed to notify WebSocket client after JWT key rotation: %s",
                                    error,
                                )

            return {
                "configured": True,
                "updated_at": updated_at,
                "fingerprint": key_fingerprint(new_key),
                "sessions_revoked": sessions_revoked,
            }
