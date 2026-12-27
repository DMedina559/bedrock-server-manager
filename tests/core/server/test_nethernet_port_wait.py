"""Unit and integration tests for NetherNet TCP signaling port wait."""

import asyncio
import errno
import logging
import os
import platform
import socket
import time

import psutil
import pytest

from bedrock_server_manager.bedrock.server import network
from bedrock_server_manager.error import ServerStartError
from bedrock_server_manager.foundation.progress import progress_scope
from bedrock_server_manager.state.models import RuntimeState


def _reserve_ephemeral_tcp_port() -> tuple[socket.socket, int]:
    """Bind an ephemeral TCP port on IPv4 wildcard and return ``(sock, port)``."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("0.0.0.0", 0))
    sock.listen(1)
    return sock, sock.getsockname()[1]


def _get_free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("0.0.0.0", 0))
        return int(sock.getsockname()[1])


@pytest.mark.parametrize(
    ("properties", "expected"),
    [
        ({"transport": "nethernet", "server-port": "19140"}, 19140),
        ({"transport": "NetherNet", "server-port": "19140"}, 19140),
        ({"server-port": "19140"}, 19140),
        ({}, 19132),
        ({"transport": "nethernet"}, 19132),
        ({"transport": "raknet", "server-port": "19132"}, None),
        ({"transport": "RAKNET", "server-port": "19140"}, None),
        ({"transport": "nethernet", "server-port": "not-a-port"}, None),
        ({"transport": "nethernet", "server-port": "0"}, None),
        ({"transport": "nethernet", "server-port": "65536"}, None),
    ],
)
def test_resolve_nethernet_tcp_port(properties, expected):
    assert network.resolve_nethernet_tcp_port(properties) == expected


async def test_wait_for_tcp_port_bindable_succeeds_immediately_when_free():
    port = _get_free_tcp_port()
    elapsed = await network.wait_for_tcp_port_bindable(
        port, timeout=2.0, poll_interval=0.05
    )
    assert elapsed < 1.0


async def test_wait_for_tcp_port_bindable_waits_for_plugin_handoff_within_grace():
    holder, port = _reserve_ephemeral_tcp_port()

    async def release_later() -> None:
        await asyncio.sleep(0.15)
        holder.close()

    releaser = asyncio.create_task(release_later())
    try:
        elapsed = await network.wait_for_tcp_port_bindable(
            port,
            timeout=5.0,
            poll_interval=0.03,
            active_listener_grace=1.5,
        )
        assert elapsed >= 0.1
    finally:
        holder.close()
        await releaser


async def test_wait_for_tcp_port_bindable_fails_fast_for_bsm_process_listener_past_grace():
    holder, port = _reserve_ephemeral_tcp_port()
    started = time.monotonic()
    try:
        with pytest.raises(
            ServerStartError, match=f"port {port}.*socket in this BSM process"
        ):
            await network.wait_for_tcp_port_bindable(
                port,
                timeout=30.0,
                poll_interval=0.03,
                active_listener_grace=0.12,
            )
        assert time.monotonic() - started < 2.0
    finally:
        holder.close()


async def test_wait_for_tcp_port_bindable_fails_immediately_for_other_bsm_server():
    holder, port = _reserve_ephemeral_tcp_port()
    started = time.monotonic()
    try:
        with pytest.raises(
            ServerStartError,
            match=f"port {port} is already in use by server 'other_world'",
        ):
            await network.wait_for_tcp_port_bindable(
                port,
                timeout=30.0,
                poll_interval=0.05,
                active_listener_grace=2.0,
                bsm_server_pids=lambda: {os.getpid(): "other_world"},
            )
        assert time.monotonic() - started < 0.5
    finally:
        holder.close()


async def test_wait_for_tcp_port_bindable_external_listener_hides_pid_in_error_and_logs(
    monkeypatch, caplog
):
    port = 19199

    def raise_in_use(_port: int) -> None:
        raise OSError(errno.EADDRINUSE, "Address already in use")

    def fake_inspect(_port: int, *, bsm_server_pids=None) -> network.PortConflict:
        return network.PortConflict(
            kind="active_listener",
            pid=424242,
            process_name="secret-daemon",
            bsm_server_name=None,
            owned_by_bsm_process=False,
            socket_states=("LISTEN",),
        )

    monkeypatch.setattr(network, "probe_tcp_port_bindable", raise_in_use)
    monkeypatch.setattr(network, "inspect_tcp_port_conflict", fake_inspect)

    test_logger = logging.getLogger("test.nethernet.external")
    started = time.monotonic()
    with caplog.at_level(logging.ERROR, logger="test.nethernet.external"):
        with pytest.raises(ServerStartError) as exc_info:
            await network.wait_for_tcp_port_bindable(
                port,
                timeout=30.0,
                poll_interval=0.03,
                active_listener_grace=0.1,
                logger=test_logger,
            )
    assert time.monotonic() - started < 2.0
    error_message = str(exc_info.value)
    assert f"port {port} is actively in use by another process" in error_message
    assert "424242" not in error_message
    assert "secret-daemon" not in error_message
    assert any(
        "secret-daemon" in record.message and "424242" in record.message
        for record in caplog.records
    )


async def test_wait_for_tcp_port_bindable_lingering_waits_full_timeout(monkeypatch):
    port = 19200
    calls = 0

    def raise_in_use(_port: int) -> None:
        nonlocal calls
        calls += 1
        raise OSError(errno.EADDRINUSE, "Address already in use")

    def fake_inspect(_port: int, *, bsm_server_pids=None) -> network.PortConflict:
        return network.PortConflict(kind="lingering", socket_states=("TIME_WAIT",))

    monkeypatch.setattr(network, "probe_tcp_port_bindable", raise_in_use)
    monkeypatch.setattr(network, "inspect_tcp_port_conflict", fake_inspect)

    started = time.monotonic()
    with pytest.raises(ServerStartError, match=f"Timed out after 0.25s.*port {port}"):
        await network.wait_for_tcp_port_bindable(
            port,
            timeout=0.25,
            poll_interval=0.03,
            active_listener_grace=0.05,
        )
    assert time.monotonic() - started >= 0.2
    assert calls >= 2


async def test_wait_for_tcp_port_bindable_emits_wait_state_transitions(monkeypatch):
    port = 19201
    attempts = 0
    states: list[bool] = []

    def fail_twice_then_succeed(_port: int) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise OSError(errno.EADDRINUSE, "Address already in use")

    def fake_inspect(_port: int, *, bsm_server_pids=None) -> network.PortConflict:
        return network.PortConflict(kind="lingering", socket_states=("TIME_WAIT",))

    monkeypatch.setattr(network, "probe_tcp_port_bindable", fail_twice_then_succeed)
    monkeypatch.setattr(network, "inspect_tcp_port_conflict", fake_inspect)

    await network.wait_for_tcp_port_bindable(
        port,
        timeout=2.0,
        poll_interval=0.02,
        on_wait_state=states.append,
    )
    assert states == [True, False]


@pytest.mark.skipif(
    platform.system() == "Windows",
    reason="POSIX SO_REUSEADDR fallback is intentionally disabled on Windows",
)
def test_inspect_tcp_port_conflict_detects_active_listener_when_psutil_denied(
    monkeypatch,
):
    holder, port = _reserve_ephemeral_tcp_port()

    def deny_connections(*args, **kwargs):
        raise psutil.AccessDenied()

    monkeypatch.setattr(network.psutil, "net_connections", deny_connections)
    try:
        conflict = network.inspect_tcp_port_conflict(port)
        assert conflict.kind == "active_listener"
        assert conflict.pid is None
    finally:
        holder.close()


def test_inspect_tcp_port_conflict_returns_lingering_on_windows_when_psutil_denied(
    monkeypatch,
):
    def deny_connections(*args, **kwargs):
        raise psutil.AccessDenied()

    monkeypatch.setattr(network.psutil, "net_connections", deny_connections)
    monkeypatch.setattr(network.platform, "system", lambda: "Windows")

    conflict = network.inspect_tcp_port_conflict(19132)
    assert conflict.kind == "lingering"
    assert conflict.pid is None


def test_inspect_tcp_port_conflict_classifies_time_wait_without_listen_as_lingering(
    monkeypatch,
):
    from types import SimpleNamespace

    fake_conn = SimpleNamespace(
        laddr=SimpleNamespace(ip="0.0.0.0", port=19132),
        status=psutil.CONN_TIME_WAIT,
        pid=None,
    )
    monkeypatch.setattr(
        network.psutil, "net_connections", lambda kind="tcp": [fake_conn]
    )
    monkeypatch.setattr(
        network,
        "_bind_tcp_wildcard",
        lambda port, *, reuse_addr: (_ for _ in ()).throw(
            OSError(errno.EADDRINUSE, "Address already in use")
        ),
    )

    conflict = network.inspect_tcp_port_conflict(19132)
    assert conflict.kind == "lingering"
    assert conflict.socket_states == (psutil.CONN_TIME_WAIT,)


@pytest.mark.parametrize("status", [psutil.CONN_ESTABLISHED, psutil.CONN_CLOSE_WAIT])
def test_inspect_tcp_port_conflict_classifies_bsm_held_connection_as_active(
    monkeypatch, status
):
    from types import SimpleNamespace

    fake_conn = SimpleNamespace(
        laddr=SimpleNamespace(ip="0.0.0.0", port=19132),
        status=status,
        pid=os.getpid(),
    )
    monkeypatch.setattr(
        network.psutil, "net_connections", lambda kind="tcp": [fake_conn]
    )

    conflict = network.inspect_tcp_port_conflict(19132)
    assert conflict.kind == "active_listener"
    assert conflict.owned_by_bsm_process is True
    assert conflict.pid == os.getpid()
    assert conflict.socket_states == (status,)


async def test_wait_for_tcp_port_bindable_fails_fast_on_non_addr_in_use(monkeypatch):
    def raise_perm(_port: int) -> None:
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(network, "probe_tcp_port_bindable", raise_perm)
    with pytest.raises(ServerStartError, match="Cannot bind NetherNet TCP"):
        await network.wait_for_tcp_port_bindable(80, timeout=5.0, poll_interval=0.5)


async def test_wait_for_tcp_port_bindable_disabled_when_timeout_zero(monkeypatch):
    called = False

    def should_not_run(_port: int) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(network, "probe_tcp_port_bindable", should_not_run)
    assert await network.wait_for_tcp_port_bindable(19132, timeout=0.0) == 0.0
    assert not called


async def test_wait_for_tcp_port_bindable_respects_cancellation():
    holder, port = _reserve_ephemeral_tcp_port()
    try:
        task = asyncio.create_task(
            network.wait_for_tcp_port_bindable(
                port, timeout=10.0, poll_interval=0.05, active_listener_grace=5.0
            )
        )
        await asyncio.sleep(0.08)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        holder.close()


def test_probe_tcp_port_bindable_falls_back_to_ipv4_when_ipv6_unsupported(monkeypatch):
    real_socket = socket.socket
    attempted_families: list[int] = []

    def fake_socket(family=socket.AF_INET, type=socket.SOCK_STREAM, *args, **kwargs):
        attempted_families.append(family)
        if family == socket.AF_INET6:
            raise OSError(errno.EAFNOSUPPORT, "Address family not supported")
        return real_socket(family, type, *args, **kwargs)

    port = _get_free_tcp_port()
    monkeypatch.setattr(network.socket, "has_ipv6", True)
    monkeypatch.setattr(network.socket, "socket", fake_socket)
    monkeypatch.setattr(network.platform, "system", lambda: "Linux")

    network.probe_tcp_port_bindable(port)
    assert attempted_families == [socket.AF_INET6, socket.AF_INET]


def test_claim_nethernet_port_blocks_same_runtime_and_isolates_other_runtimes():
    runtime_a = RuntimeState()
    runtime_b = RuntimeState()

    with network.claim_nethernet_port(runtime_a, 19132, "test"):
        with pytest.raises(
            ServerStartError,
            match="port 19132 is already being started by server 'test'",
        ):
            with network.claim_nethernet_port(runtime_a, 19132, "Test_2"):
                pass
        with network.claim_nethernet_port(runtime_b, 19132, "Test_2"):
            pass

    # Claim is released after exiting the context manager.
    with network.claim_nethernet_port(runtime_a, 19132, "Test_2"):
        pass


async def test_server_start_waits_for_nethernet_tcp_port_release_and_reports_stage(
    real_bedrock_server,
):
    server = real_bedrock_server
    holder, port = _reserve_ephemeral_tcp_port()
    await server.properties.set_server_property("transport", "nethernet")
    await server.properties.set_server_property("server-port", str(port))
    await server.settings.set("lifecycle.nethernet_port_wait_timeout_seconds", 3.0)

    stages: list[str] = []

    async def capture_stage(message: str) -> None:
        stages.append(message)

    async def run_start() -> None:
        with progress_scope(capture_stage):
            await server.start()

    start_task = asyncio.create_task(run_start())
    try:
        await asyncio.sleep(0.15)
        assert not start_task.done()
        assert server.process._process is None
        assert any(f"port {port}" in stage for stage in stages)
        holder.close()
        await asyncio.wait_for(start_task, timeout=5.0)
        assert await server.is_running()
        assert stages[-1] == "Starting server..."
    finally:
        holder.close()
        if not start_task.done():
            start_task.cancel()
            await asyncio.gather(start_task, return_exceptions=True)
        if await server.is_running():
            await server.stop()


async def test_server_start_fails_fast_when_same_port_claimed_by_sibling_server(
    real_bedrock_server,
):
    server = real_bedrock_server
    port = _get_free_tcp_port()
    await server.properties.set_server_property("transport", "nethernet")
    await server.properties.set_server_property("server-port", str(port))
    await server.settings.set("lifecycle.nethernet_port_wait_timeout_seconds", 30.0)

    started = time.monotonic()
    with network.claim_nethernet_port(server._runtime_state, port, "sibling_server"):
        with pytest.raises(
            ServerStartError,
            match=f"port {port} is already being started by server 'sibling_server'",
        ):
            await server.start()
    assert time.monotonic() - started < 1.0
    assert not await server.is_running()
    assert server.configuration.snapshot().status == "ERROR"


async def test_server_start_fails_cleanly_when_nethernet_port_stays_busy(
    real_bedrock_server,
):
    server = real_bedrock_server
    holder, port = _reserve_ephemeral_tcp_port()
    await server.properties.set_server_property("transport", "nethernet")
    await server.properties.set_server_property("server-port", str(port))
    await server.settings.set("lifecycle.nethernet_port_wait_timeout_seconds", 0.2)

    try:
        with pytest.raises(ServerStartError, match=f"port {port}"):
            await server.start()
        assert not await server.is_running()
        assert server.configuration.snapshot().status == "ERROR"
    finally:
        holder.close()


async def test_server_start_skips_tcp_wait_for_raknet(real_bedrock_server):
    server = real_bedrock_server
    holder, port = _reserve_ephemeral_tcp_port()
    await server.properties.set_server_property("transport", "raknet")
    await server.properties.set_server_property("server-port", str(port))
    await server.settings.set("lifecycle.nethernet_port_wait_timeout_seconds", 2.0)

    try:
        await asyncio.wait_for(server.start(), timeout=5.0)
        assert await server.is_running()
    finally:
        holder.close()
        if await server.is_running():
            await server.stop()


async def test_server_restart_waits_for_nethernet_port_release(
    real_bedrock_server, app_context
):
    server = real_bedrock_server
    port = _get_free_tcp_port()
    await server.properties.set_server_property("transport", "nethernet")
    await server.properties.set_server_property("server-port", str(port))
    await server.settings.set("lifecycle.nethernet_port_wait_timeout_seconds", 3.0)

    await app_context.api.server.start({"server_name": server.server_name})
    assert await server.is_running()

    holder: socket.socket | None = None
    release_task: asyncio.Task[None] | None = None

    original_stop = server.stop

    async def stop_and_hold_port() -> None:
        nonlocal holder, release_task
        await original_stop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("0.0.0.0", port))
        sock.listen(1)
        holder = sock

        async def release_after_delay() -> None:
            await asyncio.sleep(0.15)
            sock.close()

        release_task = asyncio.create_task(release_after_delay())

    server.stop = stop_and_hold_port  # type: ignore[method-assign]
    try:
        result = await asyncio.wait_for(
            app_context.api.server.restart(
                {"server_name": server.server_name, "send_message": False}
            ),
            timeout=10.0,
        )
        assert result.outcome == "restarted"
        assert await server.is_running()
    finally:
        server.stop = original_stop  # type: ignore[method-assign]
        if holder is not None:
            holder.close()
        if release_task is not None:
            await asyncio.gather(release_task, return_exceptions=True)
        if await server.is_running():
            await app_context.api.server.stop({"server_name": server.server_name})
