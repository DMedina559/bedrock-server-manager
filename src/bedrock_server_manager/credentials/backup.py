"""Backup encryption keyring management under ``config/credentials/backup.key``."""

import hashlib
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from ..error import ConfigurationError
from .generators import generate_secret
from .storage import (
    CREDENTIALS_DIR_NAME,
    atomic_bytes,
    locked_credential_file,
    private_directory,
    protect,
)

_LOCK = threading.RLock()
logger = logging.getLogger(__name__)
BACKUP_KEYRING_HEADER = "# BSM-KEYRING-V1"

_KEY_ID_SALT = b"bsm-backup-key-id-v1"
_KEY_ID_ITERATIONS = 600_000


def key_id(secret: str) -> str:
    """Derive a deterministic 24-character key identifier from a backup secret."""
    return hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        _KEY_ID_SALT,
        _KEY_ID_ITERATIONS,
        dklen=12,
    ).hex()


class KeyRecord(BaseModel):
    """Single backup recovery key entry in the keyring."""

    model_config = ConfigDict(extra="forbid")
    key_id: str
    created_at: str
    secret: SecretStr


class KeyStore(BaseModel):
    """Parsed versioned backup keyring."""

    model_config = ConfigDict(extra="forbid")
    version: int = 1
    active: str | None = None
    keys: list[KeyRecord] = Field(default_factory=list)


def _parse_keyring_bytes(raw: bytes) -> KeyStore:
    text = raw.decode("utf-8").strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or not lines[0].startswith(BACKUP_KEYRING_HEADER):
        raise ValueError("Invalid backup key file header")
    header = lines[0].removeprefix(BACKUP_KEYRING_HEADER).strip()
    active: str | None = None
    if header:
        if not header.startswith("active="):
            raise ValueError("Invalid backup key header attribute")
        active = header.removeprefix("active=").strip() or None
    records: list[KeyRecord] = []
    for line in lines[1:]:
        if line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 3:
            raise ValueError("Invalid backup key record")
        identifier, created_at, secret = parts
        records.append(
            KeyRecord(
                key_id=identifier,
                created_at=created_at,
                secret=SecretStr(secret),
            )
        )
    return KeyStore(version=1, active=active, keys=records)


def _serialize_keyring(store: KeyStore) -> bytes:
    active = store.active or ""
    lines = [f"{BACKUP_KEYRING_HEADER} active={active}"]
    for record in store.keys:
        lines.append(
            f"{record.key_id} {record.created_at} {record.secret.get_secret_value()}"
        )
    return ("\n".join(lines) + "\n").encode("utf-8")


class BackupCredentials:
    """Keep old backup keys available for recovery when rotating the active key."""

    def __init__(self, config_dir: str):
        self.config_dir = Path(config_dir)
        self.directory = self.config_dir / CREDENTIALS_DIR_NAME
        self.path = self.directory / "backup.key"
        self._cached_stat: tuple[int, int, int] | None = None
        self._cached_store: KeyStore | None = None

    def _validate_structure(self, store: KeyStore) -> KeyStore:
        if (
            store.version != 1
            or len({item.key_id for item in store.keys}) != len(store.keys)
            or (
                store.active is not None
                and store.active not in {item.key_id for item in store.keys}
            )
        ):
            raise ValueError("Invalid backup credential store")
        return store

    def _rotate_incompatible_store(self, *, _locked: bool = False) -> KeyStore:
        def _do_rotate() -> KeyStore:
            if self.path.exists() and not self.path.is_symlink():
                try:
                    current = self._validate_structure(
                        _parse_keyring_bytes(self.path.read_bytes())
                    )
                    if all(
                        key_id(item.secret.get_secret_value()) == item.key_id
                        for item in current.keys
                    ):
                        st = self.path.stat()
                        self._cached_stat = (st.st_ino, st.st_mtime_ns, st.st_size)
                        self._cached_store = current
                        return current
                except Exception:
                    pass
                timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                backup_path = self.directory / f"backup.key.legacy.{timestamp}.bak"
                counter = 1
                while backup_path.exists():
                    backup_path = (
                        self.directory / f"backup.key.legacy.{timestamp}.{counter}.bak"
                    )
                    counter += 1
                atomic_bytes(backup_path, self.path.read_bytes())
            secret = generate_secret("urlsafe", nbytes=32)
            record = KeyRecord(
                key_id=key_id(secret),
                secret=SecretStr(secret),
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            store = KeyStore(version=1, active=record.key_id, keys=[record])
            self._save(store)
            logger.warning(
                "Backup keyring %s contained incompatible key identifiers; preserved legacy copy and rotated to a new active backup key (%s). Older encrypted backups will require their original recovery key.",
                self.path,
                record.key_id,
            )
            return store

        if _locked:
            return _do_rotate()
        lock_path = self.directory / ".backup.key.lock"
        with locked_credential_file(lock_path):
            return _do_rotate()

    def _load(self, *, _locked: bool = False, allow_migrate: bool = False) -> KeyStore:
        if not self.path.exists():
            if self.path.is_symlink():
                raise ConfigurationError("Private storage must not be a symbolic link.")
            self._cached_stat = None
            self._cached_store = None
            return KeyStore()
        if self.path.is_symlink():
            raise ConfigurationError("Private storage must not be a symbolic link.")
        st = self.path.stat()
        stat_key = (st.st_ino, st.st_mtime_ns, st.st_size)
        if self._cached_stat == stat_key and self._cached_store is not None:
            return self._cached_store.model_copy(deep=True)
        private_directory(self.directory)
        protect(self.path)
        st = self.path.stat()
        stat_key = (st.st_ino, st.st_mtime_ns, st.st_size)
        try:
            store = self._validate_structure(
                _parse_keyring_bytes(self.path.read_bytes())
            )
        except Exception:
            raise ConfigurationError("Cannot read backup credentials.") from None
        if any(
            key_id(item.secret.get_secret_value()) != item.key_id for item in store.keys
        ):
            if allow_migrate:
                return self._rotate_incompatible_store(_locked=_locked)
            raise ConfigurationError(
                "Backup keyring contains incompatible key identifiers; rotate the backup key to migrate it safely."
            )
        self._cached_stat = stat_key
        self._cached_store = store.model_copy(deep=True)
        return store

    def _save(self, store: KeyStore) -> None:
        atomic_bytes(self.path, _serialize_keyring(store))
        st = self.path.stat()
        self._cached_stat = (st.st_ino, st.st_mtime_ns, st.st_size)
        self._cached_store = store.model_copy(deep=True)

    def rotate(self) -> KeyRecord:
        """Generate a new active backup key and retain all previous keys."""
        with _LOCK:
            private_directory(self.directory)
            lock_path = self.directory / ".backup.key.lock"
            with locked_credential_file(lock_path):
                store = self._load(_locked=True, allow_migrate=True)
                secret = generate_secret("urlsafe", nbytes=32)
                record = KeyRecord(
                    key_id=key_id(secret),
                    secret=SecretStr(secret),
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
                store.keys.append(record)
                store.active = record.key_id
                self._save(store)
                return record

    def get(self, identifier: str | None = None) -> KeyRecord:
        """Return the requested backup key record or the active key."""
        with _LOCK:
            store = self._load()
            selected = identifier or store.active
            for record in store.keys:
                if record.key_id == selected:
                    return record
        raise ConfigurationError(
            "Backup recovery key is not configured or is unavailable."
        )

    def metadata(self) -> dict[str, Any]:
        """Return non-secret keyring metadata."""
        with _LOCK:
            store = self._load()
            updated_at = None
            if self.path.exists():
                updated_at = datetime.fromtimestamp(
                    self.path.stat().st_mtime, tz=timezone.utc
                )
            return {
                "active": store.active,
                "keys": [
                    {"key_id": item.key_id, "created_at": item.created_at}
                    for item in store.keys
                ],
                "updated_at": updated_at,
            }

    def emergency_kit(self, identifier: str | None = None) -> str:
        """Format a printable offline recovery kit for one backup key."""
        record = self.get(identifier)
        return (
            "BSM backup emergency kit\n\n"
            f"Key ID: {record.key_id}\nCreated: {record.created_at}\n"
            f"Recovery key: {record.secret.get_secret_value()}\n\n"
            "Store this separately from the BSM host. Older backups require their original key.\n"
            "In BSM, upload or select the backup and enter this recovery key.\n"
            "Offline: bedrock-server-manager backup extract BACKUP DESTINATION --recovery-key\n"
        )
