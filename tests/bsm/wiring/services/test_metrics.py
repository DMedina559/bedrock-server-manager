"""Core metrics lifecycle and transport contracts."""

import asyncio
import json
import os
from contextlib import nullcontext
from types import SimpleNamespace

import psutil
import pytest

from bedrock_server_manager.models.system import GetApplicationMetricsResponse
from bedrock_server_manager.services.metrics_service import MetricsService


async def test_metrics_endpoint_requires_login_and_returns_shared_snapshot(
    auth_client, unauth_client, app_context
):
    assert (await unauth_client.get("/api/v1/metrics")).status_code == 401
    response = await auth_client.get("/api/v1/metrics")
    assert response.status_code == 200
    data = GetApplicationMetricsResponse.model_validate(response.json())
    assert data.latest.app_ram_mb is None or data.latest.app_ram_mb > 0
    assert data.latest.asyncio_task_count > 0
    assert data.latest.epoch and data.latest.revision
    service = app_context.metrics_service
    count = len(service._history)
    first = await service.snapshot()
    first.latest.servers.clear()
    second = await service.snapshot()
    assert len(service._history) == count
    assert second.latest.app_ram_mb == data.latest.app_ram_mb


async def test_metrics_publish_typed_frames_and_stop_with_context(
    app_context, subscribed_socket
):
    service = app_context.metrics_service
    service.interval_provider = lambda: 0.02
    service.start()
    task = service._task
    service.start()
    assert service._task is task
    async with subscribed_socket("application-metrics") as socket:
        async with asyncio.timeout(8):
            while True:
                message = json.loads(await socket.recv())
                if message.get("type") == "resource_update":
                    break
        assert message["topic"] == "application-metrics"
        assert message["data"]["epoch"]
        assert message["data"]["revision"] > 0
        assert message["data"]["timestamp"] > 0
    await service.shutdown()
    assert task.done()
    assert service._task is None


async def test_history_is_bounded_and_stopped_servers_are_not_sampled(
    app_context, real_bedrock_server, monkeypatch
):
    service = MetricsService(app_context)
    monkeypatch.setattr(service, "_collect", lambda: {"app_ram_mb": 12.0})
    for _ in range(service.history_limit + 1):
        await service.sample()
    response = await service.snapshot()
    assert len(response.history) == service.history_limit
    assert response.latest == response.history[-1]
    assert all(
        item.server_name != real_bedrock_server.server_name
        for item in response.latest.servers
    )
    assert all(
        a.revision < b.revision for a, b in zip(response.history, response.history[1:])
    )


def test_sampler_uses_persistent_cpu_baselines_and_does_not_report_counter_resets_as_rates(
    app_context, monkeypatch
):
    service = MetricsService(app_context)
    process = SimpleNamespace(
        cpu_percent=lambda interval: 12.0,
        oneshot=nullcontext,
        memory_info=lambda: SimpleNamespace(rss=1024**2),
        num_threads=lambda: 2,
        create_time=lambda: 1.0,
    )
    monkeypatch.setattr(psutil, "Process", lambda pid: process)
    first = service._collect()
    assert "app_cpu_percent" not in first
    assert "net_tx_kib_s" not in first
    process = service._process
    second = service._collect()
    assert service._process is process
    assert second["app_cpu_percent"] >= 0
    service._net = SimpleNamespace(bytes_sent=10000, bytes_recv=10000)
    monkeypatch.setattr(
        psutil, "net_io_counters", lambda: SimpleNamespace(bytes_sent=1, bytes_recv=1)
    )
    reset = service._collect()
    assert "net_tx_kib_s" not in reset
    assert "net_rx_kib_s" not in reset


def test_os_access_errors_remain_unavailable_without_breaking_other_measurements(
    app_context, monkeypatch
):
    service = MetricsService(app_context)

    def denied(*args):
        raise psutil.AccessDenied(os.getpid())

    monkeypatch.setattr(psutil, "Process", denied)
    values = service._collect()
    assert "app_ram_mb" not in values
    assert values["sys_ram_total_mb"] > 0


async def test_concurrent_initial_reads_share_one_sample(app_context, monkeypatch):
    service = MetricsService(app_context)
    monkeypatch.setattr(service, "_collect", lambda: {})
    snapshots = await asyncio.gather(*(service.snapshot() for _ in range(5)))
    assert len(service._history) == 1
    assert len({snapshot.latest.revision for snapshot in snapshots}) == 1


async def test_server_metrics_preserve_cpu_above_one_core_and_ignore_uptime(
    app_context, real_bedrock_server, monkeypatch
):
    async def process_info():
        return {"pid": 123, "cpu_percent": 250.0, "memory_mb": 64.0, "uptime": "1h"}

    monkeypatch.setattr(real_bedrock_server, "get_process_info", process_info)
    app_context.state.runtime.update_server_runtime(
        real_bedrock_server.server_name, running=True
    )
    service = MetricsService(app_context)
    monkeypatch.setattr(service, "_collect", lambda: {})
    snapshot = await service.snapshot()
    server = next(
        item
        for item in snapshot.latest.servers
        if item.server_name == real_bedrock_server.server_name
    )
    assert server.pid == 123
    assert server.cpu_percent == 250.0
    assert server.memory_mb == 64.0


async def test_metrics_count_managed_plugin_operations_until_completion(app_context):
    release = asyncio.Event()
    manager = app_context.task_manager
    task_id = await manager.run_task(release.wait, _plugin_owner="test_plugin")
    try:
        sample = await app_context.metrics_service.sample()
        assert sample.background_task_count == 1
        release.set()
        await manager.futures[task_id]
        sample = await app_context.metrics_service.sample()
        assert sample.background_task_count == 0
    finally:
        release.set()


async def test_sampling_follows_running_state_without_probing_stopped_servers(
    app_context, real_bedrock_server, monkeypatch
):
    from unittest.mock import AsyncMock

    probe = AsyncMock(wraps=real_bedrock_server.get_process_info)
    monkeypatch.setattr(real_bedrock_server, "get_process_info", probe)
    service = app_context.metrics_service
    await service.sample()
    probe.assert_not_awaited()
    await real_bedrock_server.start()
    try:
        sample = await service.sample()
        probe.assert_awaited_once()
        assert any(
            item.server_name == real_bedrock_server.server_name
            for item in sample.servers
        )
    finally:
        await real_bedrock_server.stop()
    probe.reset_mock()
    sample = await service.sample()
    probe.assert_not_awaited()
    assert all(
        item.server_name != real_bedrock_server.server_name for item in sample.servers
    )


@pytest.fixture
def fast_resource_monitor(app_context):
    app_context.resource_monitor.interval_provider = lambda: 0.02
    return app_context.resource_monitor


async def test_resource_monitor_start_stop(fast_resource_monitor):
    monitor = fast_resource_monitor
    assert monitor._task is None
    monitor.start()
    task = monitor._task
    monitor.start()
    assert monitor._task is task
    await monitor.shutdown()
    assert task.done()
    assert monitor._task is None


async def test_resource_monitor_broadcasts_actual_server_status(
    fast_resource_monitor, real_bedrock_server, subscribed_socket
):
    topic = f"resource-monitor:{real_bedrock_server.server_name}"
    async with subscribed_socket(topic) as socket:
        async with asyncio.timeout(5):
            message = json.loads(await socket.recv())
        assert message == {
            "type": "resource_update",
            "topic": topic,
            "data": {
                "status": "success",
                "process_info": None,
                "epoch": message["data"]["epoch"],
                "revision": message["data"]["revision"],
            },
        }
        assert message["data"]["revision"] > 0
        assert message["data"]["epoch"]
        assert not await real_bedrock_server.is_running()


async def test_resource_monitor_recovers_after_provider_failure(
    fast_resource_monitor, real_bedrock_server, subscribed_socket, monkeypatch, caplog
):
    topic = f"resource-monitor:{real_bedrock_server.server_name}"
    monitor = fast_resource_monitor

    def unavailable(name):
        raise RuntimeError("Injected provider failure")

    async with subscribed_socket(topic) as socket:
        with monkeypatch.context() as fault:
            fault.setattr(monitor, "server_provider", unavailable)
            async with asyncio.timeout(5):
                while "Injected provider failure" not in caplog.text:
                    await asyncio.sleep(0.01)
            assert not monitor._task.done()
        async with asyncio.timeout(5):
            message = json.loads(await socket.recv())
        assert message["topic"] == topic
        assert message["data"]["status"] == "success"
        assert message["data"]["process_info"] is None
        assert message["data"]["revision"] > 0
        assert message["data"]["epoch"]


async def test_resource_monitor_broadcasts_live_process_then_stopped_state(
    fast_resource_monitor, real_bedrock_server, subscribed_socket
):
    server = real_bedrock_server
    await server.start()
    child = server.process._process
    topic = f"resource-monitor:{server.server_name}"
    async with subscribed_socket(topic) as socket:
        async with asyncio.timeout(10):
            message = json.loads(await socket.recv())
        info = message["data"]["process_info"]
        assert message["topic"] == topic
        assert info["pid"] == child.pid
        assert info["memory_mb"] > 0
        assert info["cpu_percent"] >= 0
        assert info["uptime"]
        await server.stop()
        async with asyncio.timeout(10):
            while True:
                message = json.loads(await socket.recv())
                if message["data"]["process_info"] is None:
                    break
        assert child.returncode is not None
        assert not await server.is_running()


async def test_resource_monitor_suppresses_unchanged_broadcasts(
    fast_resource_monitor, real_bedrock_server, subscribed_socket
):
    topic = f"resource-monitor:{real_bedrock_server.server_name}"
    async with subscribed_socket(topic) as socket:
        async with asyncio.timeout(5):
            first = json.loads(await socket.recv())
        assert first["data"]["process_info"] is None
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.2):
                await socket.recv()


async def test_metrics_service_suppresses_unchanged_and_wildcard_only_broadcasts(
    app_context, subscribed_socket, monkeypatch
):
    service = app_context.metrics_service
    service.interval_provider = lambda: 0.02
    uptime = 10.0

    def steady_collect():
        nonlocal uptime
        uptime += 1.0
        return {
            "app_cpu_percent": 1.2,
            "app_ram_mb": 64.0,
            "thread_count": 4,
            "uptime_seconds": uptime,
            "sys_cpu_percent": 5.0,
            "sys_ram_mb": 512.0,
            "sys_ram_total_mb": 1024.0,
            "sys_ram_percent": 50.0,
        }

    monkeypatch.setattr(service, "_collect", steady_collect)
    service.start()
    try:
        # Wildcard-only subscribers should not receive application-metrics spam.
        async with subscribed_socket("*") as wildcard_socket:
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.15):
                    while True:
                        msg = json.loads(await wildcard_socket.recv())
                        if msg.get("topic") == "application-metrics":
                            break

        # Direct subscriber receives initial sample once, then silence while unchanged.
        async with subscribed_socket("application-metrics") as socket:
            async with asyncio.timeout(5):
                while True:
                    first = json.loads(await socket.recv())
                    if first.get("type") == "resource_update":
                        break
            assert first["topic"] == "application-metrics"
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.2):
                    await socket.recv()
    finally:
        await service.shutdown()
