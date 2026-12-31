"""
Integration tests for the audit_log router endpoints.
"""

from httpx2 import AsyncClient

from bedrock_server_manager.context import AppContext
from bedrock_server_manager.db.models import User as UserModel


async def test_list_audit_logs_unauthorized(
    unauth_client: AsyncClient, test_admin_user
):
    """Test getting audit logs without authentication."""
    # Need to mock needs_setup because unauth_client doesn't create a user,
    # causing the auth middleware to trigger setup bypass.
    response = await unauth_client.get("/api/v1/audit-log/list")
    assert response.status_code == 401


async def test_list_audit_logs_forbidden(auth_client: AsyncClient):
    """Test getting audit logs with standard user permissions."""
    response = await auth_client.get("/api/v1/audit-log/list")
    assert response.status_code == 403


async def test_list_audit_logs_success(
    admin_auth_client: AsyncClient, app_context: AppContext, test_admin_user: UserModel
):
    """Test getting audit logs successfully with admin permissions."""
    from datetime import datetime, timezone

    from bedrock_server_manager.db.models import AuditLog

    async with app_context.storage.transaction() as session:
        session.add(
            AuditLog(
                user_id=int(test_admin_user.id),
                action="TEST_ACTION_1",
                details={"key": "value1"},
                timestamp=datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            )
        )
        session.add(
            AuditLog(
                user_id=int(test_admin_user.id),
                action="TEST_ACTION_2",
                details={"key": "value2"},
                timestamp=datetime(2026, 1, 1, 12, 0, 1, tzinfo=timezone.utc),
            )
        )

    response = await admin_auth_client.get("/api/v1/audit-log/list")
    assert response.status_code == 200

    data = response.json()
    assert len(data) >= 2

    # Check that our created logs are present
    actions = [log["action"] for log in data]
    assert "TEST_ACTION_1" in actions
    assert "TEST_ACTION_2" in actions

    # Check order (descending by timestamp)
    action_1_index = actions.index("TEST_ACTION_1")
    action_2_index = actions.index("TEST_ACTION_2")
    # 2 was created after 1, so it should be earlier in the list (lower index)
    assert action_2_index < action_1_index


async def test_audit_pages_are_bounded_and_ties_have_stable_order(
    admin_auth_client, app_context, test_admin_user
):
    from datetime import datetime, timezone

    from sqlalchemy import delete

    from bedrock_server_manager.db.models import AuditLog

    stamp = datetime.now(timezone.utc)
    async with app_context.storage.transaction() as session:
        await session.execute(delete(AuditLog))
        session.add_all(
            [
                AuditLog(
                    timestamp=stamp,
                    user_id=test_admin_user.id,
                    action=f"event-{i}",
                    details={},
                )
                for i in range(505)
            ]
        )
    default = await admin_auth_client.get("/api/v1/audit-log/list")
    assert len(default.json()) == 100
    first = (
        await admin_auth_client.get("/api/v1/audit-log/list?limit=500&offset=0")
    ).json()
    last = (
        await admin_auth_client.get("/api/v1/audit-log/list?limit=500&offset=500")
    ).json()
    assert len(first) == 500 and len(last) == 5
    ids = [row["id"] for row in first + last]
    assert len(set(ids)) == 505
    assert ids == sorted(ids, reverse=True)
    assert (
        await admin_auth_client.get("/api/v1/audit-log/list?limit=100&offset=505")
    ).json() == []
    for query in ("limit=0", "limit=501", "offset=-1"):
        assert (
            await admin_auth_client.get(f"/api/v1/audit-log/list?{query}")
        ).status_code == 422
