"""HTTP router tests for /api/v1/diagnostics endpoints."""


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
