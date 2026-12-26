"""Private credential storage for BSM Marketplace source authentication tokens."""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..credentials.storage import (
    CREDENTIALS_DIR_NAME,
    atomic_json,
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
    return True
