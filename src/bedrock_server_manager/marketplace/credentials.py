"""Private credential storage for BSM Marketplace source authentication tokens."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..credentials.storage import (
    CREDENTIALS_DIR_NAME,
    atomic_json,
    fsync_directory,
    private_directory,
)
from ..error import ConfigurationError, UserInputError

_SOURCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SOURCE_CREDENTIALS_SUBDIR = "marketplace_sources"


def _source_credentials_dir(config_dir: str | Path, *, create: bool = False) -> Path:
    root = Path(config_dir).resolve()
    creds_root = root / CREDENTIALS_DIR_NAME
    sources_dir = creds_root / _SOURCE_CREDENTIALS_SUBDIR
    if create:
        private_directory(creds_root)
        return private_directory(sources_dir)
    if creds_root.is_symlink() or sources_dir.is_symlink():
        raise ConfigurationError(
            "Marketplace source credential directory must not be a symlink."
        )
    return sources_dir


def _source_token_path(
    config_dir: str | Path, source_id: str, *, create_dir: bool = False
) -> Path:
    if not _SOURCE_ID_RE.match(source_id):
        raise UserInputError(f"Invalid marketplace source identifier '{source_id}'.")
    base_dir = _source_credentials_dir(config_dir, create=create_dir)
    candidate = base_dir / f"{source_id}.json"
    # Check symlink status BEFORE resolving so symlinks pointing within base_dir are caught.
    if candidate.is_symlink():
        raise ConfigurationError("Marketplace source credential must not be a symlink.")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(base_dir.resolve()):
        raise ConfigurationError(
            "Resolved marketplace source credential path escapes root."
        )
    return candidate


def save_source_token(config_dir: str | Path, source_id: str, token: str) -> None:
    """Persist an authentication token for a marketplace source in private storage."""
    cleaned = token.strip()
    if not cleaned:
        raise UserInputError("Source authentication token cannot be empty.")
    path = _source_token_path(config_dir, source_id, create_dir=True)
    atomic_json(path, {"token": cleaned})


def load_source_token(config_dir: str | Path, source_id: str) -> str | None:
    """Load the stored authentication token for a marketplace source, if present."""
    path = _source_token_path(config_dir, source_id, create_dir=False)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ConfigurationError(
            f"Failed to read credentials for marketplace source '{source_id}'."
        ) from error
    if not isinstance(payload, dict):
        return None
    token = payload.get("token")
    return token if isinstance(token, str) and token.strip() else None


def has_source_token(config_dir: str | Path, source_id: str) -> bool:
    """Return True when a non-empty token is stored for ``source_id``."""
    try:
        return load_source_token(config_dir, source_id) is not None
    except ConfigurationError:
        return False


def delete_source_token(config_dir: str | Path, source_id: str) -> bool:
    """Remove stored credentials for a marketplace source if present."""
    path = _source_token_path(config_dir, source_id, create_dir=False)
    if not path.exists():
        return False
    path.unlink(missing_ok=True)
    fsync_directory(path.parent)
    return True


@dataclass(frozen=True)
class CredentialMutation:
    """Private write-ahead record linking filesystem state to a database revision."""

    previous_exists: bool
    previous_revision: str | None
    previous_token: str | None = field(repr=False)
    next_exists: bool
    next_revision: str | None
    next_token: str | None = field(repr=False)


def _journal_path(config_dir: str, source_id: str, *, create: bool = False) -> Path:
    token_path = _source_token_path(config_dir, source_id, create_dir=create)
    path = token_path.with_suffix(".journal")
    if path.is_symlink():
        raise ConfigurationError(
            "Marketplace credential journal must not be a symlink."
        )
    return path


def write_credential_journal(
    config_dir: str, source_id: str, mutation: CredentialMutation
) -> None:
    """Persist intent before modifying the token file."""
    path = _journal_path(config_dir, source_id, create=True)
    if path.exists():
        raise ConfigurationError(
            "A marketplace credential transaction requires recovery."
        )
    # Persist newly created parent directories as well as the journal itself.
    fsync_directory(path.parent.parent)
    fsync_directory(path.parent.parent.parent)
    atomic_json(path, asdict(mutation))


def read_credential_journals(config_dir: str) -> dict[str, CredentialMutation]:
    """Read incomplete transactions without exposing token values in errors."""
    directory = _source_credentials_dir(config_dir)
    result = {}
    for path in directory.glob("*.journal"):
        source_id = path.stem
        try:
            checked = _journal_path(config_dir, source_id)
            payload = json.loads(checked.read_text(encoding="utf-8"))
            mutation = CredentialMutation(**payload)
            for exists, revision, token in (
                (
                    mutation.previous_exists,
                    mutation.previous_revision,
                    mutation.previous_token,
                ),
                (mutation.next_exists, mutation.next_revision, mutation.next_token),
            ):
                if (
                    type(exists) is not bool
                    or (
                        revision is not None
                        and (
                            not isinstance(revision, str)
                            or not re.fullmatch(r"[a-f0-9]{32}", revision)
                        )
                    )
                    or (
                        token is not None
                        and (not isinstance(token, str) or not token.strip())
                    )
                    or (not exists and (revision is not None or token is not None))
                ):
                    raise ValueError
            if mutation.next_exists and mutation.next_revision is None:
                raise ValueError
            result[source_id] = mutation
        except (OSError, ValueError, TypeError, UserInputError):
            raise ConfigurationError(
                "Invalid marketplace credential transaction journal."
            ) from None
    return result


def remove_credential_journal(config_dir: str, source_id: str) -> None:
    """Remove a completed transaction only after token and metadata are durable."""
    path = _journal_path(config_dir, source_id)
    if path.exists():
        path.unlink()
        fsync_directory(path.parent)
