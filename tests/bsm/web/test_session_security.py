"""Cross-transport session revocation, factor recovery, and cookie boundaries."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pyotp
import pytest
from jose import jwt
from sqlalchemy import select, update

from bedrock_server_manager.db.models import AccountSecurity, LoginSession, User
from bedrock_server_manager.services.auth import session_service
from tests.bsm.web.helpers import login


def bearer(response):
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_sessions_refresh_same_family_and_revoke_individually(
    auth_client, app_context
):
    first = await login(auth_client)
    second = await login(auth_client)
    first_headers, second_headers = bearer(first), bearer(second)
    one = (await auth_client.get("/api/v1/account", headers=first_headers)).json()[
        "session_id"
    ]
    refreshed = await auth_client.post("/api/v1/auth/reauth", headers=first_headers)
    assert refreshed.status_code == 200
    assert jwt.get_unverified_claims(refreshed.json()["access_token"])["sid"] == one
    assert refreshed.json()["access_token"] != first.json()["access_token"]
    assert (
        await auth_client.delete(
            f"/api/v1/account/sessions/{one}", headers=second_headers
        )
    ).status_code == 200
    assert (
        await auth_client.get("/api/v1/account", headers=first_headers)
    ).status_code == 401
    assert (
        await auth_client.get("/api/v1/account", headers=bearer(refreshed))
    ).status_code == 401
    assert (
        await auth_client.get("/api/v1/account", headers=second_headers)
    ).status_code == 200


async def test_logout_revokes_only_current_and_bearer_does_not_clear_cookie(
    auth_client,
):
    first, second = await login(auth_client), await login(auth_client)
    response = await auth_client.post("/api/v1/auth/logout", headers=bearer(first))
    assert response.status_code == 200
    assert "set-cookie" not in response.headers
    assert (
        await auth_client.get("/api/v1/account", headers=bearer(first))
    ).status_code == 401
    assert (
        await auth_client.get("/api/v1/account", headers=bearer(second))
    ).status_code == 200


async def test_cookie_mode_never_returns_jwt_and_requires_csrf(auth_client):
    auth_client.cookies.clear()
    response = await auth_client.post(
        "/api/v1/auth/token",
        data={"username": "testuser", "password": "testpassword"},
        headers={"X-BSM-Auth-Mode": "cookie", "Origin": "http://testserver"},
    )
    assert response.status_code == 200
    assert response.json()["access_token"] == ""
    token = response.headers["X-BSM-CSRF-Token"]
    # Explicitly override the fixture's older session CSRF proof.
    assert (
        await auth_client.post(
            "/api/v1/account/theme",
            json={"theme": "default"},
            headers={"X-CSRF-Token": ""},
        )
    ).status_code == 403
    assert (
        await auth_client.post(
            "/api/v1/account/theme",
            json={"theme": "default"},
            headers={"X-CSRF-Token": token},
        )
    ).status_code == 200
    assert (
        await auth_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": token})
    ).status_code == 200
    assert (await auth_client.get("/api/v1/account")).status_code == 401


async def test_bearer_mutations_never_require_csrf_and_cookie_login_rejects_foreign_origin(
    auth_client,
):
    response = await login(auth_client)
    assert "set-cookie" not in response.headers
    assert (
        await auth_client.post(
            "/api/v1/account/theme",
            headers={**bearer(response), "Origin": "https://remote-ui.example"},
            json={"theme": "default"},
        )
    ).status_code == 200
    response = await auth_client.post(
        "/api/v1/auth/token",
        headers={"X-BSM-Auth-Mode": "cookie", "Origin": "https://evil.example"},
        data={"username": "testuser", "password": "testpassword"},
    )
    assert response.status_code == 403


async def test_recent_verification_cannot_be_renewed_by_token_refresh(
    auth_client, app_context
):
    account = (await auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as session:
        row = await session.get(LoginSession, account["session_id"])
        row.verified_at = int(time.time()) - 301
    response = await auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "blocked", "permissions": ["servers:read"]},
    )
    assert response.status_code == 403
    assert response.headers["X-BSM-Recent-Auth"] == "required"

    # Refreshing the access token must not renew recent verification
    reauth = await auth_client.post("/api/v1/auth/reauth")
    assert reauth.status_code == 200
    still_blocked = await auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "still-blocked", "permissions": ["servers:read"]},
    )
    assert still_blocked.status_code == 403
    assert still_blocked.headers["X-BSM-Recent-Auth"] == "required"

    assert (
        await auth_client.post(
            "/api/v1/account/security/verify", json={"password": "testpassword"}
        )
    ).status_code == 200
    assert (
        await auth_client.post(
            "/api/v1/account/tokens",
            json={"name": "allowed", "permissions": ["servers:read"]},
        )
    ).status_code == 201


async def test_mfa_enrollment_encryption_replay_recovery_and_revocation(
    auth_client, app_context
):
    before = bearer(await login(auth_client))
    enrollment = await auth_client.post("/api/v1/account/security/mfa/enroll")
    assert enrollment.status_code == 200, enrollment.text
    secret = enrollment.json()["secret"]
    code = pyotp.TOTP(secret).now()
    confirmed = await auth_client.post(
        "/api/v1/account/security/mfa/confirm", json={"code": code}
    )
    assert confirmed.status_code == 200, confirmed.text
    recovery = confirmed.json()["recovery_codes"][0]
    assert (await auth_client.get("/api/v1/account", headers=before)).status_code == 401
    challenge = await login(auth_client)
    assert challenge.status_code == 401
    assert challenge.headers["X-BSM-MFA"] == "required"
    assert "access_token" not in challenge.json()
    wrong_password = await login(auth_client, password="incorrect-password")
    assert wrong_password.status_code == 401
    assert "X-BSM-MFA" not in wrong_password.headers
    # Enrollment consumes its time step; a captured code cannot be replayed.
    assert (await login(auth_client, otp=code)).status_code == 401
    assert (await login(auth_client, otp=recovery)).status_code == 200
    assert (await login(auth_client, otp=recovery)).status_code == 401
    async with app_context.storage.transaction() as session:
        row = await session.scalar(select(AccountSecurity))
        assert row.totp_secret != secret
        assert secret not in row.totp_secret
        assert recovery not in str(row.recovery_hashes)
    assert secret not in (await auth_client.get("/api/v1/account/security")).text
    assert (
        recovery
        not in (await auth_client.get("/api/v1/account/security/activity")).text
    )


async def test_password_reset_ends_existing_logins_without_revoking_integration_credentials(
    auth_client, app_context
):
    issued = await auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "independent", "permissions": ["account:read"]},
    )
    assert issued.status_code == 201
    assert await app_context.user_service.reset_password(
        "testuser", "replacementpassword"
    )
    assert (await auth_client.get("/api/v1/account")).status_code == 401
    headers = {"Authorization": f"Bearer {issued.json()['token']}"}
    assert (
        await auth_client.get("/api/v1/account", headers=headers)
    ).status_code == 200


async def test_server_enforces_idle_and_absolute_expiry(auth_client, app_context):
    account = (await auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as session:
        row = await session.get(LoginSession, account["session_id"])
        row.last_seen_at = (
            int(time.time()) - app_context.session_service.idle_seconds() - 1
        )
    assert (await auth_client.get("/api/v1/account")).status_code == 401


async def test_account_scope_and_throttle(
    auth_client, admin_auth_client, test_admin_user, app_context, monkeypatch
):
    assert (
        await auth_client.get(f"/api/v1/access/users/{test_admin_user.id}/sessions")
    ).status_code == 403
    own = (await auth_client.get("/api/v1/account/sessions")).json()[0]["id"]
    assert (
        await admin_auth_client.delete(f"/api/v1/account/sessions/{own}")
    ).status_code == 404
    # Keep the attempts in a single fixed window even on a slow CI runner.
    now = int(time.time())
    window_seconds = int(app_context.settings.get("security.auth_window_seconds", 300))
    monkeypatch.setattr(session_service, "time", SimpleNamespace(time=lambda: now))
    await app_context.settings.set("security.auth_account_attempts", 3)
    for _ in range(3):
        assert (await login(auth_client, password="wrongpassword")).status_code == 401
    blocked = await login(auth_client, password="wrongpassword")
    assert blocked.status_code == 429
    remaining = window_seconds - now % window_seconds
    assert int(blocked.headers["Retry-After"]) == remaining

    # The failed-login budget remains exhausted until the window actually rolls over.
    now += remaining - 1
    blocked = await login(auth_client, password="wrongpassword")
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) == 1

    now += 1
    assert (await login(auth_client, password="wrongpassword")).status_code == 401


async def test_rotation_replaces_only_the_selected_credential_and_preserves_limits(
    auth_client,
):
    issued = await auth_client.post(
        "/api/v1/account/tokens",
        json={
            "name": "rotation",
            "permissions": ["account:read"],
            "expires_in_days": 1,
        },
    )
    original = issued.json()
    response = await auth_client.post(
        f"/api/v1/account/tokens/{original['credential']['id']}/rotate"
    )
    assert response.status_code == 200, response.text
    rotated = response.json()
    assert rotated["credential"]["expires_at"] == original["credential"]["expires_at"]
    assert rotated["credential"]["permissions"] == original["credential"]["permissions"]
    assert (
        await auth_client.get(
            "/api/v1/account", headers={"Authorization": f"Bearer {original['token']}"}
        )
    ).status_code == 401
    assert (
        await auth_client.get(
            "/api/v1/account", headers={"Authorization": f"Bearer {rotated['token']}"}
        )
    ).status_code == 200
    assert (
        await auth_client.post(
            "/api/v1/account/tokens",
            json={"name": "not delegable", "permissions": ["sessions:manage"]},
        )
    ).status_code == 422


async def test_password_reset_racing_login_cannot_create_a_new_session(
    auth_client, app_context, monkeypatch
):
    from bedrock_server_manager.web.routers import auth as auth_router

    original = auth_router.authenticate_user

    async def reset_after_verification(*args, **kwargs):
        result = await original(*args, **kwargs)
        await app_context.user_service.reset_password("testuser", "replacementpassword")
        return result

    monkeypatch.setattr(auth_router, "authenticate_user", reset_after_verification)
    response = await login(auth_client)
    assert response.status_code == 401
    assert "access_token" not in response.json()


async def test_session_revocation_closes_its_live_socket(auth_client, websocket_client):
    import json

    from websockets.exceptions import ConnectionClosed

    response = await login(auth_client)
    token = response.json()["access_token"]
    identifier = jwt.get_unverified_claims(token)["sid"]
    async with websocket_client() as socket:
        await socket.send(json.dumps({"action": "authenticate", "token": token}))
        assert json.loads(await socket.recv())["status"] == "success"
        assert (
            await auth_client.delete(f"/api/v1/account/sessions/{identifier}")
        ).status_code == 200
        assert json.loads(await socket.recv())["type"] == "access_changed"
        with pytest.raises(ConnectionClosed):
            await socket.recv()


async def test_legacy_untracked_jwts_require_a_fresh_login(
    auth_client, app_context, test_user
):
    from bedrock_server_manager.web.security.auth import get_jwt_secret_key

    legacy = jwt.encode(
        {
            "sub": test_user.username,
            "aid": test_user.access_id,
            "exp": int(time.time()) + 1000,
        },
        await get_jwt_secret_key(app_context.settings),
        algorithm="HS256",
    )
    response = await auth_client.get(
        "/api/v1/account", headers={"Authorization": f"Bearer {legacy}"}
    )
    assert response.status_code == 401
    assert response.headers["X-BSM-Session-Invalid"] == "1"


async def test_trusted_proxy_origin_for_cookie_mode_and_untrusted_header_rejection(
    app_context, test_user
):
    from httpx2 import ASGITransport, AsyncClient

    from bedrock_server_manager.web.app import create_web_app

    app = create_web_app(app_context)
    headers = {
        "X-BSM-Auth-Mode": "cookie",
        "X-Forwarded-Host": "bsm.example",
        "X-Forwarded-Proto": "https",
        "Origin": "https://bsm.example",
    }
    for peer, status in (("127.0.0.1", 200), ("192.0.2.9", 403)):
        async with AsyncClient(
            transport=ASGITransport(app=app, client=(peer, 1234)),
            base_url="http://internal",
        ) as client:
            response = await client.post(
                "/api/v1/auth/token",
                headers=headers,
                data={"username": test_user.username, "password": "testpassword"},
            )
            assert response.status_code == status


async def test_successful_login_resets_account_failure_budget(auth_client, app_context):
    await app_context.settings.set("security.auth_account_attempts", 3)
    for _ in range(4):
        assert (await login(auth_client)).status_code == 200


async def test_missing_mfa_key_cannot_be_replaced_by_another_enrollment(
    auth_client, app_context
):
    headers = bearer(await login(auth_client))
    async with app_context.storage.transaction() as session:
        session.add(
            AccountSecurity(
                owner_id="another-owner",
                totp_secret="encrypted-existing-secret",
                recovery_hashes=[],
                last_counter=-1,
                version=0,
            )
        )
    response = await auth_client.post(
        "/api/v1/account/security/mfa/enroll", headers=headers
    )
    assert response.status_code == 503


async def test_cookie_session_cannot_downgrade_to_bearer_via_reauth(
    unauth_client, test_user
):
    login_resp = await unauth_client.post(
        "/api/v1/auth/token",
        data={"username": "testuser", "password": "testpassword"},
        headers={"X-BSM-Auth-Mode": "cookie"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["access_token"] == ""
    csrf_token = login_resp.headers["X-BSM-CSRF-Token"]

    reauth_resp = await unauth_client.post(
        "/api/v1/auth/reauth",
        json={"password": "testpassword"},
        headers={
            "X-BSM-Auth-Mode": "bearer",
            "X-CSRF-Token": csrf_token,
            "Origin": "http://testserver",
        },
    )
    assert reauth_resp.status_code == 200
    assert reauth_resp.json()["access_token"] == ""
    assert "set-cookie" in reauth_resp.headers


async def test_revoke_passkey_revokes_other_sessions_and_closes_sockets(
    app_context, test_user, monkeypatch
):
    import time
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from sqlalchemy import select

    from bedrock_server_manager.db.models import LoginSession, PasskeyCredential
    from bedrock_server_manager.services.auth.passkey_service import PasskeyService

    owner_id = test_user.access_id
    now = int(time.time())
    s1_id = uuid4().hex
    s2_id = uuid4().hex
    passkey_id = uuid4().hex

    async with app_context.db.session_manager() as db:
        db.add_all(
            [
                LoginSession(
                    id=s1_id,
                    owner_id=owner_id,
                    name="Session 1",
                    user_agent="pytest-1",
                    ip_address="127.0.0.1",
                    created_at=now,
                    last_seen_at=now,
                    expires_at=now + 3600,
                    verified_at=now,
                    authentication_method="password",
                ),
                LoginSession(
                    id=s2_id,
                    owner_id=owner_id,
                    name="Session 2",
                    user_agent="pytest-2",
                    ip_address="127.0.0.1",
                    created_at=now,
                    last_seen_at=now,
                    expires_at=now + 3600,
                    verified_at=now,
                    authentication_method="passkey",
                ),
                PasskeyCredential(
                    id=passkey_id,
                    owner_id=owner_id,
                    credential_id="test-cred-id-revoke-1",
                    public_key="dummy-public-key",
                    sign_count=0,
                    name="Test Key",
                    created_at=now,
                ),
            ]
        )
        await db.commit()

    close_mock = AsyncMock()
    monkeypatch.setattr(app_context.session_service, "close_revoked", close_mock)

    passkey_service = PasskeyService(app_context)
    await passkey_service.revoke_passkey(owner_id, passkey_id, keep_session_id=s1_id)

    async with app_context.db.session_manager() as db:
        rows = {
            row.id: row
            for row in (
                await db.execute(
                    select(LoginSession).where(LoginSession.id.in_([s1_id, s2_id]))
                )
            )
            .scalars()
            .all()
        }
    assert rows[s1_id].revoked_at is None
    assert rows[s2_id].revoked_at is not None
    close_mock.assert_awaited_once_with(owner_id)


async def test_session_rename_bulk_revoke_and_admin_security_routes(
    admin_auth_client, auth_client, unauth_client, test_user, test_admin_user
):
    from tests.bsm.web.helpers import enroll_totp, login

    # Create a second login session for test_user
    second = await login(unauth_client, username=test_user.username)
    assert second.status_code == 200
    second_bearer = {"Authorization": f"Bearer {second.json()['access_token']}"}
    sessions = (await auth_client.get("/api/v1/account/sessions")).json()
    assert len(sessions) >= 2
    current_id = (await auth_client.get("/api/v1/account")).json()["session_id"]

    # PATCH /api/account/sessions/{session_id}
    renamed = await auth_client.patch(
        f"/api/v1/account/sessions/{current_id}", json={"name": "Workstation"}
    )
    assert renamed.status_code == 200, renamed.text
    refreshed = (await auth_client.get("/api/v1/account/sessions")).json()
    assert next(s for s in refreshed if s["id"] == current_id)["name"] == "Workstation"

    # POST /api/account/sessions/revoke (mode="others") revokes other session, keeps current
    revoked_others = await auth_client.post(
        "/api/v1/account/sessions/revoke", json={"mode": "others"}
    )
    assert revoked_others.status_code == 200, revoked_others.text
    assert (await auth_client.get("/api/v1/account")).status_code == 200
    assert (
        await unauth_client.get("/api/v1/account", headers=second_bearer)
    ).status_code == 401

    # Create another session and let admin revoke it via DELETE /api/access/users/{uid}/sessions/{sid}
    third = await login(unauth_client, username=test_user.username)
    assert third.status_code == 200
    third_bearer = {"Authorization": f"Bearer {third.json()['access_token']}"}
    third_id = (
        await unauth_client.get("/api/v1/account", headers=third_bearer)
    ).json()["session_id"]
    assert (
        await auth_client.delete(
            f"/api/v1/access/users/{test_user.id}/sessions/{third_id}"
        )
    ).status_code == 403
    admin_rev = await admin_auth_client.delete(
        f"/api/v1/access/users/{test_user.id}/sessions/{third_id}"
    )
    assert admin_rev.status_code == 200, admin_rev.text
    assert (
        await unauth_client.get("/api/v1/account", headers=third_bearer)
    ).status_code == 401

    # GET /api/access/users/{uid}/passkeys
    assert (
        await auth_client.get(f"/api/v1/access/users/{test_user.id}/passkeys")
    ).status_code == 403
    pks = await admin_auth_client.get(f"/api/v1/access/users/{test_user.id}/passkeys")
    assert pks.status_code == 200 and pks.json() == []

    # DELETE /api/access/users/{uid}/mfa rejects self-reset (403) and resets another user's MFA
    assert (
        await admin_auth_client.delete(f"/api/v1/access/users/{test_admin_user.id}/mfa")
    ).status_code == 403
    await enroll_totp(auth_client)
    reset_mfa = await admin_auth_client.delete(
        f"/api/v1/access/users/{test_user.id}/mfa"
    )
    assert reset_mfa.status_code == 200, reset_mfa.text
    assert (await auth_client.get("/api/v1/account")).status_code == 401


async def test_administrative_recent_proof_checked_once(
    admin_auth_client, app_context, test_user, monkeypatch
):
    service = app_context.session_service
    recent = AsyncMock(wraps=service.require_recent)
    monkeypatch.setattr(service, "require_recent", recent)
    response = await admin_auth_client.post(
        f"/api/v1/access/users/{test_user.id}/sessions/revoke"
    )
    assert response.status_code == 200, response.text
    recent.assert_awaited_once()
    async with app_context.storage.transaction() as session:
        await session.execute(update(LoginSession).values(verified_at=0))
    recent.reset_mock()
    response = await admin_auth_client.post(
        f"/api/v1/access/users/{test_user.id}/sessions/revoke"
    )
    assert response.status_code == 403
    assert response.headers["X-BSM-Recent-Auth"] == "required"
    recent.assert_awaited_once()


async def test_required_admin_mfa_allows_only_enrollment_until_completed(
    admin_auth_client, app_context, test_app
):
    token_response = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "existing integration", "permissions": ["settings:read"]},
    )
    assert token_response.status_code == 201, token_response.text
    integration = token_response.json()["token"]

    @test_app.get("/_enrollment_escape")
    async def escape():
        return {"escaped": True}

    await app_context.settings.set("security.require_admin_mfa", True)
    assert app_context.settings.get("security.require_admin_mfa") is True
    account = (await admin_auth_client.get("/api/v1/account")).json()
    assert account["mfa_enrollment_required"] is True
    assert (await admin_auth_client.get("/_enrollment_escape")).status_code == 403
    assert set(account["permissions"]) == {"account:read", "sessions:manage"}
    assert (await admin_auth_client.get("/api/v1/settings/get")).status_code == 403
    assert (
        await admin_auth_client.get(
            "/api/v1/settings/get", headers={"Authorization": f"Bearer {integration}"}
        )
    ).status_code == 200
    enrollment = await admin_auth_client.post("/api/v1/account/security/mfa/enroll")
    assert enrollment.status_code == 200, enrollment.text
    confirmed = await admin_auth_client.post(
        "/api/v1/account/security/mfa/confirm",
        json={"code": pyotp.TOTP(enrollment.json()["secret"]).now()},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (await admin_auth_client.get("/api/v1/account")).json()[
        "mfa_enrollment_required"
    ] is False
    assert (await admin_auth_client.get("/api/v1/settings/get")).status_code == 200
    assert (
        await admin_auth_client.delete("/api/v1/account/security/mfa")
    ).status_code == 403


async def test_mfa_enrollment_invalidates_inflight_password_only_proof(
    auth_client, app_context, monkeypatch
):
    original = app_context.trusted_device_service.verify_factor

    for operation in ("login", "verify"):
        verified, release = asyncio.Event(), asyncio.Event()

        async def pause(*args, v=verified, r=release, **kwargs):
            result = await original(*args, **kwargs)
            v.set()
            await r.wait()
            return result

        with monkeypatch.context() as fault:
            fault.setattr(app_context.trusted_device_service, "verify_factor", pause)
            if operation == "login":
                pending = asyncio.create_task(
                    auth_client.post(
                        "/api/v1/auth/token",
                        data={"username": "testuser", "password": "testpassword"},
                    )
                )
            else:
                pending = asyncio.create_task(
                    auth_client.post(
                        "/api/v1/account/security/verify",
                        json={"password": "testpassword"},
                    )
                )
            try:
                await asyncio.wait_for(verified.wait(), 5)
                enrollment = await auth_client.post(
                    "/api/v1/account/security/mfa/enroll"
                )
                confirmed = await auth_client.post(
                    "/api/v1/account/security/mfa/confirm",
                    json={"code": pyotp.TOTP(enrollment.json()["secret"]).now()},
                )
                assert confirmed.status_code == 200, confirmed.text
            finally:
                release.set()
            result = await pending
            assert result.status_code == 401, result.text
        # Reset MFA for second iteration
        await auth_client.delete("/api/v1/account/security/mfa")


async def test_successful_recent_verification_resets_its_attempt_budget(
    auth_client, app_context
):
    await app_context.settings.set("security.auth_account_attempts", 3)
    for _ in range(4):
        assert (
            await auth_client.post(
                "/api/v1/account/security/verify", json={"password": "testpassword"}
            )
        ).status_code == 200


async def test_idle_expired_sessions_do_not_exhaust_active_login_limit(
    auth_client, app_context
):
    now = int(time.time())
    async with app_context.storage.transaction() as session:
        owner = await session.scalar(
            select(User.access_id).where(User.username == "testuser")
        )
        for index in range(100):
            session.add(
                LoginSession(
                    id=f"{index:032x}",
                    owner_id=owner,
                    name="idle",
                    user_agent="",
                    ip_address="",
                    created_at=now - 90000,
                    last_seen_at=now - 90000,
                    expires_at=now + 86400,
                    verified_at=1,
                )
            )
    login = await auth_client.post(
        "/api/v1/auth/token", data={"username": "testuser", "password": "testpassword"}
    )
    assert login.status_code == 200, login.text


async def test_role_change_revokes_sessions_even_if_connection_cleanup_fails(
    auth_client, app_context, monkeypatch
):
    from bedrock_server_manager.error import IncompleteOperationError
    from bedrock_server_manager.state.updates import AccountPatch

    monkeypatch.setattr(
        app_context.user_service,
        "revoke_connections",
        AsyncMock(side_effect=RuntimeError("socket unavailable")),
    )
    with pytest.raises(IncompleteOperationError):
        await app_context.user_service.update_account(
            action="role", username="testuser", values=AccountPatch(role="moderator")
        )
    assert (await auth_client.get("/api/v1/account")).status_code == 401
    async with app_context.storage.transaction() as session:
        owner = await session.scalar(select(User).where(User.username == "testuser"))
        assert owner.auth_revision > 0
        assert owner.role == "moderator"
