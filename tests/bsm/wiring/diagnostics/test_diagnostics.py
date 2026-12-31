"""Exercise diagnostics against real persistence and application routes."""

import time

import pytest


async def test_diagnostics_routes_require_admin_and_publish_typed_sections(
    admin_auth_client,
    auth_client,
    unauth_client,
    app_context,
):
    assert (await unauth_client.get("/api/v1/diagnostics")).status_code == 401
    assert (await auth_client.get("/api/v1/diagnostics")).status_code == 403
    result = await admin_auth_client.get("/api/v1/diagnostics")
    assert result.status_code == 200
    data = result.json()
    sections = {section["name"]: section for section in data["sections"]}
    assert {
        "runtime",
        "events",
        "storage",
        "state",
        "transport",
        "plugins",
        "tasks",
        "metrics",
        "processes",
    } <= sections.keys()
    assert sections["state"]["data"]["kind"] == "state"
    assert "total_cpu_percent" in sections["processes"]["data"]
    assert "total_memory_mb" in sections["processes"]["data"]
    assert "unhealthy_count" in sections["processes"]["data"]
    assert "untracked_recoveries_count" in sections["processes"]["data"]
    assert data["counter_scope"] == "current_instance"
    assert (
        await admin_auth_client.get("/api/v1/diagnostics/unknown")
    ).status_code == 404
    assert (
        await admin_auth_client.get("/api/v1/diagnostics/history?limit=201")
    ).status_code == 422
    report = await admin_auth_client.get("/api/v1/diagnostics/report")
    assert report.status_code == 200 and report.json()["history"]["available"]
    assert "hashed_password" not in report.text
    assert not any("username" in section for section in sections)


async def test_plugin_provider_and_typed_api_follow_real_load_unload(
    plugin_factory, app_context
):
    plugin = await plugin_factory(
        "diagnostic_probe",
        """
from bedrock_server_manager import PluginBase, diagnostic_provider
from bedrock_server_manager.diagnostics import PluginValues

class Probe(PluginBase):
    name = "Diagnostic probe"
    version = "1.0"
    permissions = ["diagnostics:read"]
    @diagnostic_provider("queue")
    async def observe(self):
        return PluginValues(values={"pending": 3})
""",
    )
    snapshot = await plugin.api.diagnostics.get_application_diagnostics(
        {"subsystem": "plugin:diagnostic_probe:queue"}
    )
    assert snapshot.sections[0].owner == "plugin:diagnostic_probe"
    assert snapshot.sections[0].data.values["pending"] == 3

    # Full diagnostic snapshot should not mark active loaded plugin as draining
    full_snapshot = await app_context.diagnostics.snapshot()
    plugins_section = next(s for s in full_snapshot.sections if s.name == "plugins")
    probe_diag = next(
        p for p in plugins_section.data.plugins if p.name == "diagnostic_probe"
    )
    assert probe_diag.draining is False
    assert plugins_section.status == "ok"

    assert await app_context.plugin_manager.unload_plugin_by_name("diagnostic_probe")
    assert not (
        await app_context.diagnostics.snapshot("plugin:diagnostic_probe:queue")
    ).sections
    report = await app_context.api.diagnostics.get_diagnostic_report({})
    assert report.snapshot.instance_id == app_context.diagnostics.instance_id


async def test_domain_transaction_failure_is_recorded_without_leaking_details(
    app_context,
):
    from bedrock_server_manager.error import StorageError

    service = app_context.diagnostics
    service.history.start()
    with pytest.raises(StorageError):
        async with app_context.storage.transaction():
            raise RuntimeError("secret=PRIVATE")
    await service.history.queue.join()
    history = await service.history.read(subsystem="storage")
    assert history.available and len(history.records) == 1
    assert history.records[0].outcome == "failed"
    assert "PRIVATE" not in history.model_dump_json()
    snapshot = await service.snapshot("storage")
    assert snapshot.sections[0].status == "degraded"
    assert snapshot.sections[0].data.active == 0


async def test_event_failure_history_preserves_correlation_without_payload(app_context):
    service = app_context.diagnostics
    service.history.start()

    async def failed_observer(envelope):
        raise TimeoutError("password=PRIVATE")

    app_context.events.subscribe("diagnostic_probe", failed_observer, observer=True)
    receipt = await app_context.events.emit(
        "diagnostic_probe", {"secret": "PRIVATE"}, public=True
    )
    assert receipt.status == "partial"
    await service.history.queue.join()
    history = await service.history.read(correlation_id=receipt.correlation_id)
    assert history.available and history.records
    assert history.records[0].error_type == "TimeoutError"
    assert "PRIVATE" not in history.model_dump_json()
    assert "secret" not in history.model_dump_json()


async def test_processes_diagnostics_metrics_and_unhealthy_tracking(app_context):
    await app_context.server_service.register_or_update_server(
        "proc_diag_test",
        installed_version="1.21.0.0",
        status="RUNNING",
        target_version="LATEST",
    )
    app_context.state.runtime.update_server_runtime(
        "proc_diag_test",
        running=True,
        pid=12345,
        cpu_percent=12.5,
        memory_mb=256.0,
        recovered_untracked=True,
        process_observed_at=time.time(),
    )
    snapshot = await app_context.diagnostics.snapshot("processes")
    assert len(snapshot.sections) == 1
    assert snapshot.sections[0].status == "degraded"
    assert any(
        issue.code == "process_command_unavailable"
        for issue in snapshot.sections[0].issues
    )
    proc_diag = snapshot.sections[0].data
    assert proc_diag.total_cpu_percent == 12.5
    assert proc_diag.total_memory_mb == 256.0
    assert proc_diag.untracked_recoveries_count == 1
    assert proc_diag.unhealthy_count >= 1

    entry = next(p for p in proc_diag.processes if p.server_name == "proc_diag_test")
    assert entry.cpu_percent == 12.5
    assert entry.memory_mb == 256.0
    assert entry.recovered_untracked is True
    assert entry.healthy is False
    # When recovered process flag is cleared and process matches expected stopped state
    app_context.state.runtime.update_server_runtime(
        "proc_diag_test", running=False, pid=None
    )
    await app_context.server_service.register_or_update_server(
        "proc_diag_test",
        installed_version="1.21.0.0",
        status="STOPPED",
        target_version="LATEST",
    )
    clean_snapshot = await app_context.diagnostics.snapshot("processes")
    assert clean_snapshot.sections[0].status == "ok"


async def test_process_totals_include_rows_beyond_detail_limit(app_context):
    from bedrock_server_manager.state.models import ServerConfigState

    for index in range(101):
        name = f"summary_{index:03}"
        app_context.state.servers.set(
            ServerConfigState(server_name=name, status="RUNNING")
        )
        app_context.state.runtime.update_server_runtime(
            name,
            running=True,
            pid=index + 1,
            command_available=True,
            process_owned=True,
            output_source="file",
            process_observed_at=time.time(),
            cpu_percent=1,
            memory_mb=2,
        )
    # The unhealthy survivor lies beyond the 100 detailed entries.
    app_context.state.runtime.update_server_runtime(
        "summary_100",
        command_available=False,
        process_owned=False,
        recovered_untracked=True,
        output_source="unknown",
    )
    snapshot = await app_context.diagnostics.snapshot("processes")
    data = snapshot.sections[0].data
    assert len(data.processes) == 100 and data.truncated
    assert data.total_cpu_percent == 101
    assert data.total_memory_mb == 202
    assert data.untracked_recoveries_count == 1
    assert data.command_unavailable_count == 1
    assert data.unhealthy_count == 1
    assert snapshot.sections[0].status == "degraded"


async def test_diagnostic_notifier_broadcasts_only_when_subscribed(app_context):
    manager = app_context.connection_manager
    service = app_context.diagnostics

    broadcasts = []

    async def mock_broadcast(topic, message, **kwargs):
        broadcasts.append((topic, message))
        return None

    manager.broadcast_to_topic = mock_broadcast

    # 1. No subscribers: notifier runs without broadcasting
    snapshot = await service.snapshot()
    assert service.notifier is not None
    await service.notifier(snapshot, "health_sample")
    assert broadcasts == []

    # 2. Add subscription for diagnostics
    manager.subscriptions["diagnostics"] = ["test_client"]
    await service.notifier(snapshot, "health_sample")
    assert len(broadcasts) == 1
    assert broadcasts[0][0] == "diagnostics"
    assert broadcasts[0][1]["type"] == "diagnostic_update"

    # 3. Add subscription for health
    broadcasts.clear()
    manager.subscriptions["health"] = ["test_client_2"]
    await service.notifier(snapshot, "health_transition")
    topics = [t for t, _ in broadcasts]
    assert "diagnostics" in topics
    assert "health" in topics
    health_msg = next(m for t, m in broadcasts if t == "health")
    assert health_msg["type"] == "health_update"

    # 4. Unchanged snapshot on regular tick does not re-broadcast
    broadcasts.clear()
    await service.notifier(snapshot, "tick")
    assert broadcasts == []

    # 5. Wildcard-only subscriber does not trigger diagnostics or health broadcasts
    manager.subscriptions.clear()
    manager.subscriptions["*"] = ["wildcard_client"]
    await service.notifier(snapshot, "health_transition")
    assert broadcasts == []


async def test_diagnostic_notifier_ignores_volatile_fields_and_detects_detail_changes(
    app_context,
):
    manager = app_context.connection_manager
    service = app_context.diagnostics
    broadcasts = []

    async def mock_broadcast(topic, message, **kwargs):
        broadcasts.append((topic, message))
        return None

    manager.broadcast_to_topic = mock_broadcast
    manager.subscriptions["diagnostics"] = ["diag_client"]

    base = await service.snapshot()
    await service.notifier(base, "health_sample")
    assert len(broadcasts) == 1

    # Timestamp/snapshot_id-only change should not re-broadcast on tick
    broadcasts.clear()
    same_content = base.model_copy(
        update={
            "collected_at": base.collected_at + 60.0,
            "snapshot_id": "different-snapshot-id",
        }
    )
    await service.notifier(same_content, "tick")
    assert broadcasts == []

    # Detail change with identical status must re-broadcast on tick
    updated_counts = {
        **base.summary.counts_by_status,
        "ok": base.summary.counts_by_status.get("ok", 0) + 1,
    }
    updated_summary = base.summary.model_copy(
        update={"counts_by_status": updated_counts}
    )
    changed_detail = base.model_copy(update={"summary": updated_summary})
    await service.notifier(changed_detail, "tick")
    assert len(broadcasts) == 1
    assert broadcasts[0][0] == "diagnostics"


async def test_backups_diagnostics_reuses_cache_while_server_locked_and_invalidates_on_activity(
    app_context, monkeypatch
):
    from bedrock_server_manager.backups.kernel.models import BackupHealth

    await app_context.server_service.register_or_update_server("srv_with_backup")
    await app_context.server_service.register_or_update_server("srv_without_backup")

    srv_with = app_context.get_server("srv_with_backup", require_installation=False)
    srv_without = app_context.get_server(
        "srv_without_backup", require_installation=False
    )

    with_calls = 0
    without_count = 0

    async def _health_with():
        nonlocal with_calls
        with_calls += 1
        return BackupHealth(count=2, total_bytes=2048, verification_interval_hours=0)

    async def _health_without():
        return BackupHealth(
            count=without_count,
            total_bytes=without_count * 512,
            verification_interval_hours=0,
        )

    monkeypatch.setattr(srv_with.backups, "backup_health", _health_with)
    monkeypatch.setattr(srv_without.backups, "backup_health", _health_without)

    # Initial snapshot sees 2 servers, 1 without backup -> degraded (backup_missing)
    snap1 = await app_context.diagnostics.snapshot("backups")
    sec1 = next(s for s in snap1.sections if s.name == "backups")
    assert sec1.status == "degraded"
    assert sec1.data.servers == 2
    assert sec1.data.without_backup == 1
    assert with_calls == 1

    # While srv_with_backup holds operation_lock, cached health is reused (no flip to ok)
    async with srv_with.operation_lock:
        snap2 = await app_context.diagnostics.snapshot("backups")
        sec2 = next(s for s in snap2.sections if s.name == "backups")
        assert sec2.status == "degraded"
        assert sec2.data.servers == 2
        assert sec2.data.without_backup == 1
        assert with_calls == 1

    # Emitting backup_activity invalidates the affected server's cached health immediately
    without_count = 1
    await app_context.events.emit(
        "backup_activity",
        {
            "server_name": "srv_without_backup",
            "backup_id": "new.bsmbackup",
            "action": "capture",
            "status": "completed",
        },
    )
    snap3 = await app_context.diagnostics.snapshot("backups")
    sec3 = next(s for s in snap3.sections if s.name == "backups")
    assert sec3.status == "ok"
    assert sec3.data.servers == 2
    assert sec3.data.without_backup == 0
