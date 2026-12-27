"""Unit and integration tests for NetherNet TCP signaling port wait."""

import asyncio
import errno
import socket

import pytest

from bedrock_server_manager.bedrock.server import network
from bedrock_server_manager.error import ServerStartError


def _reserve_ephemeral_tcp_port() -> tuple[socket.socket, int]:
    """Bind an ephemeral TCP port on IPv4 loopback/wildcard and return ``(sock, port)``."""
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


async def test_wait_for_tcp_port_bindable_waits_until_socket_released():
    holder, port = _reserve_ephemeral_tcp_port()

    async def release_later() -> None:
        await asyncio.sleep(0.15)
        holder.close()

    releaser = asyncio.create_task(release_later())
    try:
        elapsed = await network.wait_for_tcp_port_bindable(
            port, timeout=2.0, poll_interval=0.03
        )
        assert elapsed >= 0.1
    finally:
        holder.close()
        await releaser


async def test_wait_for_tcp_port_bindable_times_out_with_clear_error():
    holder, port = _reserve_ephemeral_tcp_port()
    try:
        with pytest.raises(ServerStartError, match=f"port {port}"):
            await network.wait_for_tcp_port_bindable(
                port, timeout=0.12, poll_interval=0.03
            )
    finally:
        holder.close()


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
            network.wait_for_tcp_port_bindable(port, timeout=10.0, poll_interval=0.05)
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


async def test_server_start_waits_for_nethernet_tcp_port_release(real_bedrock_server):
    server = real_bedrock_server
    holder, port = _reserve_ephemeral_tcp_port()
    await server.properties.set_server_property("transport", "nethernet")
    await server.properties.set_server_property("server-port", str(port))
    await server.settings.set("lifecycle.nethernet_port_wait_timeout_seconds", 3.0)

    start_task = asyncio.create_task(server.start())
    try:
        await asyncio.sleep(0.15)
        assert not start_task.done()
        assert server.process._process is None
        holder.close()
        await asyncio.wait_for(start_task, timeout=5.0)
        assert await server.is_running()
    finally:
        holder.close()
        if not start_task.done():
            start_task.cancel()
            await asyncio.gather(start_task, return_exceptions=True)
        if await server.is_running():
            await server.stop()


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
