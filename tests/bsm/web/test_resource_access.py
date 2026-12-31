"""Credential and resource boundaries, including alternate transports and identity reuse."""

import hashlib
import time

import pytest
from fastapi import Security
from sqlalchemy import delete, select

from bedrock_server_manager.db.models import IntegrationToken, Server, User
from bedrock_server_manager.state.updates import AccountPatch
from bedrock_server_manager.web.deps.auth import get_current_user, require_permissions
from bedrock_server_manager.web.schemas import UserResponse
from bedrock_server_manager.web.security.access_policy import Permission
from tests.bsm.web.helpers import issue_token


@pytest.fixture
async def access_servers(app_context):
    for name in ("alpha", "beta"):
        await app_context.server_service.register_or_update_server(
            name, status="STOPPED"
        )
    async with app_context.storage.transaction() as session:
        return dict(
            (await session.execute(select(Server.server_name, Server.access_id))).all()
        )


@pytest.fixture
def scoped_test_routes(test_app):
    @test_app.get("/_resource/{server_name}")
    async def read(
        server_name: str,
        user=Security(require_permissions, scopes=[Permission.SERVERS_READ]),
    ):
        return {"server": server_name}

    @test_app.post("/_resource/{server_name}")
    async def control(
        server_name: str,
        user=Security(require_permissions, scopes=[Permission.SERVERS_LIFECYCLE]),
    ):
        return {"server": server_name}

    @test_app.get("/_legacy")
    async def legacy(user=Security(get_current_user)):
        return {"username": user.username}


async def issue(client, permissions=None, **options):
    return await issue_token(
        client,
        {
            "name": "Monitoring",
            "permissions": permissions
            or ["account:read", "servers:read", "tasks:read"],
            **options,
        },
    )


async def test_integration_token_scope_ceiling_secret_storage_and_legacy_isolation(
    admin_auth_client, app_context, access_servers, scoped_test_routes
):
    issued = await issue(admin_auth_client, server_ids=[access_servers["alpha"]])
    bearer = {"Authorization": f"Bearer {issued['token']}"}
    assert (
        await admin_auth_client.get("/_resource/alpha", headers=bearer)
    ).status_code == 200
    assert (
        await admin_auth_client.get("/_resource/beta", headers=bearer)
    ).status_code == 403
    denied = await admin_auth_client.post("/_resource/alpha", headers=bearer)
    assert denied.status_code == 403
    assert 'error="insufficient_scope"' in denied.headers["WWW-Authenticate"]
    for path in ("/_legacy", "/api/v1/account/tokens", "/api/v1/users/list"):
        assert (await admin_auth_client.get(path, headers=bearer)).status_code == 403
    assert (
        await admin_auth_client.post("/api/v1/auth/reauth", headers=bearer)
    ).status_code == 403
    account = (await admin_auth_client.get("/api/v1/account", headers=bearer)).json()
    assert account["credential_id"] == issued["credential"]["id"]
    assert account["permissions"] == ["account:read", "servers:read", "tasks:read"]
    assert set(account["server_permissions"]) == {access_servers["alpha"]}
    listing = await admin_auth_client.get("/api/v1/account/tokens")
    assert issued["token"] not in listing.text
    assert "digest" not in listing.text
    async with app_context.storage.transaction() as session:
        token = await session.get(IntegrationToken, issued["credential"]["id"])
        assert token.digest == hashlib.sha256(issued["token"].encode()).hexdigest()
        assert token.last_used_at is not None
    assert (
        await admin_auth_client.get(
            "/api/v1/account", headers={"Authorization": f"Bearer {issued['token']}x"}
        )
    ).status_code == 401


async def test_revoke_expire_and_role_ceiling(auth_client, app_context):
    forbidden = await auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Escalation", "permissions": ["users:manage"]},
    )
    assert forbidden.status_code in {403, 422}
    unknown = await auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Unknown", "permissions": ["not:registered"]},
    )
    assert unknown.status_code == 422
    issued = await issue(auth_client)
    bearer = {"Authorization": f"Bearer {issued['token']}"}
    assert (
        await auth_client.delete(f"/api/v1/account/tokens/{issued['credential']['id']}")
    ).status_code == 200
    assert (await auth_client.get("/api/v1/account", headers=bearer)).status_code == 401
    expired = await issue(auth_client)
    async with app_context.storage.transaction() as session:
        record = await session.get(IntegrationToken, expired["credential"]["id"])
        record.expires_at = int(time.time()) - 1
    assert (
        await auth_client.get(
            "/api/v1/account", headers={"Authorization": f"Bearer {expired['token']}"}
        )
    ).status_code == 401


async def test_assignments_filter_resources_and_do_not_elevate_roles(
    admin_auth_client, auth_client, test_user, access_servers, scoped_test_routes
):
    path = f"/api/v1/access/users/{test_user.id}/servers"
    before = (await auth_client.get("/api/v1/account")).json()["policy_revision"]
    response = await admin_auth_client.put(
        path,
        json={
            "mode": "assigned",
            "grants": [
                {
                    "server_id": access_servers["alpha"],
                    "permissions": ["servers:read", "servers:lifecycle"],
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    assert (await auth_client.get("/_resource/alpha")).status_code == 200
    assert (await auth_client.get("/_resource/beta")).status_code == 403
    assert (await auth_client.post("/_resource/alpha")).status_code == 403
    visible = (await auth_client.get("/api/v1/access/servers")).json()
    assert [server["name"] for server in visible] == ["alpha"]
    account = (await auth_client.get("/api/v1/account")).json()
    assert account["policy_revision"] != before
    assert account["server_access"] == "assigned"
    assert (
        "servers:lifecycle"
        not in account["server_permissions"][access_servers["alpha"]]
    )
    assert (
        await auth_client.put(path, json={"mode": "all", "grants": []})
    ).status_code == 403


async def test_server_deletion_never_transfers_grants_to_recreated_name(
    admin_auth_client,
    auth_client,
    test_user,
    app_context,
    access_servers,
    scoped_test_routes,
):
    path = f"/api/v1/access/users/{test_user.id}/servers"
    assert (
        await admin_auth_client.put(
            path,
            json={
                "mode": "assigned",
                "grants": [
                    {
                        "server_id": access_servers["alpha"],
                        "permissions": ["servers:read"],
                    }
                ],
            },
        )
    ).status_code == 200
    async with app_context.storage.transaction() as session:
        await session.execute(delete(Server).where(Server.server_name == "alpha"))
        session.add(Server(server_name="alpha"))
    assert (await auth_client.get("/_resource/alpha")).status_code == 403


async def test_user_identity_reuse_does_not_transfer_token_or_new_session(
    auth_client, test_user, app_context
):
    issued = await issue(auth_client)
    async with app_context.storage.transaction() as session:
        from sqlalchemy import update

        from bedrock_server_manager.db.models import AuditLog

        await session.execute(
            update(AuditLog)
            .where(AuditLog.user_id == test_user.id)
            .values(user_id=None)
        )
        await session.execute(delete(User).where(User.id == test_user.id))
        session.add(
            User(
                id=test_user.id,
                username=test_user.username,
                role="admin",
                is_active=True,
                hashed_password=test_user.hashed_password,
            )
        )
    assert (
        await auth_client.get(
            "/api/v1/account", headers={"Authorization": f"Bearer {issued['token']}"}
        )
    ).status_code == 401
    assert (await auth_client.get("/api/v1/account")).status_code == 401


async def test_task_reads_do_not_cross_integration_credentials(
    admin_auth_client, app_context
):
    first = await issue(admin_auth_client)
    second = await issue(admin_auth_client)
    from bedrock_server_manager.web.security.authorization import current_authorization

    user = UserResponse(id=1, username="adminuser", role="admin", is_active=True)
    # Use the authenticated owner returned by the API, independent of fixture IDs.
    user = UserResponse.model_validate(
        {
            key: value
            for key, value in (await admin_auth_client.get("/api/v1/account"))
            .json()
            .items()
            if key in UserResponse.model_fields
        }
    )
    authorization = await app_context.access_service.snapshot(
        user, first["credential"]["id"]
    )

    async def completed():
        return {"status": "success"}

    ticket = current_authorization.set(authorization)
    try:
        identifier = await app_context.task_manager.run_task(
            completed, username=user.username
        )
    finally:
        current_authorization.reset(ticket)
    assert (
        await admin_auth_client.get(
            f"/api/v1/tasks/status/{identifier}",
            headers={"Authorization": f"Bearer {first['token']}"},
        )
    ).status_code == 200
    assert (
        await admin_auth_client.get(
            f"/api/v1/tasks/status/{identifier}",
            headers={"Authorization": f"Bearer {second['token']}"},
        )
    ).status_code == 404


@pytest.mark.parametrize("header_auth", [False, True])
async def test_websocket_token_topics_and_revocation(
    admin_auth_client, websocket_client, app_context, access_servers, header_auth
):
    import json

    from websockets.exceptions import ConnectionClosed

    issued = await issue(
        admin_auth_client,
        permissions=["account:read", "servers:read"],
        server_ids=[access_servers["alpha"]],
    )
    headers = {"Authorization": f"Bearer {issued['token']}"} if header_auth else {}
    frame = {"action": "authenticate"}
    if not header_auth:
        frame["token"] = issued["token"]
    async with websocket_client(additional_headers=headers) as socket:
        await socket.send(json.dumps(frame))
        assert json.loads(await socket.recv())["status"] == "success"
        for topic, expected in (
            ("resource-monitor:alpha", "success"),
            ("resource-monitor:beta", "error"),
            ("app_log", "error"),
            ("*", "error"),
            ("plugin:unknown", "error"),
        ):
            await socket.send(json.dumps({"action": "subscribe", "topic": topic}))
            assert json.loads(await socket.recv())["status"] == expected
        await admin_auth_client.delete(
            f"/api/v1/account/tokens/{issued['credential']['id']}"
        )
        assert json.loads(await socket.recv())["type"] == "access_changed"
        with pytest.raises(ConnectionClosed):
            await socket.recv()


async def test_policy_revision_changes_when_plugin_grants_change(
    auth_client, app_context
):
    before = (await auth_client.get("/api/v1/account")).json()
    policy = app_context.plugin_manager.access_policy
    policy.register("access_test", "plugin:access_test:read", "Read plugin", ["user"])
    after = (await auth_client.get("/api/v1/account")).json()
    assert before["policy_revision"] != after["policy_revision"]
    assert "plugin:access_test:read" in after["permissions"]
    policy.remove_owner("access_test")
    assert (
        "plugin:access_test:read"
        not in (await auth_client.get("/api/v1/account")).json()["permissions"]
    )


async def test_token_tracks_role_and_assignment_changes(
    admin_auth_client, app_context, access_servers, scoped_test_routes
):
    issued = await issue(
        admin_auth_client,
        permissions=[
            "account:read",
            "servers:read",
            "servers:lifecycle",
            "settings:read",
        ],
    )
    bearer = {"Authorization": f"Bearer {issued['token']}"}
    assert (
        await admin_auth_client.post("/_resource/alpha", headers=bearer)
    ).status_code == 200
    owner = (await admin_auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as session:
        record = await session.get(User, owner["id"])
        record.role = "user"
    assert (
        await admin_auth_client.post("/_resource/alpha", headers=bearer)
    ).status_code == 403
    assert (
        await admin_auth_client.get("/_resource/alpha", headers=bearer)
    ).status_code == 200


async def test_server_limited_token_cannot_read_global_credentials(
    admin_auth_client, access_servers
):
    issued = await issue(
        admin_auth_client,
        permissions=["account:read", "servers:read", "settings:read"],
        server_ids=[access_servers["alpha"]],
    )
    bearer = {"Authorization": f"Bearer {issued['token']}"}
    account = (await admin_auth_client.get("/api/v1/account", headers=bearer)).json()
    assert "settings:read" not in account["permissions"]
    assert "credentials:read" not in account["permissions"]
    # Actual global routes remain guarded even though the owning account is admin.
    response = await admin_auth_client.get("/api/v1/credentials/host", headers=bearer)
    assert response.status_code == 403


async def test_task_results_follow_current_server_grants(
    admin_auth_client, auth_client, test_user, app_context, access_servers
):
    from bedrock_server_manager.web.security.authorization import (
        current_authorization,
        operation_permissions,
    )

    owner = UserResponse.model_validate(
        {
            key: value
            for key, value in (await auth_client.get("/api/v1/account")).json().items()
            if key in UserResponse.model_fields
        }
    )
    authorization = await app_context.access_service.snapshot(owner)

    async def completed(**kwargs):
        return {"status": "success"}

    ticket = current_authorization.set(authorization)
    permissions = operation_permissions.set(frozenset({"servers:read"}))
    try:
        task_id = await app_context.task_manager.run_task(
            completed,
            username=owner.username,
            server_name="alpha",
            app_context=app_context,
        )
    finally:
        current_authorization.reset(ticket)
        operation_permissions.reset(permissions)
    assert (
        app_context.task_manager.tasks[task_id].access_server_id
        == access_servers["alpha"]
    )
    path = f"/api/v1/access/users/{test_user.id}/servers"
    assert (
        await admin_auth_client.put(
            path,
            json={
                "mode": "assigned",
                "grants": [
                    {
                        "server_id": access_servers["alpha"],
                        "permissions": ["servers:read"],
                    }
                ],
            },
        )
    ).status_code == 200
    assert (await auth_client.get(f"/api/v1/tasks/status/{task_id}")).status_code == 200
    assert (
        await admin_auth_client.put(path, json={"mode": "assigned", "grants": []})
    ).status_code == 200
    assert (await auth_client.get(f"/api/v1/tasks/status/{task_id}")).status_code == 404


async def test_nonexpiring_tokens_remain_revocable_and_rotation_preserves_no_deadline(
    admin_auth_client, app_context, monkeypatch
):
    from types import SimpleNamespace

    import bedrock_server_manager.services.auth.access_service as access_module

    issued = await issue(admin_auth_client, expires_in_days=None)
    identifier = issued["credential"]["id"]
    assert issued["credential"]["expires_at"] is None
    async with app_context.storage.transaction() as session:
        original = await session.get(IntegrationToken, identifier)
        assert original.expires_at is None
        for index in range(99):
            session.add(
                IntegrationToken(
                    id=f"{index:032x}",
                    owner_id=original.owner_id,
                    name="unused",
                    digest=f"{index:064x}",
                    permissions=["account:read"],
                    server_ids=None,
                    created_at=1,
                    expires_at=None,
                )
            )
    limited = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={
            "name": "over limit",
            "permissions": ["account:read"],
            "expires_in_days": None,
        },
    )
    assert limited.status_code == 409
    with monkeypatch.context() as future:
        future.setattr(
            access_module,
            "time",
            SimpleNamespace(time=lambda: time.time() + 400 * 86400),
        )
        assert (
            await app_context.access_service.authenticate(issued["token"]) is not None
        )
        account = await admin_auth_client.get(
            "/api/v1/account", headers={"Authorization": f"Bearer {issued['token']}"}
        )
        assert account.status_code == 200
    rotated = await admin_auth_client.post(
        f"/api/v1/account/tokens/{identifier}/rotate"
    )
    assert rotated.status_code == 200, rotated.text
    replacement = rotated.json()
    assert replacement["credential"]["expires_at"] is None
    audit_resp = await admin_auth_client.get("/api/v1/audit-log/list")
    assert audit_resp.status_code == 200
    rotation_events = [
        log
        for log in audit_resp.json()
        if log["action"] == "rotate_integration_token"
        and log["details"].get("token_id") == replacement["credential"]["id"]
    ]
    assert len(rotation_events) == 1
    event = rotation_events[0]
    assert event["details"].get("previous_id") == identifier
    assert event["details"].get("name") == "Monitoring"
    # Ensure neither token secrets nor digests are leaked in audit records
    assert issued["token"] not in str(event)
    assert replacement["token"] not in str(event)
    assert "digest" not in event["details"]
    assert await app_context.access_service.authenticate(issued["token"]) is None
    assert (
        await admin_auth_client.delete(
            f"/api/v1/account/tokens/{replacement['credential']['id']}"
        )
    ).status_code == 200
    assert await app_context.access_service.authenticate(replacement["token"]) is None


async def test_integration_token_can_inspect_its_own_safe_identity_metadata(
    admin_auth_client,
):
    for expiry in (None, 3):
        issued = await issue(
            admin_auth_client, permissions=["account:read"], expires_in_days=expiry
        )
        headers = {"Authorization": f"Bearer {issued['token']}"}
        response = await admin_auth_client.get("/api/v1/account", headers=headers)
        assert response.status_code == 200, response.text
        account = response.json()
        assert account["credential_id"] == issued["credential"]["id"]
        assert account["credential_name"] == "Monitoring"
        assert account["credential_expires_at"] == issued["credential"]["expires_at"]
        assert account["permissions"] == ["account:read"]
        assert issued["token"] not in response.text
        assert (
            await admin_auth_client.get("/api/v1/account/tokens", headers=headers)
        ).status_code == 403


async def test_scheduler_permissions_and_resource_boundaries(
    admin_auth_client, access_servers
):
    # 1. Unrestricted token with scheduler:read lists schedules successfully
    read_only = await issue(
        admin_auth_client,
        name="Scheduler Reader",
        permissions=["account:read", "scheduler:read"],
    )
    headers = {"Authorization": f"Bearer {read_only['token']}"}
    res = await admin_auth_client.get("/api/v1/scheduler/schedules", headers=headers)
    assert res.status_code == 200, res.text

    # 2. Scheduler read-only token is denied on all mutation operations
    save_res = await admin_auth_client.put(
        "/api/v1/scheduler/schedules/sched-test",
        headers=headers,
        json={
            "task_type": "backup",
            "schedule": "0 0 * * *",
            "enabled": True,
            "target": "all",
            "retention": 3,
        },
    )
    assert save_res.status_code == 403

    del_res = await admin_auth_client.delete(
        "/api/v1/scheduler/schedules/sched-test", headers=headers
    )
    assert del_res.status_code == 403

    ctrl_res = await admin_auth_client.post(
        "/api/v1/scheduler/schedules/sched-test/action",
        headers=headers,
        json={"action": "run_now"},
    )
    assert ctrl_res.status_code == 403

    # 3. Token lacking scheduler:read cannot list schedules
    no_scheduler = await issue(
        admin_auth_client,
        name="No Scheduler",
        permissions=["account:read", "servers:read"],
    )
    no_sched_headers = {"Authorization": f"Bearer {no_scheduler['token']}"}
    denied = await admin_auth_client.get(
        "/api/v1/scheduler/schedules", headers=no_sched_headers
    )
    assert denied.status_code == 403

    # 4. Server-restricted token cannot access global scheduler endpoint
    server_restricted = await issue(
        admin_auth_client,
        name="Restricted Scheduler",
        permissions=["account:read", "scheduler:read", "servers:read"],
        server_ids=[access_servers["alpha"]],
    )
    restricted_headers = {"Authorization": f"Bearer {server_restricted['token']}"}
    # Denied without query parameter
    assert (
        await admin_auth_client.get(
            "/api/v1/scheduler/schedules", headers=restricted_headers
        )
    ).status_code == 403
    # Denied with server_name query parameter (query param does not bypass resource boundaries)
    assert (
        await admin_auth_client.get(
            "/api/v1/scheduler/schedules?server_name=alpha", headers=restricted_headers
        )
    ).status_code == 403


async def test_token_owner_reduced_role_invalidates_delegated_capability(
    admin_auth_client, app_context, test_admin_user, db_session, password_hashes
):
    # Create a second admin so demoting test_admin_user does not fail the last-admin guard
    second_admin = User(
        username="admin2_guard",
        hashed_password=password_hashes["admin"],
        role="admin",
        is_active=True,
    )
    db_session.add(second_admin)
    await db_session.commit()

    # Issue unrestricted token with scheduler:read
    issued = await issue(
        admin_auth_client,
        name="Admin Scheduler Token",
        permissions=["account:read", "scheduler:read"],
    )
    headers = {"Authorization": f"Bearer {issued['token']}"}

    # Verify token initially succeeds
    res1 = await admin_auth_client.get("/api/v1/scheduler/schedules", headers=headers)
    assert res1.status_code == 200

    # Reduce owner's role to moderator (moderators lack scheduler:read)
    await app_context.user_service.update_account(
        action="role",
        user_id=test_admin_user.id,
        values=AccountPatch(role="moderator"),
        actor_id=test_admin_user.id,
    )

    # Subsequent request using the previously issued token loses the capability
    res2 = await admin_auth_client.get("/api/v1/scheduler/schedules", headers=headers)
    assert res2.status_code == 403


async def test_process_inspection_requires_scope_and_server_access(
    admin_auth_client, app_context, access_servers
):
    # Registered offline servers need no executable to test authorization; the
    # endpoint requires installation only after its resource checks have passed.
    reader = await issue(
        admin_auth_client,
        permissions=["servers:read"],
        server_ids=[access_servers["alpha"]],
    )
    assert (
        await admin_auth_client.get(
            "/api/v1/server/alpha/process",
            headers={"Authorization": f"Bearer {reader['token']}"},
        )
    ).status_code == 403
    inspector = await issue(
        admin_auth_client,
        permissions=["servers:inspect"],
        server_ids=[access_servers["alpha"]],
    )
    assert (
        await admin_auth_client.get(
            "/api/v1/server/beta/process",
            headers={"Authorization": f"Bearer {inspector['token']}"},
        )
    ).status_code == 403


async def test_process_inspection_returns_dedicated_response(
    admin_auth_client, real_bedrock_server
):
    name = real_bedrock_server.server_name
    response = await admin_auth_client.get(f"/api/v1/server/{name}/process")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["server_name"] == name
    assert data["process"]["running"] is False
    assert set(data["process"]["output"]) == {
        "source",
        "available",
        "error",
        "queued_bytes",
        "dropped_bytes",
    }
    assert "player_count" not in data["process"]


async def test_server_scoped_plugin_permissions_and_health_topic(
    admin_auth_client, app_context, access_servers, test_user
):
    policy = app_context.plugin_manager.access_policy
    policy.register(
        "srv_plugin",
        "plugin:srv_plugin:inspect",
        "Inspect server plugin",
        ["user", "moderator", "admin"],
        server_scoped=True,
    )
    policy.register(
        "srv_plugin",
        "plugin:srv_plugin:global",
        "Global plugin action",
        ["user", "moderator", "admin"],
        server_scoped=False,
    )
    try:
        assert "plugin:srv_plugin:inspect" in policy.server_permissions
        assert "plugin:srv_plugin:global" not in policy.server_permissions

        # Server-scoped token retains server_scoped plugin permission but strips global plugin permission
        issued = await issue(
            admin_auth_client,
            permissions=[
                "account:read",
                "servers:read",
                "health:read",
                "plugin:srv_plugin:inspect",
                "plugin:srv_plugin:global",
            ],
            server_ids=[access_servers["alpha"]],
        )
        headers = {"Authorization": f"Bearer {issued['token']}"}
        account = (
            await admin_auth_client.get("/api/v1/account", headers=headers)
        ).json()
        assert "plugin:srv_plugin:inspect" in account["permissions"]
        assert "plugin:srv_plugin:global" not in account["permissions"]
        assert (
            "plugin:srv_plugin:inspect"
            in account["server_permissions"][access_servers["alpha"]]
        )
        assert (
            "account:read" not in account["server_permissions"][access_servers["alpha"]]
        )
        assert (
            "health:read" not in account["server_permissions"][access_servers["alpha"]]
        )

        # Policy and server access catalog include server_scoped plugin permissions
        policy_data = (await admin_auth_client.get("/api/v1/access/policy")).json()
        assert "plugin:srv_plugin:inspect" in policy_data["server_permissions"]
        servers_data = (await admin_auth_client.get("/api/v1/access/servers")).json()
        alpha_entry = next(
            s for s in servers_data if s["id"] == access_servers["alpha"]
        )
        assert "plugin:srv_plugin:inspect" in alpha_entry["permissions"]

        # User server assignment accepts server-scoped plugin permission
        path = f"/api/v1/access/users/{test_user.id}/servers"
        assign_res = await admin_auth_client.put(
            path,
            json={
                "mode": "assigned",
                "grants": [
                    {
                        "server_id": access_servers["alpha"],
                        "permissions": ["servers:read", "plugin:srv_plugin:inspect"],
                    }
                ],
            },
        )
        assert assign_res.status_code == 200, assign_res.text

        # Token with health:read can subscribe to health and application-health topics
        unrestricted_health = await issue(
            admin_auth_client,
            permissions=["account:read", "health:read"],
        )
        auth_snap = (
            await app_context.access_service.authenticate(unrestricted_health["token"])
        )[1]
        assert await app_context.access_service.topic_allowed(auth_snap, "health")
        assert await app_context.access_service.topic_allowed(
            auth_snap, "application-health"
        )

        no_health = await issue(
            admin_auth_client,
            permissions=["account:read"],
        )
        no_health_snap = (
            await app_context.access_service.authenticate(no_health["token"])
        )[1]
        assert not await app_context.access_service.topic_allowed(
            no_health_snap, "health"
        )
    finally:
        policy.remove_owner("srv_plugin")
