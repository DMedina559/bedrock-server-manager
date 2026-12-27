"""Validation, SSRF protection, integrity hashing, and version comparison helpers."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

from packaging.version import InvalidVersion, Version

from ..error import UserInputError
from ..foundation.concurrency import run_in_thread

_GITHUB_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_VERSION_PART_RE = re.compile(r"(\d+|[A-Za-z]+)")
_INVALID_REF_CHARS_RE = re.compile(r"[\x00-\x20\x7f~^:?*\[\\#&%]")
_CLOUD_METADATA_IPS = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("fd00:ec2::254"),
    }
)
MAX_EXTERNAL_URL_LENGTH = 2048


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def validate_local_directory(location: str) -> Path:
    """Validate and resolve a local filesystem marketplace source directory."""
    raw = (location or "").strip()
    if not raw or _has_control_chars(raw):
        raise UserInputError("Local source path must be a non-empty directory path.")
    path = Path(raw).expanduser().resolve()
    if not path.exists():
        raise UserInputError(
            f"Local marketplace source directory does not exist: {path}"
        )
    if not path.is_dir():
        raise UserInputError(
            f"Local marketplace source path is not a directory: {path}"
        )
    return path


def validate_github_repo(location: str) -> str:
    """Normalize and validate a GitHub repository reference to ``owner/repo``."""
    raw = (location or "").strip()
    if not raw or _has_control_chars(raw):
        raise UserInputError("GitHub source location is required (e.g. 'owner/repo').")

    if raw.startswith(("http://", "https://")):
        parsed = urlparse(raw)
        if parsed.scheme != "https":
            raise UserInputError("GitHub repository URLs must use HTTPS.")
        host = (parsed.hostname or "").lower().rstrip(".")
        if host not in {"github.com", "www.github.com"}:
            raise UserInputError(
                "GitHub source URL must point to github.com (or use 'owner/repo')."
            )
        if parsed.username or parsed.password:
            raise UserInputError(
                "Do not embed credentials in repository URLs; use the token field instead."
            )
        parts = [p for p in parsed.path.strip("/").split("/") if p]
        if len(parts) < 2:
            raise UserInputError(
                "GitHub URL must include owner and repository (https://github.com/owner/repo)."
            )
        owner, repo = parts[0], parts[1]
        if repo.endswith(".git"):
            repo = repo[:-4]
        slug = f"{owner}/{repo}"
    else:
        slug = raw.strip("/")
        if slug.endswith(".git"):
            slug = slug[:-4]

    if not _GITHUB_SLUG_RE.match(slug) or ".." in slug:
        raise UserInputError(
            f"Invalid GitHub repository '{location}'. Expected 'owner/repo'."
        )
    owner, repo = slug.split("/", 1)
    if owner in {".", ".."} or repo in {".", ".."}:
        raise UserInputError(
            f"Invalid GitHub repository '{location}'. Expected 'owner/repo'."
        )
    return slug


def validate_git_ref(ref: str) -> str:
    """Validate a Git branch, tag, or commit reference for safe URL usage."""
    cleaned = (ref or "").strip()
    if not cleaned or len(cleaned) > 255:
        raise UserInputError("Git ref must be between 1 and 255 characters long.")
    if (
        _INVALID_REF_CHARS_RE.search(cleaned)
        or ".." in cleaned
        or "@{" in cleaned
        or "//" in cleaned
        or cleaned.startswith(("-", "/", "."))
        or cleaned.endswith(("/", ".", ".lock"))
    ):
        raise UserInputError(f"Invalid Git ref '{ref}'.")
    return cleaned


def validate_relative_repo_path(path: str) -> str:
    """Validate a repository-relative POSIX path without traversal or query injection."""
    raw = (path or "").strip().replace("\\", "/")
    if not raw or _has_control_chars(raw) or any(ch in raw for ch in ("?", "#", "&")):
        raise UserInputError(f"Invalid repository path '{path}'.")
    stripped = raw.lstrip("/")
    posix = PurePosixPath(stripped)
    if (
        not stripped
        or posix.is_absolute()
        or any(part in {"", ".", ".."} for part in posix.parts)
    ):
        raise UserInputError(f"Invalid repository path '{path}'.")
    return "/".join(posix.parts)


def sanitize_external_url(raw: Any) -> str | None:
    """Return a safe ``http://`` or ``https://`` metadata URL, or ``None`` if unsafe."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_EXTERNAL_URL_LENGTH
        or _has_control_chars(cleaned)
    ):
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    if not parsed.hostname or parsed.username or parsed.password:
        return None
    return cleaned


def is_disallowed_ip(ip_str: str, *, allow_private_lan: bool = False) -> bool:
    """Return True when ``ip_str`` falls in a disallowed network range."""
    try:
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        ip in _CLOUD_METADATA_IPS
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
    ):
        return True
    if allow_private_lan:
        # Allow private/loopback/CGNAT addresses in explicit self-hosted opt-in mode,
        # while still blocking non-private reserved ranges.
        if ip.is_reserved and not (ip.is_private or ip.is_loopback):
            return True
        return False
    return bool(not ip.is_global or ip.is_private or ip.is_loopback or ip.is_reserved)


def _is_disallowed_ip(ip_str: str, *, allow_private_lan: bool = False) -> bool:
    return is_disallowed_ip(ip_str, allow_private_lan=allow_private_lan)


def validate_remote_url(
    url: str,
    *,
    allowed_hosts: set[str] | frozenset[str] | None = None,
    allow_insecure_local: bool = False,
) -> str:
    """Validate that a remote URL uses HTTPS and does not target restricted IPs."""
    raw = (url or "").strip()
    if not raw or _has_control_chars(raw):
        raise UserInputError(
            "Remote source URL is required and must not contain control characters."
        )
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if not allow_insecure_local and scheme != "https":
        raise UserInputError(f"Remote source URL must use HTTPS: {raw}")
    if scheme not in {"http", "https"}:
        raise UserInputError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise UserInputError("Remote URLs must not contain embedded credentials.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise UserInputError("Remote URL must specify a hostname.")
    if allowed_hosts is not None:
        normalized_allowed = {h.lower().rstrip(".") for h in allowed_hosts}
        if host not in normalized_allowed:
            raise UserInputError(f"Host '{host}' is not allowed for this source type.")

    if not allow_insecure_local and (
        host in {"localhost", "localhost.localdomain"} or host.endswith(".local")
    ):
        raise UserInputError(f"Remote URL host '{host}' is not permitted.")

    # Direct IP literal check first.
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if _is_disallowed_ip(host, allow_private_lan=allow_insecure_local):
            reason = (
                "link-local or reserved"
                if allow_insecure_local
                else "private, loopback, or restricted"
            )
            raise UserInputError(
                f"Remote URL IP address '{host}' is not permitted ({reason})."
            )
        return raw

    # Resolve hostname to guard against DNS rebinding to restricted networks
    # (including link-local cloud metadata IPs even in allow_insecure_local mode).
    default_port = 443 if scheme == "https" else 80
    try:
        addr_infos = socket.getaddrinfo(
            host, parsed.port or default_port, type=socket.SOCK_STREAM
        )
    except OSError:
        # Let the HTTP client report network/DNS resolution errors cleanly.
        return raw

    for info in addr_infos:
        sockaddr = info[4]
        if sockaddr and _is_disallowed_ip(
            str(sockaddr[0]), allow_private_lan=allow_insecure_local
        ):
            raise UserInputError(
                f"Remote URL host '{host}' resolves to a restricted network address."
            )
    return raw


async def validate_remote_url_async(
    url: str,
    *,
    allowed_hosts: set[str] | frozenset[str] | None = None,
    allow_insecure_local: bool = False,
) -> str:
    """Validate a remote URL off the asyncio event loop so DNS lookups do not block."""
    return await run_in_thread(
        validate_remote_url,
        url,
        allowed_hosts=allowed_hosts,
        allow_insecure_local=allow_insecure_local,
    )


def compute_sha256(path: Path) -> str:
    """Return the lowercase SHA-256 hex digest for ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(path: Path, expected: str) -> str:
    """Verify ``path`` against ``expected`` SHA-256 hex digest and return it."""
    normalized = expected.strip().lower()
    if normalized.startswith("sha256:"):
        normalized = normalized[len("sha256:") :]
    if not _SHA256_RE.match(normalized):
        raise UserInputError(f"Invalid SHA-256 checksum format: '{expected}'.")
    actual = compute_sha256(path)
    if actual != normalized:
        raise UserInputError(
            f"SHA-256 checksum mismatch (expected {normalized[:12]}..., got {actual[:12]}...)."
        )
    return actual


_STAGE_RANK: dict[str, tuple[int, str]] = {
    "dev": (0, "dev"),
    "a": (1, "a"),
    "alpha": (1, "a"),
    "b": (2, "b"),
    "beta": (2, "b"),
    "c": (3, "rc"),
    "rc": (3, "rc"),
    "pre": (3, "rc"),
    "preview": (3, "rc"),
    "post": (6, "post"),
    "r": (6, "post"),
    "rev": (6, "post"),
}


def _parse_version_key(raw: str) -> tuple[tuple[int, int, str], ...] | None:
    cleaned = (raw or "").strip().lstrip("vV")
    if not cleaned or cleaned.upper() == "N/A":
        return None
    # Split off build metadata (+...)
    cleaned = cleaned.split("+", 1)[0]
    tokens = _VERSION_PART_RE.findall(cleaned)
    # Require a leading numeric segment so branch names like 'main' or 'dev' are
    # treated as incomparable strings rather than ordered versions.
    if not tokens or not tokens[0].isdigit():
        return None
    key: list[tuple[int, int, str]] = []
    for token in tokens:
        if token.isdigit():
            key.append((5, int(token), ""))
        else:
            lower = token.lower()
            if lower in _STAGE_RANK:
                rank, canonical = _STAGE_RANK[lower]
                key.append((rank, 0, canonical))
            else:
                # Unknown pre-release tags sort after rc and before final release.
                key.append((4, 0, lower))
    return tuple(key)


def _parse_pep440(raw: str) -> Version | None:
    """Parse ``raw`` as a PEP 440 :class:`Version`, ignoring ``+`` build metadata."""
    cleaned = (raw or "").strip()
    if not cleaned or cleaned.upper() == "N/A":
        return None
    # Ignore SemVer/PEP 440 build/local metadata (+...) for precedence comparisons.
    cleaned = cleaned.split("+", 1)[0].strip()
    if not cleaned:
        return None
    try:
        return Version(cleaned)
    except InvalidVersion:
        return None


def compare_versions(left: str | None, right: str | None) -> int | None:
    """Compare two version strings; returns -1, 0, 1, or None if incomparable.

    Uses :class:`packaging.version.Version` (PEP 440) when both inputs parse
    cleanly, ignoring ``+`` build/local metadata so SemVer build suffixes do not
    trigger spurious upgrades. Falls back to a tokenized numeric/stage comparator
    for non-PEP-440 third-party versions; non-numeric Git refs return ``None``.
    """
    if not left or not right:
        return None
    left_ver = _parse_pep440(left)
    right_ver = _parse_pep440(right)
    if left_ver is not None and right_ver is not None:
        if left_ver < right_ver:
            return -1
        if left_ver > right_ver:
            return 1
        return 0
    left_key = _parse_version_key(left)
    right_key = _parse_version_key(right)
    if left_key is None or right_key is None:
        return None
    # Pad trailing numeric zeros so 1.2 == 1.2.0 and final releases sort after prereleases.
    max_len = max(len(left_key), len(right_key))
    padded_left = list(left_key) + [(5, 0, "")] * (max_len - len(left_key))
    padded_right = list(right_key) + [(5, 0, "")] * (max_len - len(right_key))
    if padded_left < padded_right:
        return -1
    if padded_left > padded_right:
        return 1
    return 0


def is_version_compatible(
    current_bsm_version: str, min_bsm_version: str | None
) -> bool:
    """Return True when ``current_bsm_version`` satisfies ``min_bsm_version``."""
    if not min_bsm_version or not min_bsm_version.strip():
        return True
    cmp_result = compare_versions(current_bsm_version, min_bsm_version)
    if cmp_result is None:
        return True
    return cmp_result >= 0


def is_update_available(
    installed_version: str | None,
    available_version: str | None,
    *,
    installed_ref: str | None = None,
    available_ref: str | None = None,
) -> bool:
    """Return True when the catalog entry represents a newer version or ref."""
    if available_version:
        cmp_result = compare_versions(installed_version, available_version)
        if cmp_result is not None:
            if cmp_result < 0:
                return True
            if cmp_result > 0:
                return False
        elif (
            installed_version and installed_version.strip() != available_version.strip()
        ):
            return True
    if (
        installed_ref
        and available_ref
        and installed_ref.strip() != available_ref.strip()
    ):
        return True
    return False
