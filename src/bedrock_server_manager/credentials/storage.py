"""Low-level private credential storage primitives."""

import json
import os
import tempfile
import time
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
from typing import Any, Iterator

from ..error import ConfigurationError

CREDENTIALS_DIR_NAME = "credentials"
_INTERNAL_ROOT_FILES = frozenset(
    {
        ".jwt.key.lock",
        ".mfa.key.lock",
        ".backup.key.lock",
    }
)


def protect(path: Path, *, directory: bool = False) -> None:
    """Restrict a private path to the service identity and host administrators."""
    if path.is_symlink():
        raise ConfigurationError("Private storage must not be a symbolic link.")
    if os.name != "nt":
        path.chmod(0o700 if directory else 0o600)
        return
    import ntsecuritycon
    import win32api
    import win32con
    import win32security

    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32con.TOKEN_QUERY
    )
    try:
        owner = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()
    acl = win32security.ACL()
    flags = (
        (win32con.OBJECT_INHERIT_ACE | win32con.CONTAINER_INHERIT_ACE)
        if directory
        else 0
    )
    for sid in (
        owner,
        win32security.CreateWellKnownSid(
            win32security.WinBuiltinAdministratorsSid, None
        ),
        win32security.CreateWellKnownSid(win32security.WinLocalSystemSid, None),
    ):
        acl.AddAccessAllowedAceEx(
            win32security.ACL_REVISION, flags, ntsecuritycon.FILE_ALL_ACCESS, sid
        )
    win32security.SetNamedSecurityInfo(
        str(path),
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION
        | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None,
        None,
        acl,
        None,
    )


def private_directory(path: Path) -> Path:
    """Ensure a private directory exists with restricted permissions."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    protect(path, directory=True)
    return path


def fsync_directory(path: Path) -> None:
    """Fsync a directory on POSIX systems to make renames durable."""
    if os.name != "nt":
        folder = os.open(path, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)


def atomic_bytes(path: Path, data: bytes) -> None:
    """Durably replace a private credential file without following its symlink."""
    if path.is_symlink():
        raise ConfigurationError("Private storage must not be a symbolic link.")
    descriptor, name = tempfile.mkstemp(prefix=".bsm-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            protect(temporary)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        protect(path)
        fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_json(path: Path, value: Any) -> None:
    """Durably replace a private JSON document without following its symlink."""
    encoded = json.dumps(value, allow_nan=False).encode("utf-8")
    atomic_bytes(path, encoded)


@contextmanager
def locked_credential_file(
    lock_path: Path,
    *,
    busy_message: str = "Credential store is busy; retry startup.",
) -> Iterator[None]:
    """Serialize initial creation, rotation, or migration of a private key file across processes."""
    if lock_path.is_symlink():
        raise ConfigurationError("Private storage must not be a symbolic link.")
    fd = os.open(
        lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600
    )
    with os.fdopen(fd, "r+b") as stream:
        protect(lock_path)
        platform_lock: Any = (
            import_module("msvcrt") if os.name == "nt" else import_module("fcntl")
        )
        started = time.monotonic()
        while True:
            try:
                if os.name == "nt":
                    stream.seek(0)
                    platform_lock.locking(fd, platform_lock.LK_NBLCK, 1)
                else:
                    platform_lock.flock(
                        fd, platform_lock.LOCK_EX | platform_lock.LOCK_NB
                    )
                break
            except OSError:
                if time.monotonic() - started >= 5:
                    raise ConfigurationError(busy_message) from None
                time.sleep(0.05)
        try:
            if os.name == "nt" and lock_path.stat().st_size == 0:
                stream.seek(0)
                stream.write(b"0")
                stream.flush()
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                platform_lock.locking(fd, platform_lock.LK_UNLCK, 1)
            else:
                platform_lock.flock(fd, platform_lock.LOCK_UN)


def copy_credentials_tree(src: Path, dst: Path) -> list[tuple[Path, str]]:
    """Copy a credentials directory tree for application backups.

    Includes all regular files and subdirectories regardless of plugin or
    subdirectory naming (such as ``data``, ``logs``, or ``tmp_*``) while
    excluding symlinks, atomic-write temporary files (``.bsm-*``), and internal
    root lock files (``_INTERNAL_ROOT_FILES`` / ``.*.lock``).

    Recovery-critical files such as ``mfa.key.next`` (pending MFA rotation key
    needed to decrypt DB rows committed before promotion) and
    ``backup.key.legacy.*.bak`` (preserved legacy backup keyrings) are
    intentionally included so restored backups remain crash-consistent.
    """
    copied: list[tuple[Path, str]] = []
    if not src.exists() or not src.is_dir() or src.is_symlink():
        return copied

    def _raise_walk_error(error: OSError) -> None:
        raise error

    private_directory(dst)
    for root, dirs, files in os.walk(src, followlinks=False, onerror=_raise_walk_error):
        root_path = Path(root)
        dirs[:] = [d for d in dirs if not (root_path / d).is_symlink()]

        rel_root = root_path.relative_to(src)
        target_dir = dst / rel_root
        private_directory(target_dir)

        is_credentials_root = root_path == src
        for filename in files:
            if filename.startswith(".bsm-"):
                continue
            if is_credentials_root and (
                filename in _INTERNAL_ROOT_FILES
                or (filename.startswith(".") and filename.endswith(".lock"))
            ):
                continue
            src_file = root_path / filename
            if src_file.is_symlink() or not src_file.is_file():
                continue
            dst_file = target_dir / filename
            atomic_bytes(dst_file, src_file.read_bytes())
            rel_file = str(rel_root / filename).replace("\\", "/")
            copied.append((dst_file, rel_file))

    return copied
