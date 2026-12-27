"""Pre-spawn TCP port availability checks for NetherNet signaling listeners."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import platform
import socket
import time
from collections.abc import Mapping
from typing import Any

from ...error import ServerStartError
from ...foundation.concurrency import run_in_thread

DEFAULT_SERVER_PORT = 19132
NETHERNET_PORT_POLL_INTERVAL_SECONDS = 0.25

_ADDR_IN_USE_ERRNOS: frozenset[int] = frozenset(
    code
    for code in (
        getattr(errno, "EADDRINUSE", None),
        getattr(errno, "WSAEADDRINUSE", None),
        10048,
    )
    if code is not None
)

_IPV6_UNSUPPORTED_ERRNOS: frozenset[int] = frozenset(
    code
    for code in (
        getattr(errno, "EAFNOSUPPORT", None),
        getattr(errno, "EPROTONOSUPPORT", None),
        getattr(errno, "EADDRNOTAVAIL", None),
        getattr(errno, "WSAEAFNOSUPPORT", None),
        getattr(errno, "WSAEPROTONOSUPPORT", None),
    )
    if code is not None
)


def _is_addr_in_use(error: OSError) -> bool:
    return error.errno in _ADDR_IN_USE_ERRNOS


def _is_ipv6_unsupported(error: OSError) -> bool:
    return error.errno in _IPV6_UNSUPPORTED_ERRNOS


def resolve_nethernet_tcp_port(properties: Mapping[str, str]) -> int | None:
    """Return the configured NetherNet TCP signaling port, or ``None`` if not applicable.

    Returns ``None`` when ``transport`` is explicitly ``raknet`` or when
    ``server-port`` cannot be parsed as a valid port in ``1..65535``. When
    ``transport`` is ``nethernet`` or omitted, defaults to ``19132`` if
    ``server-port`` is absent or empty.

    :param properties: Parsed key/value pairs from ``server.properties``.
    :returns: TCP signaling port number to probe, or ``None`` to skip probing.
    """
    transport = properties.get("transport", "").strip().lower()
    if transport == "raknet":
        return None

    raw_port = properties.get("server-port", "").strip()
    if not raw_port:
        return DEFAULT_SERVER_PORT
    try:
        port = int(raw_port)
    except ValueError:
        return None
    if not 1 <= port <= 65535:
        return None
    return port


def probe_tcp_port_bindable(port: int) -> None:
    """Verify that a TCP wildcard listener can bind to ``port`` without ``SO_REUSEADDR``.

    Matches Bedrock Dedicated Server's NetherNet HTTP signaling bind semantics by
    intentionally omitting ``SO_REUSEADDR`` so lingering ``TIME_WAIT`` or
    ``FIN_WAIT_2`` sockets fail with ``EADDRINUSE``. The probe socket is bound
    and closed immediately without calling ``listen()`` so it does not create
    new ``TIME_WAIT`` entries.

    :param port: TCP port number in ``1..65535``.
    :raises OSError: If the port cannot currently be bound.
    """
    if platform.system() == "Windows":
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock4:
            sock4.bind(("0.0.0.0", port))
        if socket.has_ipv6:
            try:
                with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock6:
                    with contextlib.suppress(OSError):
                        sock6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    sock6.bind(("::", port))
            except OSError as error:
                if not _is_ipv6_unsupported(error):
                    raise
        return

    if socket.has_ipv6:
        dual_stack = False
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock6:
                try:
                    sock6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                    dual_stack = True
                except OSError:
                    dual_stack = False
                sock6.bind(("::", port))
            if dual_stack:
                return
        except OSError as error:
            if not _is_ipv6_unsupported(error):
                raise

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock4:
        sock4.bind(("0.0.0.0", port))


async def wait_for_tcp_port_bindable(
    port: int,
    *,
    timeout: float,
    poll_interval: float = NETHERNET_PORT_POLL_INTERVAL_SECONDS,
    logger: logging.Logger | logging.LoggerAdapter[Any] | None = None,
) -> float:
    """Wait until ``port`` can be bound over TCP without ``SO_REUSEADDR``.

    Retries only on address-in-use errors until ``timeout`` seconds elapse;
    non-transient bind errors (such as permission errors) fail immediately. A
    non-positive ``timeout`` disables waiting and returns ``0.0``.

    :param port: TCP signaling port to check.
    :param timeout: Maximum wait duration in seconds; ``<= 0`` skips the check.
    :param poll_interval: Delay in seconds between bind retries.
    :param logger: Optional logger for wait progress messages.
    :returns: Elapsed wait time in seconds.
    :raises ServerStartError: If the port cannot be bound before ``timeout`` expires.
    """
    if timeout <= 0:
        return 0.0

    started = time.monotonic()
    deadline = started + timeout
    waited = False

    while True:
        try:
            await run_in_thread(probe_tcp_port_bindable, port)
            elapsed = time.monotonic() - started
            if waited and logger is not None:
                logger.info(
                    "NetherNet TCP signaling port %d became bindable after %.2fs.",
                    port,
                    elapsed,
                )
            return elapsed
        except OSError as error:
            if not _is_addr_in_use(error):
                raise ServerStartError(
                    f"Cannot bind NetherNet TCP signaling port {port}: {error}"
                ) from error
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ServerStartError(
                    f"Timed out after {timeout:g}s waiting for NetherNet TCP signaling "
                    f"port {port} to become bindable ({error}). Another process or "
                    "lingering socket may still hold the port."
                ) from error
            if not waited:
                waited = True
                if logger is not None:
                    logger.info(
                        "NetherNet TCP signaling port %d is in use; waiting up to %.1fs "
                        "for it to become bindable.",
                        port,
                        timeout,
                    )
            await asyncio.sleep(min(poll_interval, remaining))
