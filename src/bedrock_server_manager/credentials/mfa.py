"""Host MFA encryption credential management under ``config/credentials/mfa.key``."""

from __future__ import annotations

import asyncio
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import func, or_, select

from ..db.models import AccountSecurity
from ..error import ConfigurationError
from ..foundation.concurrency import run_in_thread
from .generators import generate_secret, key_fingerprint
from .storage import (
    CREDENTIALS_DIR_NAME,
    atomic_bytes,
    fsync_directory,
    locked_credential_file,
    private_directory,
    protect,
)

if TYPE_CHECKING:
    from ..context import AppContext

_LOCK = threading.RLock()
_ASYNC_LOCKS: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    WeakKeyDictionary()
)


class MfaCredentials:
    """Host MFA Fernet key lifecycle with crash-safe transactional DB re-encryption."""

    def __init__(self, context: "AppContext"):
        self.context = context

    @property
    def directory(self) -> Path:
        """Absolute path to ``config/credentials``."""
        return Path(self.context.config_dir) / CREDENTIALS_DIR_NAME

    @property
    def path(self) -> Path:
        """Absolute path to ``config/credentials/mfa.key``."""
        return self.directory / "mfa.key"

    @property
    def next_path(self) -> Path:
        """Staging path used during crash-safe key rotation."""
        return self.directory / "mfa.key.next"

    def _load_key_bytes(self, key_path: Path) -> bytes:
        protect(key_path)
        raw = key_path.read_bytes().strip()
        Fernet(raw)
        return raw

    def cipher(self, *, create: bool = False) -> Fernet | MultiFernet:
        """Return a Fernet cipher for encrypting/decrypting stored TOTP secrets.

        If a previous rotation crashed between database commit and file rename,
        ``mfa.key.next`` is loaded ahead of ``mfa.key`` in a :class:`MultiFernet`
        so neither new nor legacy ciphertexts fail to decrypt.
        """
        with _LOCK:
            path = self.path
            next_path = self.next_path
            lock_path = self.directory / ".mfa.key.lock"
            if create:
                private_directory(self.directory)
                with locked_credential_file(
                    lock_path,
                    busy_message="MFA key is busy; retry shortly.",
                ):
                    if not path.exists():
                        key = generate_secret("fernet").encode("ascii")
                        atomic_bytes(path, key + b"\n")
            protect(self.directory, directory=True)
            primary = self._load_key_bytes(path)
            if next_path.exists() and not next_path.is_symlink():
                staged = self._load_key_bytes(next_path)
                return MultiFernet([Fernet(staged), Fernet(primary)])
            return Fernet(primary)

    def _read_metadata_sync(self) -> tuple[bool, datetime | None, str | None]:
        with _LOCK:
            if not self.path.exists():
                return False, None, None
            key = self._load_key_bytes(self.path)
            updated_at = datetime.fromtimestamp(
                self.path.stat().st_mtime, tz=timezone.utc
            )
            return True, updated_at, key_fingerprint(key)

    async def metadata(self) -> dict[str, Any]:
        """Return non-secret status metadata for ``mfa.key``."""
        configured, updated_at, fingerprint = await run_in_thread(
            self._read_metadata_sync
        )
        async with self.context.storage.transaction() as session:
            enrolled_count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(AccountSecurity)
                    .where(AccountSecurity.totp_secret.is_not(None))
                )
                or 0
            )
        return {
            "configured": configured,
            "updated_at": updated_at,
            "fingerprint": fingerprint,
            "enrolled_accounts_count": enrolled_count,
        }

    @property
    def lock_path(self) -> Path:
        return self.directory / ".mfa.key.lock"

    def _stage_next_key_sync(self, new_key: bytes) -> None:
        with _LOCK:
            private_directory(self.directory)
            with locked_credential_file(self.lock_path):
                atomic_bytes(self.next_path, new_key + b"\n")

    def _promote_next_key_sync(self) -> datetime:
        with _LOCK:
            private_directory(self.directory)
            with locked_credential_file(self.lock_path):
                if not self.next_path.exists():
                    raise ConfigurationError(
                        "Staged MFA key is missing during promotion."
                    )
                os.replace(self.next_path, self.path)
                protect(self.path)
                fsync_directory(self.directory)
                return datetime.fromtimestamp(
                    self.path.stat().st_mtime, tz=timezone.utc
                )

    def _cleanup_next_key_sync(self) -> None:
        with _LOCK:
            private_directory(self.directory)
            with locked_credential_file(self.lock_path):
                self.next_path.unlink(missing_ok=True)
                fsync_directory(self.directory)

    def async_lock(self) -> asyncio.Lock:
        """Return the per-(event-loop, config_dir) lock coordinating MFA operations."""
        loop = asyncio.get_running_loop()
        key = str(Path(self.context.config_dir).resolve())
        loop_locks = _ASYNC_LOCKS.setdefault(loop, {})
        lock = loop_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            loop_locks[key] = lock
        return lock

    def _can_decrypt(self, fernet: Fernet, ciphertext: str) -> bool:
        try:
            fernet.decrypt(ciphertext.encode("utf-8"))
            return True
        except InvalidToken:
            return False

    async def recover_pending_rotation(self) -> bool:
        """Reconcile an interrupted MFA key rotation if ``mfa.key.next`` exists.

        Returns ``True`` if a pending rotation artifact was recovered or cleaned up.
        Must be called while holding :meth:`async_lock`.
        """
        if not await run_in_thread(self.next_path.exists):
            return False

        next_bytes = await run_in_thread(self._load_key_bytes, self.next_path)
        next_fernet = Fernet(next_bytes)
        has_current = await run_in_thread(self.path.exists)
        current_fernet = (
            Fernet(await run_in_thread(self._load_key_bytes, self.path))
            if has_current
            else None
        )

        should_promote = False
        async with self.context.storage.transaction(durable=True) as session:
            rows = list(
                (
                    await session.scalars(
                        select(AccountSecurity).where(
                            or_(
                                AccountSecurity.totp_secret.is_not(None),
                                AccountSecurity.pending_secret.is_not(None),
                            )
                        )
                    )
                ).all()
            )
            if not rows:
                should_promote = not has_current
            else:
                any_next = False
                any_current_only = False
                for row in rows:
                    for val in (row.totp_secret, row.pending_secret):
                        if val is None:
                            continue
                        if self._can_decrypt(next_fernet, val):
                            any_next = True
                        elif current_fernet is not None and self._can_decrypt(
                            current_fernet, val
                        ):
                            any_current_only = True
                        else:
                            raise ConfigurationError(
                                "Stored TOTP secrets cannot be decrypted by either mfa.key or mfa.key.next."
                            )

                if any_next:
                    if any_current_only and current_fernet is not None:
                        for row in rows:
                            updated = False
                            if row.totp_secret is not None and not self._can_decrypt(
                                next_fernet, row.totp_secret
                            ):
                                pt = current_fernet.decrypt(
                                    row.totp_secret.encode("utf-8")
                                )
                                row.totp_secret = next_fernet.encrypt(pt).decode(
                                    "utf-8"
                                )
                                updated = True
                            if (
                                row.pending_secret is not None
                                and not self._can_decrypt(
                                    next_fernet, row.pending_secret
                                )
                            ):
                                pt = current_fernet.decrypt(
                                    row.pending_secret.encode("utf-8")
                                )
                                row.pending_secret = next_fernet.encrypt(pt).decode(
                                    "utf-8"
                                )
                                updated = True
                            if updated:
                                row.version += 1
                    should_promote = True

        # Only promote or clean up the staged key AFTER the DB transaction has committed.
        if should_promote:
            await run_in_thread(self._promote_next_key_sync)
        else:
            await run_in_thread(self._cleanup_next_key_sync)
        return True

    async def rotate(self) -> dict[str, Any]:
        """Rotate ``mfa.key`` and atomically re-encrypt all stored TOTP secrets."""
        async with self.async_lock():
            await self.recover_pending_rotation()

            new_key_str = generate_secret("fernet")
            new_key = new_key_str.encode("ascii")
            new_fernet = Fernet(new_key)

            staged = False
            entering_commit = False
            reencrypted = 0
            try:
                async with self.context.storage.transaction(durable=True) as session:
                    rows = list(
                        (
                            await session.scalars(
                                select(AccountSecurity).where(
                                    or_(
                                        AccountSecurity.totp_secret.is_not(None),
                                        AccountSecurity.pending_secret.is_not(None),
                                    )
                                )
                            )
                        ).all()
                    )

                    key_exists = await run_in_thread(self.path.exists)
                    if not key_exists:
                        if rows:
                            raise ConfigurationError(
                                "Cannot rotate MFA key because credentials/mfa.key is missing while accounts have encrypted TOTP secrets."
                            )
                        await run_in_thread(self._stage_next_key_sync, new_key)
                        staged = True
                        updated_at = await run_in_thread(self._promote_next_key_sync)
                        staged = False
                        return {
                            "configured": True,
                            "updated_at": updated_at,
                            "fingerprint": key_fingerprint(new_key),
                            "reencrypted_accounts": 0,
                        }

                    old_cipher = await run_in_thread(lambda: self.cipher(create=False))
                    await run_in_thread(self._stage_next_key_sync, new_key)
                    staged = True
                    for row in rows:
                        if row.totp_secret is not None:
                            plaintext = old_cipher.decrypt(
                                row.totp_secret.encode("utf-8")
                            )
                            row.totp_secret = new_fernet.encrypt(plaintext).decode(
                                "utf-8"
                            )
                        if row.pending_secret is not None:
                            plaintext = old_cipher.decrypt(
                                row.pending_secret.encode("utf-8")
                            )
                            row.pending_secret = new_fernet.encrypt(plaintext).decode(
                                "utf-8"
                            )
                        row.version += 1
                        reencrypted += 1
                    entering_commit = True
            except InvalidToken as error:
                if staged and not entering_commit:
                    await run_in_thread(self._cleanup_next_key_sync)
                raise ConfigurationError(
                    "Cannot rotate MFA key because stored TOTP secrets do not match credentials/mfa.key."
                ) from error
            except BaseException:
                # Only delete mfa.key.next if failure occurred before entering
                # transaction commit. On ambiguous commit errors or cancellation
                # during/after commit, keep mfa.key.next so cipher() and
                # recover_pending_rotation() can reconcile safely.
                if staged and not entering_commit:
                    await run_in_thread(self._cleanup_next_key_sync)
                raise

            updated_at = await run_in_thread(self._promote_next_key_sync)
            return {
                "configured": True,
                "updated_at": updated_at,
                "fingerprint": key_fingerprint(new_key),
                "reencrypted_accounts": reencrypted,
            }
