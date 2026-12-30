"""Bedrock server identity key (``keys/server_identity_key.pem``) component."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Optional

import aiofiles
import aiofiles.ospath
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from ...error import (
    AppFileNotFoundError,
    FileOperationError,
    SendCommandError,
    ServerNotRunningError,
    UserInputError,
)
from ...foundation.concurrency import run_in_thread

if TYPE_CHECKING:
    from ..server_instance import BedrockServer

IdentityReadiness = Literal["unconfigured", "configured", "invalid"]

_REQUIRED_CURVE = ec.SECP384R1
_REQUIRED_CURVE_NAME = "secp384r1"


@dataclass(frozen=True)
class ParsedIdentityKey:
    """Validated metadata extracted from a Bedrock server identity PEM file."""

    fingerprint: str
    curve: str


@dataclass(frozen=True)
class ServerIdentityStatus:
    """Non-secret status snapshot for one server's ``keys/server_identity_key.pem``."""

    server_name: str
    readiness: IdentityReadiness
    configured: bool
    server_running: bool
    fingerprint: Optional[str] = None
    curve: Optional[str] = None
    updated_at: Optional[datetime] = None
    error: Optional[str] = None


def generate_identity_pem() -> bytes:
    """Generate an unencrypted P-384 (``secp384r1``) EC private-key PEM.

    Uses ``TraditionalOpenSSL`` (SEC1) formatting to match
    ``openssl ecparam -name secp384r1 -genkey -noout``.
    """
    key = ec.generate_private_key(_REQUIRED_CURVE())
    return bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )


def parse_identity_pem(pem_bytes: bytes) -> ParsedIdentityKey:
    """Validate an unencrypted P-384 (``secp384r1``) EC private key PEM.

    :param pem_bytes: Raw UTF-8/ASCII PEM bytes.
    :returns: Non-secret public-key SPKI fingerprint and curve identifier.
    :raises UserInputError: If the PEM is encrypted, malformed, or not P-384 EC.
    """
    if not pem_bytes or not pem_bytes.strip():
        raise UserInputError("Server identity PEM content cannot be empty.")
    try:
        key = serialization.load_pem_private_key(pem_bytes, password=None)
    except TypeError as exc:
        raise UserInputError(
            "Server identity PEM must not be encrypted with a passphrase."
        ) from exc
    except ValueError as exc:
        raise UserInputError(f"Invalid server identity PEM private key: {exc}") from exc

    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise UserInputError(
            "Server identity key must be an elliptic curve (P-384 / secp384r1) private key."
        )
    if not isinstance(key.curve, _REQUIRED_CURVE):
        raise UserInputError(
            f"Server identity key must use curve '{_REQUIRED_CURVE_NAME}', "
            f"got '{key.curve.name}'."
        )

    pub_der = key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    digest = hashlib.sha256(pub_der).hexdigest()
    return ParsedIdentityKey(
        fingerprint=f"sha256:{digest}",
        curve=_REQUIRED_CURVE_NAME,
    )


def _restrict_key_permissions(keys_dir: Path, key_path: Path) -> None:
    """Apply restrictive POSIX permissions (0700 dir, 0600 key) when supported."""
    if os.name == "nt":
        return
    try:
        if keys_dir.is_dir():
            os.chmod(keys_dir, stat.S_IRWXU)
        if key_path.is_file():
            os.chmod(key_path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def _write_pem_atomic(keys_dir: Path, key_path: Path, pem_bytes: bytes) -> None:
    """Atomically write ``server_identity_key.pem`` with private permissions."""
    keys_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = keys_dir / f".{key_path.name}.tmp.{os.getpid()}"
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        mode = 0o600 if os.name != "nt" else 0o666
        fd = os.open(tmp_path, flags, mode)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(pem_bytes)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        os.replace(tmp_path, key_path)
        _restrict_key_permissions(keys_dir, key_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


class ServerIdentity:
    """Manage ``keys/server_identity_key.pem`` for one Bedrock server."""

    def __init__(self, server: "BedrockServer") -> None:
        self.server = server
        self.logger = logging.LoggerAdapter(
            logging.getLogger(__name__), {"server_name": server.server_name}
        )

    async def get_status(self) -> ServerIdentityStatus:
        """Return non-secret status metadata for ``keys/server_identity_key.pem``."""
        key_path = Path(self.server.paths.server_identity_key_path)
        running = await self.server.is_running()
        if not await aiofiles.ospath.isfile(str(key_path)):
            return ServerIdentityStatus(
                server_name=self.server.server_name,
                readiness="unconfigured",
                configured=False,
                server_running=running,
            )

        try:
            stat_result = await run_in_thread(os.stat, key_path)
            updated_at = datetime.fromtimestamp(stat_result.st_mtime, tz=timezone.utc)
            async with aiofiles.open(key_path, "rb") as handle:
                pem_bytes = await handle.read()
        except OSError as exc:
            return ServerIdentityStatus(
                server_name=self.server.server_name,
                readiness="invalid",
                configured=False,
                server_running=running,
                error=f"Failed to read server identity key: {exc}",
            )

        try:
            parsed = parse_identity_pem(pem_bytes)
        except UserInputError as exc:
            return ServerIdentityStatus(
                server_name=self.server.server_name,
                readiness="invalid",
                configured=False,
                server_running=running,
                updated_at=updated_at,
                error=str(exc),
            )

        return ServerIdentityStatus(
            server_name=self.server.server_name,
            readiness="configured",
            configured=True,
            server_running=running,
            fingerprint=parsed.fingerprint,
            curve=parsed.curve,
            updated_at=updated_at,
        )

    async def generate_identity(
        self, *, overwrite: bool = False
    ) -> tuple[ServerIdentityStatus, bool]:
        """Generate and atomically install an unencrypted P-384 identity PEM key.

        When ``overwrite`` is ``False`` and a valid saved key already exists,
        keeps the existing key unchanged.

        :param overwrite: Replace an existing saved key when ``True``.
        :returns: Tuple of ``(status, restart_required)``.
        """
        key_path = Path(self.server.paths.server_identity_key_path)
        keys_dir = Path(self.server.paths.server_keys_dir)
        async with self.server.operation_lock:
            async with self.server.get_file_lock(str(key_path)):
                if not overwrite:
                    existing = await self.get_status()
                    if existing.configured:
                        return existing, False
                pem_bytes = await run_in_thread(generate_identity_pem)
                try:
                    await run_in_thread(
                        _write_pem_atomic, keys_dir, key_path, pem_bytes
                    )
                except OSError as exc:
                    raise FileOperationError(
                        f"Failed to write server identity key '{key_path}': {exc}"
                    ) from exc
            status = await self.get_status()
            return status, status.server_running

    async def save_running_identity(
        self, *, wait_timeout: float = 5.0
    ) -> ServerIdentityStatus:
        """Persist the running server's generated identity via ``serveridentity save``.

        :param wait_timeout: Seconds to wait for Bedrock to write ``server_identity_key.pem``.
        :returns: Updated non-secret server identity status.
        :raises ServerNotRunningError: If the server is not currently running.
        :raises FileOperationError: If Bedrock does not produce a valid PEM within ``wait_timeout``.
        """
        key_path = Path(self.server.paths.server_identity_key_path)
        keys_dir = Path(self.server.paths.server_keys_dir)
        async with self.server.operation_lock:
            if not await self.server.is_running():
                raise ServerNotRunningError(
                    f"Server '{self.server.server_name}' must be running to save its "
                    "generated identity key with 'serveridentity save'."
                )
            prior_mtime = (
                (await run_in_thread(os.stat, key_path)).st_mtime_ns
                if await aiofiles.ospath.isfile(str(key_path))
                else None
            )
            await self.server.send_command("serveridentity save")

            loop = asyncio.get_running_loop()
            deadline = loop.time() + max(wait_timeout, 0.1)
            last_status = await self.get_status()
            while loop.time() < deadline:
                if await aiofiles.ospath.isfile(str(key_path)):
                    current_mtime = (await run_in_thread(os.stat, key_path)).st_mtime_ns
                    if prior_mtime is None or current_mtime != prior_mtime:
                        last_status = await self.get_status()
                        if last_status.configured:
                            await run_in_thread(
                                _restrict_key_permissions, keys_dir, key_path
                            )
                            return last_status
                await asyncio.sleep(0.1)

            last_status = await self.get_status()
            if last_status.configured:
                await run_in_thread(_restrict_key_permissions, keys_dir, key_path)
                return last_status
            detail = f" ({last_status.error})" if last_status.error else ""
            raise FileOperationError(
                f"Bedrock did not write a valid 'keys/server_identity_key.pem' after "
                f"'serveridentity save'{detail}."
            )

    async def import_pem(self, pem_content: str) -> tuple[ServerIdentityStatus, bool]:
        """Validate and atomically install an unencrypted P-384 PEM identity key.

        :param pem_content: Raw PEM private key text.
        :returns: Tuple of ``(status, restart_required)``.
        :raises UserInputError: If ``pem_content`` is not a valid unencrypted P-384 EC key.
        """
        normalized = pem_content.strip() + "\n"
        pem_bytes = normalized.encode("utf-8")
        parse_identity_pem(pem_bytes)

        key_path = Path(self.server.paths.server_identity_key_path)
        keys_dir = Path(self.server.paths.server_keys_dir)
        async with self.server.operation_lock:
            async with self.server.get_file_lock(str(key_path)):
                try:
                    await run_in_thread(
                        _write_pem_atomic, keys_dir, key_path, pem_bytes
                    )
                except OSError as exc:
                    raise FileOperationError(
                        f"Failed to write server identity key '{key_path}': {exc}"
                    ) from exc
            status = await self.get_status()
            return status, status.server_running

    async def export_pem(self) -> str:
        """Read and validate ``keys/server_identity_key.pem`` for authorized export.

        :returns: Validated PEM text.
        :raises AppFileNotFoundError: If no saved identity key exists.
        :raises UserInputError: If the saved PEM file is invalid.
        """
        key_path = Path(self.server.paths.server_identity_key_path)
        if not await aiofiles.ospath.isfile(str(key_path)):
            raise AppFileNotFoundError(str(key_path), "Server identity key")
        try:
            async with aiofiles.open(key_path, "rb") as handle:
                pem_bytes = await handle.read()
        except OSError as exc:
            raise FileOperationError(
                f"Failed to read server identity key '{key_path}': {exc}"
            ) from exc
        parse_identity_pem(pem_bytes)
        return pem_bytes.decode("utf-8")

    async def delete_identity(
        self, *, wait_timeout: float = 3.0
    ) -> tuple[bool, bool, ServerIdentityStatus]:
        """Delete ``keys/server_identity_key.pem`` using BDS when running.

        Deleting the saved file does not change a running server's active identity
        until the server is restarted.

        :returns: Tuple of ``(deleted, restart_required, updated_status)``.
        """
        key_path = Path(self.server.paths.server_identity_key_path)
        async with self.server.operation_lock:
            async with self.server.get_file_lock(str(key_path)):
                existed = await aiofiles.ospath.isfile(str(key_path))
                running = await self.server.is_running()
                if not existed:
                    status = await self.get_status()
                    return False, False, status

                if running:
                    try:
                        await self.server.send_command("serveridentity delete")
                        loop = asyncio.get_running_loop()
                        deadline = loop.time() + max(wait_timeout, 0.1)
                        while loop.time() < deadline:
                            if not await aiofiles.ospath.isfile(str(key_path)):
                                break
                            await asyncio.sleep(0.1)
                    except (SendCommandError, ServerNotRunningError) as exc:
                        self.logger.warning(
                            "Could not send 'serveridentity delete' to '%s' (%s); removing file directly.",
                            self.server.server_name,
                            exc,
                        )

                if await aiofiles.ospath.isfile(str(key_path)):
                    try:
                        await run_in_thread(key_path.unlink, missing_ok=True)
                    except OSError as exc:
                        raise FileOperationError(
                            f"Failed to delete server identity key '{key_path}': {exc}"
                        ) from exc

                status = await self.get_status()
                return True, status.server_running, status
