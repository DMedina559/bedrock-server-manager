"""Integration tests for packetlimitconfig.json API, routes, and auto-reload hook."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bedrock_server_manager.plugins.default.auto_reload_config import AutoReloadPlugin


def _sample_config(*, include_default: bool = True) -> dict:
    cfg: dict = {
        "limitGroups": [
            {
                "minecraftPacketIds": [193, 4],
                "algorithm": {
                    "name": "BucketPacketLimitAlgorithm",
                    "params": {"drainRatePerSec": 0.0013, "maxBucketSize": 1},
                },
            },
            {
                "minecraftPacketIds": [9, 97],
                "algorithm": {
                    "name": "BucketPacketLimitAlgorithm",
                    "params": {"drainRatePerSec": 10.0, "maxBucketSize": 50},
                },
            },
        ]
    }
    if include_default:
        cfg["defaultAlgorithm"] = {
            "name": "BucketPacketLimitAlgorithm",
            "params": {"drainRatePerSec": 5.0, "maxBucketSize": 25},
        }
    return cfg


async def test_packet_limit_config_http_lifecycle(
    admin_auth_client, auth_client, unauth_client, real_bedrock_server, monkeypatch
):
    """Test GET, PUT validation, POST reload, and RBAC for packetlimitconfig.json."""
    name = real_bedrock_server.server_name
    cfg_path = Path(real_bedrock_server.paths.packet_limit_config_path)
    if cfg_path.exists():
        cfg_path.unlink()

    # RBAC checks
    assert (
        await unauth_client.get(f"/api/v1/server/{name}/packet-limit-config")
    ).status_code == 401
    assert (
        await auth_client.get(f"/api/v1/server/{name}/packet-limit-config")
    ).status_code == 403
    assert (
        await auth_client.put(
            f"/api/v1/server/{name}/packet-limit-config",
            json={"config": _sample_config()},
        )
    ).status_code == 403

    # Absent initially
    res = await admin_auth_client.get(f"/api/v1/server/{name}/packet-limit-config")
    assert res.status_code == 200
    body = res.json()
    assert body["exists"] is False
    assert body["config"]["limitGroups"] == []
    assert body["config"]["defaultAlgorithm"] is None

    # Invalid payloads rejected by Pydantic schema (422) without writing
    bad_payloads = [
        # drainRatePerSec > 10000
        {
            "limitGroups": [
                {
                    "minecraftPacketIds": [9],
                    "algorithm": {
                        "name": "BucketPacketLimitAlgorithm",
                        "params": {"drainRatePerSec": 10001, "maxBucketSize": 10},
                    },
                }
            ]
        },
        # maxBucketSize < 1
        {
            "limitGroups": [
                {
                    "minecraftPacketIds": [9],
                    "algorithm": {
                        "name": "BucketPacketLimitAlgorithm",
                        "params": {"drainRatePerSec": 1.0, "maxBucketSize": 0},
                    },
                }
            ]
        },
        # Empty minecraftPacketIds
        {
            "limitGroups": [
                {
                    "minecraftPacketIds": [],
                    "algorithm": {
                        "name": "BucketPacketLimitAlgorithm",
                        "params": {"drainRatePerSec": 1.0, "maxBucketSize": 10},
                    },
                }
            ]
        },
        # Negative packet ID
        {
            "limitGroups": [
                {
                    "minecraftPacketIds": [-1],
                    "algorithm": {
                        "name": "BucketPacketLimitAlgorithm",
                        "params": {"drainRatePerSec": 1.0, "maxBucketSize": 10},
                    },
                }
            ]
        },
        # Unknown algorithm name
        {
            "limitGroups": [
                {
                    "minecraftPacketIds": [9],
                    "algorithm": {
                        "name": "UnknownAlgo",
                        "params": {"drainRatePerSec": 1.0, "maxBucketSize": 10},
                    },
                }
            ]
        },
    ]
    for bad in bad_payloads:
        resp = await admin_auth_client.put(
            f"/api/v1/server/{name}/packet-limit-config", json={"config": bad}
        )
        assert resp.status_code == 422
    assert not cfg_path.exists()

    # Valid PUT writes cleanly and omits defaultAlgorithm when null
    res_put = await admin_auth_client.put(
        f"/api/v1/server/{name}/packet-limit-config",
        json={"config": _sample_config(include_default=False)},
    )
    assert res_put.status_code == 200
    assert cfg_path.is_file()
    on_disk = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "defaultAlgorithm" not in on_disk
    assert len(on_disk["limitGroups"]) == 2

    # GET returns parsed + raw
    res_get = await admin_auth_client.get(f"/api/v1/server/{name}/packet-limit-config")
    assert res_get.status_code == 200
    assert res_get.json()["exists"] is True
    assert len(res_get.json()["config"]["limitGroups"]) == 2
    assert "BucketPacketLimitAlgorithm" in res_get.json()["raw_content"]

    # Reload while stopped returns reloaded=False
    reload_stopped = await admin_auth_client.post(
        f"/api/v1/server/{name}/packet-limit-config/reload"
    )
    assert reload_stopped.status_code == 200
    assert reload_stopped.json()["reloaded"] is False

    # Reload while running sends reloadpacketlimitconfig
    sent_commands: list[str] = []

    async def fake_is_running(*_args, **_kwargs) -> bool:
        return True

    async def fake_send_command(cmd: str) -> None:
        sent_commands.append(cmd)

    monkeypatch.setattr(real_bedrock_server, "is_running", fake_is_running)
    monkeypatch.setattr(real_bedrock_server, "send_command", fake_send_command)

    reload_running = await admin_auth_client.post(
        f"/api/v1/server/{name}/packet-limit-config/reload"
    )
    assert reload_running.status_code == 200
    assert reload_running.json()["reloaded"] is True
    assert sent_commands == ["reloadpacketlimitconfig"]


@pytest.mark.asyncio
async def test_auto_reload_plugin_triggers_reloadpacketlimitconfig(monkeypatch):
    """AutoReloadPlugin sends reloadpacketlimitconfig on after_packet_limit_config_change."""
    plugin = AutoReloadPlugin.__new__(AutoReloadPlugin)
    import logging

    plugin.logger = logging.getLogger("test.auto_reload_config")
    called: list[tuple[str, str, str]] = []

    async def fake_send(server_name: str, command: str, context: str):
        called.append((server_name, command, context))

    monkeypatch.setattr(plugin, "_send_reload_command", fake_send)

    class _Ok:
        status = "success"

    await plugin.send_packet_limit_reload_command(server_name="survival", result=_Ok())
    assert called == [("survival", "reloadpacketlimitconfig", "packet limit config")]
