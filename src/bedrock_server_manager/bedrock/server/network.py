"""Pre-spawn TCP port availability checks for NetherNet signaling listeners."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import inspect
import logging
import os
import platform
import socket
import time
import weakref
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import psutil

from ...error import ServerStartError
from ...foundation.concurrency import run_in_thread

DEFAULT_SERVER_PORT = 19132
NETHERNET_PORT_POLL_INTERVAL_SECONDS = 0.25
ACTIVE_LISTENER_GRACE_SECONDS = 2.0

_RUNTIME_PORT_CLAIMS: dict[int, dict[int, str]] = {}
_RUNTIME_UDP_CLAIMS: dict[int, dict[str, "UdpPortRange"]] = {}


@dataclass(frozen=True)
class UdpPortRange:
    """Parsed local and public UDP port range for NetherNet WebRTC gameplay."""

    local_start: int
    local_end: int
    public_start: int
    public_end: int

    def overlap_local(self, other: "UdpPortRange") -> tuple[int, int] | None:
        """Return the inclusive overlapping local port range, or ``None``."""
        start = max(self.local_start, other.local_start)
        end = min(self.local_end, other.local_end)
        if start <= end:
            return start, end
        return None

    def format_local(self) -> str:
        """Format the local port or inclusive range for display."""
        if self.local_start == self.local_end:
            return str(self.local_start)
        return f"{self.local_start}-{self.local_end}"


def _format_port_span(start: int, end: int) -> str:
    return str(start) if start == end else f"{start}-{end}"


def _parse_port_span(spec: str) -> tuple[int, int]:
    parts = spec.split("-")
    if len(parts) == 1:
        if not parts[0].isdigit():
            raise ValueError("Port must be an integer between 1 and 65535.")
        port = int(parts[0])
        if not 1 <= port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        return port, port
    if len(parts) == 2:
        if not (parts[0].isdigit() and parts[1].isdigit()):
            raise ValueError(
                "Port range endpoints must be integers between 1 and 65535."
            )
        start, end = int(parts[0]), int(parts[1])
        if not (1 <= start <= 65535 and 1 <= end <= 65535):
            raise ValueError("Port range endpoints must be between 1 and 65535.")
        if start > end:
            raise ValueError("Port range start must be less than or equal to end.")
        return start, end
    raise ValueError("Expected a port number or start-end range.")


def parse_server_udp_ports(raw_value: str) -> UdpPortRange:
    """Parse a non-empty ``server-udp-ports`` value into a :class:`UdpPortRange`.

    Supports single shared ports (``19489``), inclusive ranges (``19400-19500``),
    and ``public:local`` mappings (``29489:19489`` or ``21200-21300:19400-19500``).

    :param raw_value: Non-empty ``server-udp-ports`` property value.
    :returns: Parsed :class:`UdpPortRange`.
    :raises ValueError: If syntax, port bounds, or mapped range lengths are invalid.
    """
    cleaned = raw_value.strip()
    if not cleaned:
        raise ValueError("UDP port configuration cannot be empty.")
    if ":" in cleaned:
        sides = cleaned.split(":")
        if len(sides) != 2 or not sides[0] or not sides[1]:
            raise ValueError(
                "Use '<port>', '<start>-<end>', '<public>:<local>', "
                "or '<pub_start>-<pub_end>:<loc_start>-<loc_end>'."
            )
        pub_start, pub_end = _parse_port_span(sides[0])
        loc_start, loc_end = _parse_port_span(sides[1])
        if (pub_end - pub_start) != (loc_end - loc_start):
            raise ValueError(
                "Public and local port ranges must contain the same number of ports."
            )
        return UdpPortRange(
            local_start=loc_start,
            local_end=loc_end,
            public_start=pub_start,
            public_end=pub_end,
        )
    start, end = _parse_port_span(cleaned)
    return UdpPortRange(
        local_start=start,
        local_end=end,
        public_start=start,
        public_end=end,
    )


def resolve_nethernet_udp_ports(properties: Mapping[str, str]) -> UdpPortRange | None:
    """Return the configured NetherNet local/public UDP port range, or ``None``.

    Returns ``None`` when ``transport`` is explicitly ``raknet`` or when the
    configured ports cannot be parsed. When ``server-udp-ports`` is omitted or
    empty, defaults to a single shared UDP port matching ``server-port``.
    """
    transport = properties.get("transport", "").strip().lower()
    if transport == "raknet":
        return None
    raw_udp = properties.get("server-udp-ports", "").strip()
    if not raw_udp:
        tcp_port = resolve_nethernet_tcp_port(properties)
        if tcp_port is None:
            return None
        return UdpPortRange(
            local_start=tcp_port,
            local_end=tcp_port,
            public_start=tcp_port,
            public_end=tcp_port,
        )
    try:
        return parse_server_udp_ports(raw_udp)
    except ValueError:
        return None


def _claims_for_runtime(runtime_state: Any) -> dict[int, str]:
    key = id(runtime_state)
    claims = _RUNTIME_PORT_CLAIMS.get(key)
    if claims is None:
        claims = {}
        _RUNTIME_PORT_CLAIMS[key] = claims
        weakref.finalize(runtime_state, _RUNTIME_PORT_CLAIMS.pop, key, None)
    return claims


def _udp_claims_for_runtime(runtime_state: Any) -> dict[str, UdpPortRange]:
    key = id(runtime_state)
    claims = _RUNTIME_UDP_CLAIMS.get(key)
    if claims is None:
        claims = {}
        _RUNTIME_UDP_CLAIMS[key] = claims
        weakref.finalize(runtime_state, _RUNTIME_UDP_CLAIMS.pop, key, None)
    return claims


def check_sibling_udp_port_conflicts(
    server_name: str,
    udp_range: UdpPortRange,
    sibling_udp_ranges: Mapping[str, UdpPortRange],
) -> None:
    """Raise :class:`ServerStartError` if ``udp_range`` overlaps a running sibling server.

    Servers sharing a host require non-conflicting local UDP ports even when
    their ``server-ip`` values differ.
    """
    for other_name, other_range in sibling_udp_ranges.items():
        if other_name == server_name:
            continue
        overlap = udp_range.overlap_local(other_range)
        if overlap is not None:
            span = _format_port_span(*overlap)
            raise ServerStartError(
                f"NetherNet UDP port(s) {span} conflict with running server "
                f"'{other_name}' (local UDP range {other_range.format_local()}). "
                "Servers sharing a host must use nonconflicting server-udp-ports."
            )


@contextlib.contextmanager
def claim_nethernet_udp_ports(
    runtime_state: Any, udp_range: UdpPortRange, server_name: str
) -> Iterator[None]:
    """Claim local UDP ports in-process during startup to prevent sibling races."""
    claims = _udp_claims_for_runtime(runtime_state)
    for other_name, other_range in claims.items():
        if other_name == server_name:
            continue
        overlap = udp_range.overlap_local(other_range)
        if overlap is not None:
            span = _format_port_span(*overlap)
            raise ServerStartError(
                f"NetherNet UDP port(s) {span} are already being started by "
                f"server '{other_name}' (local UDP range {other_range.format_local()})."
            )
    claims[server_name] = udp_range
    try:
        yield
    finally:
        if claims.get(server_name) == udp_range:
            del claims[server_name]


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


@dataclass(frozen=True)
class PortConflict:
    """Classification of why a NetherNet TCP signaling port could not be bound."""

    kind: Literal["active_listener", "lingering"]
    pid: int | None = None
    process_name: str | None = None
    bsm_server_name: str | None = None
    owned_by_bsm_process: bool = False
    socket_states: tuple[str, ...] = ()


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


@contextlib.contextmanager
def claim_nethernet_port(
    runtime_state: Any, port: int, server_name: str
) -> Iterator[None]:
    """Claim ``port`` in-process during startup so sibling servers cannot race on it.

    Claims are scoped to ``runtime_state`` so independent runtimes (including
    isolated test fixtures) never interfere with one another.

    :param runtime_state: Application :class:`RuntimeState` instance.
    :param port: TCP signaling port being claimed.
    :param server_name: Name of the server claiming the port.
    :raises ServerStartError: If another server in the same runtime already holds the claim.
    """
    claims = _claims_for_runtime(runtime_state)
    existing = claims.get(port)
    if existing is not None and existing != server_name:
        raise ServerStartError(
            f"NetherNet TCP signaling port {port} is already being started by "
            f"server '{existing}'."
        )
    claims[port] = server_name
    try:
        yield
    finally:
        if claims.get(port) == server_name:
            del claims[port]


def _bind_tcp_wildcard(port: int, *, reuse_addr: bool) -> None:
    if platform.system() == "Windows":
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock4:
            if reuse_addr:
                sock4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock4.bind(("0.0.0.0", port))
        if socket.has_ipv6:
            try:
                with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock6:
                    if reuse_addr:
                        sock6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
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
                if reuse_addr:
                    sock6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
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
        if reuse_addr:
            sock4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock4.bind(("0.0.0.0", port))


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
    _bind_tcp_wildcard(port, reuse_addr=False)


def _lookup_process_name(pid: int | None) -> str | None:
    if pid is None:
        return None
    try:
        return str(psutil.Process(pid).name())
    except (psutil.Error, OSError):
        return None


_BSM_HELD_SOCKET_STATES: frozenset[str] = frozenset(
    {
        psutil.CONN_ESTABLISHED,
        psutil.CONN_CLOSE_WAIT,
    }
)


def inspect_tcp_port_conflict(
    port: int,
    *,
    bsm_server_pids: Mapping[int, str] | None = None,
) -> PortConflict:
    """Classify an ``EADDRINUSE`` conflict on ``port`` as an active listener or lingering socket.

    Uses ``psutil.net_connections(kind="tcp")`` when permissions allow, falling
    back on POSIX to a secondary ``SO_REUSEADDR`` probe so unprivileged
    processes can still distinguish an active ``LISTEN`` socket from
    ``TIME_WAIT`` sockets. Active ``ESTABLISHED`` or ``CLOSE_WAIT`` sockets held
    by BSM's own process (for example, a plugin holding an accepted connection
    during startup) are also classified as active in-process conflicts so
    startup fails fast instead of deadlocking for the full ``TIME_WAIT`` budget.

    :param port: TCP port number that failed the strict bind probe.
    :param bsm_server_pids: Optional mapping of running BSM server PIDs to server names.
    :returns: :class:`PortConflict` describing the observed conflict.
    """
    states: set[str] = set()
    listener_pid: int | None = None
    found_listener = False
    bsm_held_socket = False
    psutil_inspected = False
    current_pid = os.getpid()

    try:
        for conn in psutil.net_connections(kind="tcp"):
            laddr = conn.laddr
            if not laddr or getattr(laddr, "port", None) != port:
                continue
            if conn.status:
                states.add(str(conn.status))
            if conn.status == psutil.CONN_LISTEN:
                found_listener = True
                if conn.pid is not None and listener_pid is None:
                    listener_pid = conn.pid
            elif conn.pid == current_pid and conn.status in _BSM_HELD_SOCKET_STATES:
                bsm_held_socket = True
        psutil_inspected = True
    except (psutil.AccessDenied, psutil.Error, OSError):
        pass

    sorted_states = tuple(sorted(states))
    if found_listener:
        bsm_server_name = (
            bsm_server_pids.get(listener_pid)
            if bsm_server_pids is not None and listener_pid is not None
            else None
        )
        return PortConflict(
            kind="active_listener",
            pid=listener_pid,
            process_name=_lookup_process_name(listener_pid),
            bsm_server_name=bsm_server_name,
            owned_by_bsm_process=(
                listener_pid is not None and listener_pid == current_pid
            ),
            socket_states=sorted_states,
        )

    if bsm_held_socket:
        return PortConflict(
            kind="active_listener",
            pid=current_pid,
            process_name=_lookup_process_name(current_pid),
            bsm_server_name=None,
            owned_by_bsm_process=True,
            socket_states=sorted_states,
        )

    # When psutil could not inspect the socket table (e.g., AccessDenied), fall
    # back on POSIX to a SO_REUSEADDR bind probe. Note that when psutil did
    # succeed without seeing CONN_LISTEN, we trust that result: a TIME_WAIT
    # socket inherited from a non-SO_REUSEADDR listener (like BDS) can still
    # reject a SO_REUSEADDR probe on Linux.
    if not psutil_inspected and platform.system() != "Windows":
        try:
            _bind_tcp_wildcard(port, reuse_addr=True)
        except OSError as error:
            if _is_addr_in_use(error):
                return PortConflict(
                    kind="active_listener",
                    socket_states=sorted_states,
                )

    return PortConflict(kind="lingering", socket_states=sorted_states)


async def _notify_wait_state(
    callback: Callable[[bool], Awaitable[None] | None] | None,
    waiting: bool,
) -> None:
    if callback is None:
        return
    result = callback(waiting)
    if inspect.isawaitable(result):
        await result


async def wait_for_tcp_port_bindable(
    port: int,
    *,
    timeout: float,
    poll_interval: float = NETHERNET_PORT_POLL_INTERVAL_SECONDS,
    active_listener_grace: float = ACTIVE_LISTENER_GRACE_SECONDS,
    bsm_server_pids: Callable[[], Mapping[int, str]] | None = None,
    on_wait_state: Callable[[bool], Awaitable[None] | None] | None = None,
    logger: logging.Logger | logging.LoggerAdapter[Any] | None = None,
) -> float:
    """Wait until ``port`` can be bound over TCP without ``SO_REUSEADDR``.

    Distinguishes active ``LISTEN`` sockets from lingering sockets:

    - Active listener owned by another BSM-managed server: fails fast immediately.
    - Active listener owned by BSM's own process (e.g., a plugin) or an external
      process: waits up to ``active_listener_grace`` seconds for handoff before
      failing fast.
    - Lingering sockets (``TIME_WAIT`` / ``FIN_WAIT_2``): retries until ``timeout``
      seconds elapse.

    Non-transient bind errors (such as permission errors) fail immediately. A
    non-positive ``timeout`` disables waiting and returns ``0.0``.

    :param port: TCP signaling port to check.
    :param timeout: Maximum wait duration in seconds; ``<= 0`` skips the check.
    :param poll_interval: Delay in seconds between bind retries.
    :param active_listener_grace: Maximum grace window in seconds for non-BSM-server
        active listeners to release the port.
    :param bsm_server_pids: Optional zero-arg callable returning a mapping of
        running BSM server PIDs to server names.
    :param on_wait_state: Optional callback invoked with ``True`` when entering
        a wait and ``False`` when the wait ends.
    :param logger: Optional logger for wait progress and conflict diagnostics.
    :returns: Elapsed wait time in seconds.
    :raises ServerStartError: If the port cannot be bound before the applicable deadline.
    """
    if timeout <= 0:
        return 0.0

    started = time.monotonic()
    deadline = started + timeout
    waited = False
    reported_waiting = False
    logged_lingering = False
    logged_active_grace = False
    active_listener_since: float | None = None

    while True:
        try:
            await run_in_thread(probe_tcp_port_bindable, port)
            elapsed = time.monotonic() - started
            if reported_waiting:
                await _notify_wait_state(on_wait_state, False)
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

            pids = bsm_server_pids() if bsm_server_pids is not None else None
            conflict = await run_in_thread(
                inspect_tcp_port_conflict, port, bsm_server_pids=pids
            )
            now = time.monotonic()
            remaining = deadline - now

            if conflict.kind == "active_listener":
                if conflict.bsm_server_name is not None:
                    if logger is not None:
                        logger.error(
                            "NetherNet TCP signaling port %d is actively in use by "
                            "BSM server '%s' (PID %s).",
                            port,
                            conflict.bsm_server_name,
                            conflict.pid,
                        )
                    raise ServerStartError(
                        f"NetherNet TCP signaling port {port} is already in use by "
                        f"server '{conflict.bsm_server_name}'."
                    ) from error

                if active_listener_since is None:
                    active_listener_since = now
                effective_grace = min(timeout, max(0.0, active_listener_grace))
                grace_deadline = min(deadline, active_listener_since + effective_grace)
                grace_remaining = grace_deadline - now
                if grace_remaining <= 0:
                    if logger is not None:
                        proc_desc = (
                            f"process '{conflict.process_name}' (PID {conflict.pid})"
                            if conflict.process_name and conflict.pid is not None
                            else (
                                f"PID {conflict.pid}"
                                if conflict.pid is not None
                                else "an unidentifiable process"
                            )
                        )
                        logger.error(
                            "NetherNet TCP signaling port %d is actively in use by %s "
                            "(owned_by_bsm=%s, states=%s).",
                            port,
                            proc_desc,
                            conflict.owned_by_bsm_process,
                            conflict.socket_states,
                        )
                    if conflict.owned_by_bsm_process:
                        raise ServerStartError(
                            f"NetherNet TCP signaling port {port} is actively held "
                            "by a socket in this BSM process (such as a plugin "
                            "listener or open connection) and was not released "
                            f"within {effective_grace:g}s."
                        ) from error
                    raise ServerStartError(
                        f"NetherNet TCP signaling port {port} is actively in use "
                        "by another process."
                    ) from error

                waited = True
                if not logged_active_grace:
                    logged_active_grace = True
                    if logger is not None:
                        logger.info(
                            "NetherNet TCP signaling port %d has an active listener; "
                            "waiting up to %.1fs for handoff.",
                            port,
                            effective_grace,
                        )
                if not reported_waiting:
                    reported_waiting = True
                    await _notify_wait_state(on_wait_state, True)
                await asyncio.sleep(min(poll_interval, grace_remaining))
                continue

            # Lingering socket (TIME_WAIT / FIN_WAIT_2 / etc.)
            active_listener_since = None
            if remaining <= 0:
                if logger is not None:
                    logger.error(
                        "Timed out after %.1fs waiting for NetherNet TCP signaling "
                        "port %d to clear (states=%s).",
                        timeout,
                        port,
                        conflict.socket_states,
                    )
                raise ServerStartError(
                    f"Timed out after {timeout:g}s waiting for NetherNet TCP "
                    f"signaling port {port} to become bindable ({error}). Lingering "
                    "sockets may still hold the port."
                ) from error

            waited = True
            if not logged_lingering:
                logged_lingering = True
                if logger is not None:
                    state_hint = (
                        f" ({', '.join(conflict.socket_states)})"
                        if conflict.socket_states
                        else ""
                    )
                    logger.info(
                        "NetherNet TCP signaling port %d is held by lingering "
                        "sockets%s; waiting up to %.1fs for it to become bindable.",
                        port,
                        state_hint,
                        timeout,
                    )
            if not reported_waiting:
                reported_waiting = True
                await _notify_wait_state(on_wait_state, True)
            await asyncio.sleep(min(poll_interval, remaining))
