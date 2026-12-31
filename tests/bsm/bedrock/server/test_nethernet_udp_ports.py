"""Unit and integration tests for NetherNet UDP port parsing and sibling conflicts."""

from __future__ import annotations

from pathlib import Path

import pytest

from bedrock_server_manager.bedrock.server.network import (
    UdpPortRange,
    check_sibling_udp_port_conflicts,
    claim_nethernet_udp_ports,
    parse_server_udp_ports,
    resolve_nethernet_udp_ports,
)
from bedrock_server_manager.error import ServerStartError
from bedrock_server_manager.state.models import RuntimeState


def test_parse_server_udp_ports_valid_formats():
    """Parse single port, port range, and public:local mapped formats."""
    assert parse_server_udp_ports("19489") == UdpPortRange(19489, 19489, 19489, 19489)
    assert parse_server_udp_ports("29489:19489") == UdpPortRange(
        19489, 19489, 29489, 29489
    )
    assert parse_server_udp_ports("19400-19500") == UdpPortRange(
        19400, 19500, 19400, 19500
    )
    assert parse_server_udp_ports("21200-21300:19400-19500") == UdpPortRange(
        19400, 19500, 21200, 21300
    )


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "0",
        "65536",
        "19500-19400",
        "21200-21205:19400-19410",
        "19132:19133:19134",
        ":19132",
        "19132:",
        "abc",
    ],
)
def test_parse_server_udp_ports_rejects_invalid(raw: str):
    """Reject malformed, out-of-range, inverted, or mismatched UDP port specs."""
    with pytest.raises(ValueError):
        parse_server_udp_ports(raw)


def test_resolve_nethernet_udp_ports_defaults_and_raknet():
    """Default to server-port when server-udp-ports is omitted; skip for raknet."""
    assert resolve_nethernet_udp_ports({}) == UdpPortRange(19132, 19132, 19132, 19132)
    assert resolve_nethernet_udp_ports({"server-port": "19200"}) == UdpPortRange(
        19200, 19200, 19200, 19200
    )
    assert resolve_nethernet_udp_ports(
        {"server-port": "19200", "server-udp-ports": "29489:19489"}
    ) == UdpPortRange(19489, 19489, 29489, 29489)
    assert resolve_nethernet_udp_ports({"transport": "raknet"}) is None
    assert resolve_nethernet_udp_ports({"server-udp-ports": "invalid"}) is None


def test_sibling_udp_conflict_and_in_process_claims():
    """Detect overlapping local UDP ranges across running and starting siblings."""
    existing = {
        "survival": parse_server_udp_ports("19400-19500"),
        "creative": parse_server_udp_ports("29600:19600"),
    }

    # Disjoint range is allowed (even if public port matches another's public port)
    check_sibling_udp_port_conflicts(
        "lobby", parse_server_udp_ports("19501-19510"), existing
    )

    # Partial local overlap raises ServerStartError naming sibling and span
    with pytest.raises(ServerStartError, match="19450-19500.*survival"):
        check_sibling_udp_port_conflicts(
            "lobby", parse_server_udp_ports("19450-19550"), existing
        )

    # Local port overlap via public:local mapping raises ServerStartError
    with pytest.raises(ServerStartError, match="19600.*creative"):
        check_sibling_udp_port_conflicts(
            "lobby", parse_server_udp_ports("30000:19600"), existing
        )

    # In-process startup claims block concurrent overlapping starts and isolate runtimes
    rt1 = RuntimeState()
    rt2 = RuntimeState()
    with claim_nethernet_udp_ports(rt1, parse_server_udp_ports("19400-19450"), "s1"):
        with pytest.raises(ServerStartError, match="19425-19450.*s1"):
            with claim_nethernet_udp_ports(
                rt1, parse_server_udp_ports("19425-19475"), "s2"
            ):
                pass
        # Separate runtime state does not conflict
        with claim_nethernet_udp_ports(
            rt2, parse_server_udp_ports("19425-19475"), "s2"
        ):
            pass

    # Claim released after exit
    with claim_nethernet_udp_ports(rt1, parse_server_udp_ports("19400-19450"), "s2"):
        pass


async def test_server_start_rejects_overlapping_sibling_udp_ports(
    app_context, real_bedrock_server
):
    """Fail fast on start when a running sibling uses overlapping local UDP ports."""
    server = real_bedrock_server
    base_dir = Path(app_context.settings.get("paths.servers"))

    # Configure target server with distinct TCP port & server-ip, overlapping UDP range
    props = Path(server.paths.server_properties_path)
    props.write_text(
        "server-name=Target\n"
        "server-port=19200\n"
        "server-ip=127.0.0.2\n"
        "server-udp-ports=19450-19550\n",
        encoding="utf-8",
    )

    # Create a running sibling server with overlapping local UDP range
    sibling_dir = base_dir / "sibling_running"
    sibling_dir.mkdir(parents=True, exist_ok=True)
    (sibling_dir / "server.properties").write_text(
        "server-name=Sibling\n"
        "server-port=19132\n"
        "server-ip=127.0.0.1\n"
        "server-udp-ports=21400-21500:19400-19500\n",
        encoding="utf-8",
    )
    server._runtime_state.update_server_runtime(
        "sibling_running", running=True, pid=999999
    )

    with pytest.raises(ServerStartError, match="19450-19500.*sibling_running"):
        await server.start()
