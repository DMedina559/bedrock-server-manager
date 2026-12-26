"""Validation, SSRF protection, integrity hashing, and version comparison helpers."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlparse

from ...error import UserInputError

_GITHUB_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_VERSION_PART_RE = re.compile(r"(\d+|[A-Za-z]+)")


def validate_local_directory(location: str) -> Path:
    """Validate and resolve a local filesystem plugin source directory."""
    raw = (location or "").strip()
    if not raw or "\x00" in raw:
        raise UserInputError("Local source path must be a non-empty directory path.")
    path = Path(raw).expanduser().resolve()
    if not path.exists():
        raise UserInputError(f"Local plugin source directory does not exist: {path}")
    if not path.is_dir():
        raise UserInputError(f"Local plugin source path is not a directory: {path}")
    return path


def validate_github_repo(location: str) -> str:
    """Normalize and validate a GitHub repository reference to ``owner/repo``."""
    raw = (location or "").strip()
    if not raw:
        raise UserInputError("GitHub source location is required (e.g. 'owner/repo').")

    if raw.startswith(("http://", "https://")):
        parsed = urlparse(raw)
        if parsed.scheme != "https":
            raise UserInputError("GitHub repository URLs must use HTTPS.")
        if parsed.hostname not in {"github.com", "www.github.com"}:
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


def _is_disallowed_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_remote_url(
    url: str,
    *,
    allowed_hosts: set[str] | frozenset[str] | None = None,
    allow_insecure_local: bool = False,
) -> str:
    """Validate that a remote URL uses HTTPS and does not target private/loopback IPs."""
    raw = (url or "").strip()
    parsed = urlparse(raw)
    if not allow_insecure_local and parsed.scheme != "https":
        raise UserInputError(f"Remote source URL must use HTTPS: {raw}")
    if parsed.scheme not in {"http", "https"}:
        raise UserInputError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise UserInputError("Remote URLs must not contain embedded credentials.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise UserInputError("Remote URL must specify a hostname.")
    if allowed_hosts is not None and host not in allowed_hosts:
        raise UserInputError(f"Host '{host}' is not allowed for this source type.")

    if allow_insecure_local:
        # Even in self-hosted/LAN opt-in mode, block link-local cloud metadata ranges.
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and (
            ip.is_link_local or ip.is_multicast or ip.is_unspecified
        ):
            raise UserInputError(
                f"Remote URL IP address '{host}' is not permitted (link-local or reserved)."
            )
        return raw

    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise UserInputError(f"Remote URL host '{host}' is not permitted.")

    # Direct IP literal check first.
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if _is_disallowed_ip(host):
            raise UserInputError(
                f"Remote URL IP address '{host}' is not permitted (private or loopback)."
            )
        return raw

    # Resolve hostname to guard against DNS rebinding to private networks.
    try:
        addr_infos = socket.getaddrinfo(
            host, parsed.port or 443, type=socket.SOCK_STREAM
        )
    except OSError:
        # Let the HTTP client report network/DNS resolution errors cleanly.
        return raw

    for info in addr_infos:
        sockaddr = info[4]
        if sockaddr and _is_disallowed_ip(str(sockaddr[0])):
            raise UserInputError(
                f"Remote URL host '{host}' resolves to a restricted network address."
            )
    return raw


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


def _parse_version_key(raw: str) -> tuple[tuple[int, int, str], ...] | None:
    cleaned = (raw or "").strip().lstrip("vV")
    if not cleaned or cleaned.upper() == "N/A":
        return None
    # Split off build metadata (+...)
    cleaned = cleaned.split("+", 1)[0]
    # Separate prerelease marker if present (-alpha, b1, rc1, etc.)
    tokens = _VERSION_PART_RE.findall(cleaned)
    if not tokens:
        return None
    key: list[tuple[int, int, str]] = []
    for token in tokens:
        if token.isdigit():
            key.append((1, int(token), ""))
        else:
            # Pre-release tags sort before numeric segments of equal prefix.
            key.append((0, 0, token.lower()))
    return tuple(key)


def compare_versions(left: str | None, right: str | None) -> int | None:
    """Compare two version strings; returns -1, 0, 1, or None if incomparable."""
    if not left or not right:
        return None
    left_key = _parse_version_key(left)
    right_key = _parse_version_key(right)
    if left_key is None or right_key is None:
        return None
    # Pad trailing numeric zeros so 1.2 == 1.2.0
    max_len = max(len(left_key), len(right_key))
    padded_left = list(left_key) + [(1, 0, "")] * (max_len - len(left_key))
    padded_right = list(right_key) + [(1, 0, "")] * (max_len - len(right_key))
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
