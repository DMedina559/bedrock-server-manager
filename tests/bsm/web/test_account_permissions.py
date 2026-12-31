"""Tests for selectable account permissions, previews, lockout guards, and invitations."""

import pytest
from sqlalchemy import select

from bedrock_server_manager.db.models import Server, User
from bedrock_server_manager.web.security.access_policy import Permission
from bedrock_server_manager.web.security.auth import get_password_hash


async def _login(client, username: str, password: str) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/token",
        data={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_account_permissions_crud_preview_and_enforcement(
    admin_auth_client, unauth_client, app_context
):
    async with app_context.storage.transaction() as session:
        member = User(
            username="perm_member",
            hashed_password=get_password_hash("UserPass123!@#"),
            role="user",
            is_active=True,
        )
        session.add(member)
        await session.flush()
        member_id = member.id

    # Default mode is role
    res = await admin_auth_client.get(f"/api/v1/access/users/{member_id}/permissions")
    assert res.status_code == 200
    body = res.json()
    assert body["mode"] == "role"
    assert body["role"] == "user"
    assert Permission.SERVERS_LIFECYCLE not in body["effective_permissions"]

    # Preview custom permissions
    preview_res = await admin_auth_client.post(
        f"/api/v1/access/users/{member_id}/permissions/preview",
        json={
            "mode": "custom",
            "permissions": [Permission.SERVERS_READ, Permission.SERVERS_LIFECYCLE],
        },
    )
    assert preview_res.status_code == 200
    preview = preview_res.json()
    assert Permission.SERVERS_LIFECYCLE in preview["effective_permissions"]
    assert Permission.ACCOUNT_READ in preview["effective_permissions"]
    assert preview["unavailable_permissions"] == []

    # Apply custom permissions (granting servers:lifecycle to a role=user account)
    set_res = await admin_auth_client.put(
        f"/api/v1/access/users/{member_id}/permissions",
        json={
            "mode": "custom",
            "permissions": [Permission.SERVERS_READ, Permission.SERVERS_LIFECYCLE],
        },
    )
    assert set_res.status_code == 200
    updated = set_res.json()
    assert updated["mode"] == "custom"
    assert Permission.SERVERS_LIFECYCLE in updated["effective_permissions"]
    assert Permission.ACCOUNT_READ in updated["effective_permissions"]

    # Users list exposes permission_mode="custom"
    users_res = await admin_auth_client.get("/api/v1/users/list")
    assert users_res.status_code == 200
    member_entry = next(u for u in users_res.json() if u["id"] == member_id)
    assert member_entry["permission_mode"] == "custom"

    # Member's own /api/account reflects custom permissions and mode
    member_headers = await _login(unauth_client, "perm_member", "UserPass123!@#")
    acct_res = await unauth_client.get("/api/v1/account", headers=member_headers)
    assert acct_res.status_code == 200
    acct = acct_res.json()
    assert acct["permission_mode"] == "custom"
    assert Permission.SERVERS_LIFECYCLE in acct["permissions"]

    # Reset back to role mode
    reset_res = await admin_auth_client.put(
        f"/api/v1/access/users/{member_id}/permissions",
        json={"mode": "role", "permissions": []},
    )
    assert reset_res.status_code == 200
    assert reset_res.json()["mode"] == "role"
    assert Permission.SERVERS_LIFECYCLE not in reset_res.json()["effective_permissions"]


@pytest.mark.asyncio
async def test_self_edit_and_unknown_permissions_rejected(
    admin_auth_client, test_admin_user, test_user
):
    # Cannot edit own permissions
    self_res = await admin_auth_client.put(
        f"/api/v1/access/users/{test_admin_user.id}/permissions",
        json={"mode": "custom", "permissions": [Permission.ACCOUNT_READ]},
    )
    assert self_res.status_code == 409

    # Unknown permissions rejected with 422
    bad_res = await admin_auth_client.put(
        f"/api/v1/access/users/{test_user.id}/permissions",
        json={"mode": "custom", "permissions": ["not:a:real:permission"]},
    )
    assert bad_res.status_code == 422


@pytest.mark.asyncio
async def test_last_admin_lockout_guard_and_role_change_reset(
    admin_auth_client, app_context
):
    # Create a second active admin
    async with app_context.storage.transaction() as session:
        second_admin = User(
            username="second_admin",
            hashed_password=get_password_hash("AdminPass2!@#"),
            role="admin",
            is_active=True,
        )
        session.add(second_admin)
        await session.flush()
        second_admin_id = second_admin.id

    # Restrict second_admin to non-admin permissions -> allowed because primary admin still has full admin
    res = await admin_auth_client.put(
        f"/api/v1/access/users/{second_admin_id}/permissions",
        json={"mode": "custom", "permissions": [Permission.SERVERS_READ]},
    )
    assert res.status_code == 200
    assert res.json()["mode"] == "custom"

    # Now primary admin is the ONLY active admin holding users:manage + access:manage.
    # Attempting to demote or disable primary admin via another actor would fail; test via UserService directly
    primary_id = (await admin_auth_client.get("/api/v1/account")).json()["id"]
    with pytest.raises(Exception, match="last active admin"):
        await app_context.user_service.update_account(
            action="role",
            user_id=primary_id,
            values={"role": "moderator"},
        )

    # Changing second_admin's role resets permission_mode back to "role"
    role_res = await admin_auth_client.post(
        f"/api/v1/users/{second_admin_id}/role",
        json={"role": "moderator"},
    )
    assert role_res.status_code == 200
    perm_res = await admin_auth_client.get(
        f"/api/v1/access/users/{second_admin_id}/permissions"
    )
    assert perm_res.status_code == 200
    assert perm_res.json()["mode"] == "role"


@pytest.mark.asyncio
async def test_server_access_preview_uses_custom_account_permissions(
    admin_auth_client, test_user, app_context
):
    await app_context.server_service.register_or_update_server(
        "alpha", status="STOPPED"
    )
    async with app_context.storage.transaction() as session:
        server_id = await session.scalar(
            select(Server.access_id).where(Server.server_name == "alpha")
        )
    assert server_id is not None

    # Grant custom servers:lifecycle to test_user (role=user doesn't normally have it)
    set_res = await admin_auth_client.put(
        f"/api/v1/access/users/{test_user.id}/permissions",
        json={
            "mode": "custom",
            "permissions": [Permission.SERVERS_READ, Permission.SERVERS_LIFECYCLE],
        },
    )
    assert set_res.status_code == 200

    # Preview per-server grant -> servers:lifecycle should now be effective!
    preview = await admin_auth_client.post(
        f"/api/v1/access/users/{test_user.id}/servers/preview",
        json={
            "mode": "assigned",
            "grants": [
                {
                    "server_id": server_id,
                    "permissions": [
                        Permission.SERVERS_READ,
                        Permission.SERVERS_LIFECYCLE,
                    ],
                }
            ],
        },
    )
    assert preview.status_code == 200
    data = preview.json()
    assert Permission.SERVERS_LIFECYCLE in data["server_permissions"][server_id]
    assert data["unavailable_permissions"] == []


@pytest.mark.asyncio
async def test_invitation_with_custom_permissions_applied_on_register(
    admin_auth_client, unauth_client
):
    gen = await admin_auth_client.post(
        "/api/v1/register/generate-token",
        json={
            "role": "user",
            "permission_mode": "custom",
            "permissions": [Permission.SERVERS_READ, Permission.SERVERS_COMMAND],
        },
    )
    assert gen.status_code == 200, gen.text
    url = gen.json()["registration_url"]
    token = url.rstrip("/").split("/")[-1]

    reg = await unauth_client.post(
        f"/api/v1/register/{token}",
        json={"username": "invited_custom", "password": "CustomUser123!@#"},
    )
    assert reg.status_code == 200, reg.text

    headers = await _login(unauth_client, "invited_custom", "CustomUser123!@#")
    acct = await unauth_client.get("/api/v1/account", headers=headers)
    assert acct.status_code == 200
    data = acct.json()
    assert data["role"] == "user"
    assert data["permission_mode"] == "custom"
    assert Permission.SERVERS_COMMAND in data["permissions"]
    assert Permission.ACCOUNT_READ in data["permissions"]
    assert Permission.SERVERS_LIFECYCLE not in data["permissions"]


@pytest.mark.asyncio
async def test_delegation_ceiling_prevents_granting_unheld_permissions(
    admin_auth_client, unauth_client, test_user, app_context
):
    # Give test_user access:manage + users:manage + servers:read, but NOT settings:write
    grant = await admin_auth_client.put(
        f"/api/v1/access/users/{test_user.id}/permissions",
        json={
            "mode": "custom",
            "permissions": [
                Permission.ACCESS_MANAGE,
                Permission.USERS_MANAGE,
                Permission.SERVERS_READ,
            ],
        },
    )
    assert grant.status_code == 200, grant.text

    # Create a target user
    target_reg = await admin_auth_client.post(
        "/api/v1/register/generate-token", json={"role": "user"}
    )
    token = target_reg.json()["registration_url"].rstrip("/").split("/")[-1]
    await unauth_client.post(
        f"/api/v1/register/{token}",
        json={"username": "target_user", "password": "TargetUser123!@#"},
    )
    users = await app_context.user_service.list_users()
    target = next(u for u in users if u.username == "target_user")

    headers = await _login(unauth_client, test_user.username, "testpassword")

    # Trying to grant settings:manage (which test_user does not hold) must fail with 403
    escalate = await unauth_client.put(
        f"/api/v1/access/users/{target.id}/permissions",
        headers=headers,
        json={
            "mode": "custom",
            "permissions": [Permission.SERVERS_READ, Permission.SETTINGS_MANAGE],
        },
    )
    assert escalate.status_code == 403

    # Same ceiling applies to custom invitation tokens
    escalate_invite = await unauth_client.post(
        "/api/v1/register/generate-token",
        headers=headers,
        json={
            "role": "user",
            "permission_mode": "custom",
            "permissions": [Permission.SERVERS_READ, Permission.SETTINGS_MANAGE],
        },
    )
    assert escalate_invite.status_code == 403


@pytest.mark.asyncio
async def test_custom_privileged_permissions_require_mfa_when_enforced(
    admin_auth_client, unauth_client, test_user, app_context
):
    grant = await admin_auth_client.put(
        f"/api/v1/access/users/{test_user.id}/permissions",
        json={
            "mode": "custom",
            "permissions": [Permission.USERS_MANAGE, Permission.SERVERS_READ],
        },
    )
    assert grant.status_code == 200, grant.text

    await app_context.settings.set("security.require_admin_mfa", True)
    try:
        headers = await _login(unauth_client, test_user.username, "testpassword")
        acct = await unauth_client.get("/api/v1/account", headers=headers)
        assert acct.status_code == 200
        data = acct.json()
        assert Permission.USERS_MANAGE not in data["permissions"]
        assert Permission.SERVERS_READ not in data["permissions"]
        assert Permission.ACCOUNT_READ in data["permissions"]
        assert Permission.SESSIONS_MANAGE in data["permissions"]
    finally:
        await app_context.settings.set("security.require_admin_mfa", False)


@pytest.mark.asyncio
async def test_role_mode_delegation_ceiling_and_credential_cap(
    admin_auth_client, unauth_client, test_user, app_context
):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from bedrock_server_manager.web.schemas.access import SetAccountPermissions
    from bedrock_server_manager.web.security.authorization import (
        PERSONAL_PERMISSIONS,
        Authorization,
        current_authorization,
    )

    # Give test_user access:manage + servers:read (NOT full admin)
    grant = await admin_auth_client.put(
        f"/api/v1/access/users/{test_user.id}/permissions",
        json={
            "mode": "custom",
            "permissions": [Permission.ACCESS_MANAGE, Permission.SERVERS_READ],
        },
    )
    assert grant.status_code == 200, grant.text

    # Create a second admin and restrict it to custom mode
    reg = await admin_auth_client.post(
        "/api/v1/register/generate-token", json={"role": "admin"}
    )
    token = reg.json()["registration_url"].rstrip("/").split("/")[-1]
    await unauth_client.post(
        f"/api/v1/register/{token}",
        json={"username": "restricted_admin", "password": "RestrictedAdmin123!@#"},
    )
    users = await app_context.user_service.list_users()
    target_admin = next(u for u in users if u.username == "restricted_admin")
    restrict = await admin_auth_client.put(
        f"/api/v1/access/users/{target_admin.id}/permissions",
        json={"mode": "custom", "permissions": [Permission.SERVERS_READ]},
    )
    assert restrict.status_code == 200, restrict.text

    # PR01: Restricted manager cannot restore target_admin to full admin role mode
    headers = await _login(unauth_client, test_user.username, "testpassword")
    restore = await unauth_client.put(
        f"/api/v1/access/users/{target_admin.id}/permissions",
        headers=headers,
        json={"mode": "role"},
    )
    assert restore.status_code == 403

    # PR02: Missing actor fails closed with 403
    with pytest.raises(HTTPException) as exc_info:
        await app_context.access_service.set_account_permissions(
            SimpleNamespace(id=999999),
            target_admin.id,
            SetAccountPermissions(mode="custom", permissions=[Permission.SERVERS_READ]),
        )
    assert exc_info.value.status_code == 403

    # PR03: Constrained Authorization snapshot caps delegation even for a full admin
    full_admin = next(u for u in users if u.role == "admin" and u.id != target_admin.id)
    constrained = Authorization(
        user_id=full_admin.id,
        username=full_admin.username,
        owner_id="constrained-owner",
        permissions=frozenset({Permission.ACCESS_MANAGE, Permission.SERVERS_READ})
        | PERSONAL_PERMISSIONS,
        servers={},
        grants=None,
    )
    ctx_token = current_authorization.set(constrained)
    try:
        with pytest.raises(HTTPException) as cap_exc:
            await app_context.access_service.set_account_permissions(
                SimpleNamespace(id=full_admin.id),
                target_admin.id,
                SetAccountPermissions(
                    mode="custom",
                    permissions=[Permission.SERVERS_READ, Permission.SETTINGS_MANAGE],
                ),
            )
        assert cap_exc.value.status_code == 403
    finally:
        current_authorization.reset(ctx_token)
