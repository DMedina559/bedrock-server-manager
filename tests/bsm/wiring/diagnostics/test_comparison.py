"""Unit and HTTP tests for diagnostics snapshot comparison and /api/diagnostics/runs & /compare."""

from bedrock_server_manager.diagnostics.comparison import compare_snapshots
from bedrock_server_manager.diagnostics.models import (
    DiagnosticEnvironment,
    DiagnosticSection,
    DiagnosticSnapshot,
    DiagnosticSummary,
    PersistenceDiagnostics,
    PluginDiagnostic,
    PluginsDiagnostics,
    RegistryDiagnostics,
    StorageDiagnostics,
    TransportDiagnostics,
)


def _section(name: str, data, *, stale: bool = False, collected_at: float = 100.0):
    return DiagnosticSection(
        name=name,
        status="ok",
        stale=stale,
        collected_at=collected_at,
        data=data,
    )


def _snapshot(
    *,
    snapshot_id: str,
    instance_id: str = "inst-1",
    collected_at: float = 100.0,
    sections: list[DiagnosticSection] | None = None,
    summary: DiagnosticSummary | None = None,
) -> DiagnosticSnapshot:
    return DiagnosticSnapshot(
        snapshot_id=snapshot_id,
        instance_id=instance_id,
        collected_at=collected_at,
        summary=summary
        or DiagnosticSummary(status="ok", ready=True, counts_by_status={"ok": 1}),
        registry=RegistryDiagnostics(
            registered=0, pending=0, max_providers=10, max_providers_per_owner=5
        ),
        environment=DiagnosticEnvironment(
            backend_version="4.1.0",
            python_version="3.12",
            operating_system="Linux",
        ),
        persistence=PersistenceDiagnostics(
            queued=0,
            queue_limit=100,
            dropped=0,
            write_failures=0,
            accepting=True,
            history_limit=1000,
            retention_days=7,
        ),
        sections=sections or [],
    )


def test_compare_snapshots_same_instance_deltas_and_counter_reset():
    before = _snapshot(
        snapshot_id="s1",
        collected_at=100.0,
        sections=[
            _section(
                "storage",
                StorageDiagnostics(
                    attempts=10,
                    successes=9,
                    failures=1,
                    reload_active=False,
                    lock_waiters=0,
                ),
            ),
            _section(
                "plugins",
                PluginsDiagnostics(
                    plugins=[
                        PluginDiagnostic(
                            name="demo",
                            status="loaded",
                            generation=1,
                            active_tasks=0,
                            draining=False,
                            load_failures=0,
                            drain_failures=0,
                        )
                    ],
                    total=1,
                ),
            ),
        ],
    )
    after = _snapshot(
        snapshot_id="s2",
        collected_at=115.5,
        sections=[
            _section(
                "storage",
                StorageDiagnostics(
                    attempts=15,
                    successes=14,
                    failures=0,  # decreased counter -> counter_reset
                    reload_active=True,  # bool -> delta must be None
                    lock_waiters=2,
                ),
                stale=True,
                collected_at=115.5,
            ),
            _section(
                "plugins",
                PluginsDiagnostics(
                    plugins=[
                        PluginDiagnostic(
                            name="demo",
                            status="loaded",
                            generation=2,
                            active_tasks=0,
                            draining=False,
                            load_failures=1,
                            drain_failures=0,
                        )
                    ],
                    total=1,
                ),
                collected_at=115.5,
            ),
        ],
    )

    comp = compare_snapshots(before, after)
    assert comp.same_instance is True
    assert comp.elapsed_seconds == 15.5
    assert comp.truncated is False

    by_key = {(c.subsystem, c.field): c for c in comp.changes}
    assert by_key[("storage", "attempts")].delta == 5
    assert by_key[("storage", "attempts")].counter_reset is False
    assert by_key[("storage", "failures")].delta is None
    assert by_key[("storage", "failures")].counter_reset is True
    assert by_key[("storage", "reload_active")].delta is None
    assert by_key[("storage", "lock_waiters")].delta == 2
    assert by_key[("plugins", "plugins.demo.load_failures")].delta == 1


def test_compare_snapshots_cross_instance_and_out_of_order_suppress_deltas():
    s_early = _snapshot(
        snapshot_id="a",
        instance_id="inst-1",
        collected_at=200.0,
        sections=[
            _section(
                "transport",
                TransportDiagnostics(
                    connected_clients=1,
                    subscriptions=1,
                    topics=1,
                    successful_sends=10,
                ),
                collected_at=200.0,
            )
        ],
    )
    s_other = _snapshot(
        snapshot_id="b",
        instance_id="inst-2",
        collected_at=250.0,
        sections=[
            _section(
                "transport",
                TransportDiagnostics(
                    connected_clients=2,
                    subscriptions=2,
                    topics=1,
                    successful_sends=25,
                ),
                collected_at=250.0,
            )
        ],
    )
    cross = compare_snapshots(s_early, s_other)
    assert cross.same_instance is False
    assert cross.elapsed_seconds is None
    sends_change = next(c for c in cross.changes if c.field == "successful_sends")
    assert sends_change.delta is None
    assert sends_change.counter_reset is True

    # Out-of-order timestamps on same instance also suppress deltas
    s_older = _snapshot(
        snapshot_id="c",
        instance_id="inst-1",
        collected_at=150.0,
        sections=[
            _section(
                "transport",
                TransportDiagnostics(
                    connected_clients=1,
                    subscriptions=1,
                    topics=1,
                    successful_sends=20,
                ),
                collected_at=150.0,
            )
        ],
    )
    reversed_comp = compare_snapshots(s_early, s_older)
    assert reversed_comp.same_instance is True
    assert reversed_comp.elapsed_seconds is None
    rev_change = next(c for c in reversed_comp.changes if c.field == "successful_sends")
    assert rev_change.delta is None
    assert rev_change.counter_reset is True


def test_compare_snapshots_truncates_beyond_200_changes():
    plugins_before = [
        PluginDiagnostic(
            name=f"p{i:03d}",
            status="loaded",
            generation=1,
            active_tasks=0,
            draining=False,
            load_failures=0,
            drain_failures=0,
        )
        for i in range(60)
    ]
    plugins_after = [
        PluginDiagnostic(
            name=f"p{i:03d}",
            status="failed",
            generation=2,
            active_tasks=0,
            draining=True,
            load_failures=1,
            drain_failures=1,
        )
        for i in range(60)
    ]
    comp = compare_snapshots(
        _snapshot(
            snapshot_id="t1",
            sections=[
                _section(
                    "plugins",
                    PluginsDiagnostics(plugins=plugins_before, total=60),
                )
            ],
        ),
        _snapshot(
            snapshot_id="t2",
            collected_at=105.0,
            sections=[
                _section(
                    "plugins",
                    PluginsDiagnostics(plugins=plugins_after, total=60),
                    collected_at=105.0,
                )
            ],
        ),
    )
    assert comp.truncated is True
    assert len(comp.changes) == 200


async def test_diagnostics_runs_compare_and_unknown_subsystem_routes(
    admin_auth_client, auth_client, unauth_client
):
    assert (await unauth_client.get("/api/v1/diagnostics/runs")).status_code == 401
    assert (await auth_client.get("/api/v1/diagnostics/runs")).status_code == 403

    runs = await admin_auth_client.get("/api/v1/diagnostics/runs", params={"limit": 10})
    assert runs.status_code == 200, runs.text
    assert "runs" in runs.json()

    snap1 = (await admin_auth_client.get("/api/v1/diagnostics")).json()
    snap2 = (await admin_auth_client.get("/api/v1/diagnostics")).json()
    compared = await admin_auth_client.post(
        "/api/v1/diagnostics/compare",
        json={"before": snap1, "after": snap2},
    )
    assert compared.status_code == 200, compared.text
    body = compared.json()
    assert body["same_instance"] is True
    assert body["before_snapshot_id"] == snap1["snapshot_id"]
    assert body["after_snapshot_id"] == snap2["snapshot_id"]

    unknown = await admin_auth_client.get("/api/v1/diagnostics/nonexistent_subsystem")
    assert unknown.status_code == 404


async def test_health_sampler_lifecycle_transitions_and_errors():
    import pytest

    from bedrock_server_manager.diagnostics.models import (
        CollectionDiagnostics,
        DiagnosticSummary,
    )
    from bedrock_server_manager.diagnostics.sampling import HealthSampler

    telemetry = CollectionDiagnostics()
    recorded: list[dict] = []
    notified: list[str] = []
    health_state = ["ok"]

    async def collect():
        if health_state[0] == "boom":
            raise RuntimeError("collect failed")
        return _snapshot(
            snapshot_id="snap",
            instance_id="inst",
            collected_at=100.0,
            summary=DiagnosticSummary(
                status=health_state[0],
                ready=health_state[0] == "ok",
                counts_by_status={"ok": 1},
                findings=[],
            ),
            sections=[
                _section(
                    "storage",
                    StorageDiagnostics(),
                )
            ],
        )

    async def notifier(_snap, code):
        notified.append(code)
        if len(notified) == 2:
            raise RuntimeError("notifier error must be swallowed")

    disabled = HealthSampler(
        interval=None,
        collect=collect,
        record=lambda **kw: recorded.append(kw),
        instance_id="inst",
        telemetry=telemetry,
    )
    assert disabled.status == "disabled"

    sampler = HealthSampler(
        interval=60.0,
        collect=collect,
        record=lambda **kw: recorded.append(kw),
        instance_id="inst",
        telemetry=telemetry,
        notifier=notifier,
    )
    assert sampler.status == "not_started"

    # First sample -> health_sample
    await sampler.record_once()
    assert recorded[-1]["code"] == "health_sample"
    assert notified == ["health_sample"]
    assert telemetry.periodic_cycles == 1

    # Status change -> health_transition (notifier error swallowed)
    health_state[0] = "degraded"
    await sampler.record_once()
    assert recorded[-1]["code"] == "health_transition"
    assert notified == ["health_sample", "health_transition"]

    # Collect failure increments periodic_failures
    health_state[0] = "boom"
    with pytest.raises(RuntimeError, match="collect failed"):
        await sampler.record_once()
    assert telemetry.periodic_failures == 1
    assert telemetry.last_periodic_error_type == "RuntimeError"

    # Start / close lifecycle
    sampler.start()
    assert sampler.status == "running"
    await sampler.close()
    assert sampler.status == "stopped"


def test_recent_outcomes_bucketing_and_300s_rollover():
    from bedrock_server_manager.diagnostics.activity import RecentOutcomes

    now = [1000.0]
    outcomes = RecentOutcomes(clock=lambda: now[0])

    # Record failures, cancellations, timeouts, and ignored success in initial bucket
    outcomes.record("storage", "failed", "storage_timeout")
    outcomes.record("storage", "cancelled", "cancelled_by_user")
    outcomes.record("storage", "ok", "completed")
    outcomes.record("plugins", "failed", "load_error")

    snap1 = outcomes.snapshot()
    assert snap1.failures == 2
    assert snap1.cancelled == 1
    assert snap1.timeouts == 1
    assert snap1.by_subsystem["storage"].failed == 1
    assert snap1.by_subsystem["storage"].cancelled == 1
    assert snap1.by_subsystem["storage"].timeouts == 1
    assert snap1.by_subsystem["plugins"].failed == 1

    # Advance 150s (within 300s window): old bucket still counted alongside new bucket
    now[0] = 1150.0
    outcomes.record("plugins", "failed", "plugin_timeout")
    snap2 = outcomes.snapshot()
    assert snap2.failures == 3
    assert snap2.timeouts == 2

    # Advance past 300s from initial bucket (1000 -> 1310): initial bucket rolls off
    now[0] = 1310.0
    snap3 = outcomes.snapshot()
    assert snap3.failures == 1
    assert snap3.cancelled == 0
    assert snap3.timeouts == 1
    assert "storage" not in snap3.by_subsystem
    assert snap3.by_subsystem["plugins"].failed == 1
    assert snap3.by_subsystem["plugins"].timeouts == 1
