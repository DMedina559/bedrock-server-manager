"""SSRF-hardened, bounded HTTP client helpers for BSM Marketplace providers."""

from __future__ import annotations

import socket
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from multidict import CIMultiDictProxy

from ..error import NetworkError, UserInputError
from ..filesystem.operations import FileSizeLimitError
from .security import is_disallowed_ip, validate_remote_url_async

MAX_CATALOG_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_HTTP_REDIRECTS = 5
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _strip_authorization(headers: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in headers.items() if k.lower() != "authorization"}


class ValidatedResolver(AbstractResolver):
    """``aiohttp`` DNS resolver that rejects restricted IPs at connection time.

    Enforcing IP validation inside the connector's resolver eliminates the DNS
    rebinding TOCTOU gap between pre-flight URL validation and ``aiohttp``'s
    socket connection.
    """

    def __init__(
        self,
        *,
        allowed_hosts: set[str] | frozenset[str] | None = None,
        allow_insecure_local: bool = False,
        delegate: AbstractResolver | None = None,
    ) -> None:
        self._allowed_hosts = (
            frozenset(h.lower().rstrip(".") for h in allowed_hosts)
            if allowed_hosts is not None
            else None
        )
        self._allow_insecure_local = allow_insecure_local
        self._delegate = delegate or aiohttp.DefaultResolver()

    async def resolve(
        self,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_UNSPEC,
    ) -> list[ResolveResult]:
        normalized_host = host.lower().rstrip(".")
        if (
            self._allowed_hosts is not None
            and normalized_host not in self._allowed_hosts
        ):
            raise UserInputError(
                f"Remote URL host '{host}' is not in the allowed host list."
            )
        results: list[ResolveResult] = list(
            await self._delegate.resolve(host, port, family)
        )
        for entry in results:
            ip_str = str(entry.get("host", ""))
            if is_disallowed_ip(ip_str, allow_private_lan=self._allow_insecure_local):
                raise UserInputError(
                    f"Remote URL host '{host}' resolves to a restricted network address."
                )
        return results

    async def close(self) -> None:
        await self._delegate.close()


def create_validated_session(
    *,
    timeout: aiohttp.ClientTimeout,
    allowed_hosts: set[str] | frozenset[str] | None = None,
    allow_insecure_local: bool = False,
    **session_kwargs: Any,
) -> aiohttp.ClientSession:
    """Create an ``aiohttp.ClientSession`` backed by :class:`ValidatedResolver`."""
    connector = aiohttp.TCPConnector(
        resolver=ValidatedResolver(
            allowed_hosts=allowed_hosts,
            allow_insecure_local=allow_insecure_local,
        ),
        use_dns_cache=False,
    )
    return aiohttp.ClientSession(
        timeout=timeout,
        connector=connector,
        **session_kwargs,
    )


@asynccontextmanager
async def open_validated_get(
    session: aiohttp.ClientSession,
    url: str,
    *,
    headers: dict[str, str],
    allowed_hosts: set[str] | frozenset[str] | None = None,
    allow_insecure_local: bool = False,
    auth_allowed_check: Callable[[str], bool] | None = None,
    max_redirects: int = MAX_HTTP_REDIRECTS,
) -> AsyncIterator[aiohttp.ClientResponse]:
    """Perform an HTTP GET with per-hop SSRF validation and redirect credential stripping."""
    current_url = url
    current_headers = dict(headers)
    initial_scheme = urlparse(url).scheme.lower()

    for hop in range(max_redirects + 1):
        validated_url = await validate_remote_url_async(
            current_url,
            allowed_hosts=allowed_hosts,
            allow_insecure_local=allow_insecure_local,
        )
        if auth_allowed_check is not None and not auth_allowed_check(validated_url):
            current_headers = _strip_authorization(current_headers)

        try:
            resp = await session.get(
                validated_url, headers=current_headers, allow_redirects=False
            )
        except (aiohttp.ClientError, TimeoutError) as error:
            raise NetworkError(
                f"Marketplace HTTP request failed ({type(error).__name__})."
            ) from error

        if resp.status in _REDIRECT_STATUSES:
            location = resp.headers.get("Location")
            resp.release()
            if not location:
                raise UserInputError(
                    "Remote redirect response missing Location header."
                )
            if hop >= max_redirects:
                raise UserInputError(
                    f"Remote request exceeded maximum of {max_redirects} redirects."
                )
            next_url = urljoin(validated_url, location)
            next_scheme = urlparse(next_url).scheme.lower()
            if (
                not allow_insecure_local
                and initial_scheme == "https"
                and next_scheme != "https"
            ):
                raise UserInputError(
                    "Remote HTTPS request attempted an insecure HTTP redirect."
                )
            # Always strip Authorization when following redirects to avoid leaking
            # PATs/Bearer tokens to blob storage or alternate origins.
            current_headers = _strip_authorization(current_headers)
            current_url = next_url
            continue

        try:
            yield resp
            return
        finally:
            resp.release()

    raise UserInputError(
        f"Remote request exceeded maximum of {max_redirects} redirects."
    )


async def read_bounded_bytes(
    resp: aiohttp.ClientResponse,
    *,
    max_bytes: int = MAX_CATALOG_RESPONSE_BYTES,
) -> bytes:
    """Read an HTTP response body into memory with a strict byte ceiling."""
    chunks: list[bytes] = []
    total = 0
    try:
        async for chunk in resp.content.iter_chunked(64 * 1024):
            total += len(chunk)
            if total > max_bytes:
                raise FileSizeLimitError(
                    f"Remote response exceeds maximum allowed size of {max_bytes} bytes."
                )
            chunks.append(chunk)
    except (aiohttp.ClientError, TimeoutError) as error:
        raise NetworkError(
            f"Marketplace HTTP stream failed ({type(error).__name__})."
        ) from error
    return b"".join(chunks)


async def safe_get_bytes(
    session: aiohttp.ClientSession,
    url: str,
    *,
    headers: dict[str, str],
    allowed_hosts: set[str] | frozenset[str] | None = None,
    allow_insecure_local: bool = False,
    auth_allowed_check: Callable[[str], bool] | None = None,
    max_bytes: int = MAX_CATALOG_RESPONSE_BYTES,
) -> tuple[int, bytes, CIMultiDictProxy[str]]:
    """Fetch a bounded HTTP response with per-hop SSRF validation."""
    async with open_validated_get(
        session,
        url,
        headers=headers,
        allowed_hosts=allowed_hosts,
        allow_insecure_local=allow_insecure_local,
        auth_allowed_check=auth_allowed_check,
    ) as resp:
        if resp.status == 304:
            return 304, b"", resp.headers
        body = await read_bounded_bytes(resp, max_bytes=max_bytes)
        return resp.status, body, resp.headers


async def safe_download_to_file(
    session: aiohttp.ClientSession,
    url: str,
    target: Path,
    *,
    headers: dict[str, str],
    allowed_hosts: set[str] | frozenset[str] | None = None,
    allow_insecure_local: bool = False,
    auth_allowed_check: Callable[[str], bool] | None = None,
    max_bytes: int | None = None,
    error_prefix: str = "Artifact download",
) -> None:
    """Stream a validated HTTP response to ``target`` enforcing ``max_bytes``."""
    async with open_validated_get(
        session,
        url,
        headers=headers,
        allowed_hosts=allowed_hosts,
        allow_insecure_local=allow_insecure_local,
        auth_allowed_check=auth_allowed_check,
    ) as resp:
        if resp.status in {401, 403}:
            raise UserInputError(
                f"{error_prefix} denied ({resp.status}). Check your source token."
            )
        if resp.status >= 400:
            raise UserInputError(f"{error_prefix} failed with HTTP {resp.status}.")
        total = 0
        try:
            with target.open("wb") as out:
                async for chunk in resp.content.iter_chunked(64 * 1024):
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise FileSizeLimitError(
                            f"Downloaded artifact exceeds maximum allowed size of {max_bytes} bytes."
                        )
                    out.write(chunk)
        except BaseException:
            target.unlink(missing_ok=True)
            if isinstance(
                # Re-wrap aiohttp transport/timeout failures cleanly.
                # Non-aiohttp exceptions propagate unchanged.
                (exc := _current_exception()),
                (aiohttp.ClientError, TimeoutError),
            ):
                raise NetworkError(
                    f"{error_prefix} interrupted ({type(exc).__name__})."
                ) from exc
            raise


def _current_exception() -> BaseException | None:

    return sys.exc_info()[1]
