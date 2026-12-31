"""Retention scheduling, canonical peer budgets and pure lifetime policy."""

import asyncio
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pyotp
import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from bedrock_server_manager.db.models import (
    AccountSecurity,
    AccountServerAccess,
    AuthSecurityEvent,
    AuthThrottle,
    IntegrationToken,
    LoginSession,
    Server,
    ServerAccessGrant,
    TrustedDevice,
    User,
)
from bedrock_server_manager.services.tasks.task_service import TaskManager
from bedrock_server_manager.web.schemas import UserResponse
from bedrock_server_manager.web.security.auth import token_lifetime
from bedrock_server_manager.web.security.authorization import (
    current_authorization,
    operation_permissions,
)
from tests.bsm.web.helpers import issue_token


@pytest.mark.parametrize(
    "configured", [None, "invalid", float("nan"), float("inf"), -1, 0]
)
def test_invalid_lifetime_falls_back(configured):
    settings = {"web.token_expires_weeks": configured}
    assert token_lifetime(settings).total_seconds() == 28 * 86400
    assert token_lifetime(settings, remember_me=False).total_seconds() == 86400


def test_remembered_lifetime_uses_configuration():
    assert token_lifetime({"web.token_expires_weeks": 2}).total_seconds() == 14 * 86400


async def test_retention_batches_without_authentication(app_context, monkeypatch):
    now = int(time.time())
    service = app_context.session_service
    async with app_context.storage.transaction() as session:
        session.add_all(
            [
                AuthSecurityEvent(
                    id=f"{i:032x}",
                    owner_id="owner",
                    action="login",
                    timestamp=now - 91 * 86400,
                    details={},
                )
                for i in range(501)
            ]
        )
        session.add(
            AuthSecurityEvent(
                id="recent", owner_id="owner", action="login", timestamp=now, details={}
            )
        )
        session.add(AuthThrottle(key="old", window=now - 90000, attempts=1))
        session.add(AuthThrottle(key="active", window=now, attempts=1))
        for identifier, expiry in (
            ("old", now - 91 * 86400),
            ("recent", now - 86400),
            ("active", now + 86400),
        ):
            session.add(
                LoginSession(
                    id=identifier,
                    owner_id="owner",
                    name="test",
                    user_agent="",
                    ip_address="",
                    created_at=now - 100 * 86400,
                    last_seen_at=now,
                    expires_at=expiry,
                    verified_at=now,
                )
            )
    completed = asyncio.Event()
    original = service.cleanup

    async def cleanup():
        await original()
        completed.set()

    monkeypatch.setattr(service, "cleanup", cleanup)
    await service.start()
    await service.start()  # Idempotent ownership.
    task = service._maintenance_task
    async with asyncio.timeout(5):
        await completed.wait()
    await service.shutdown()
    assert task.done() and service._maintenance_task is None
    async with app_context.storage.transaction() as session:
        assert list(await session.scalars(select(AuthSecurityEvent.id))) == ["recent"]
        assert list(await session.scalars(select(AuthThrottle.key))) == ["active"]
        assert set(await session.scalars(select(LoginSession.id))) == {
            "recent",
            "active",
        }


async def test_retention_retries_and_cancellation_drains(
    app_context, monkeypatch, caplog
):
    service = app_context.session_service
    attempted = asyncio.Event()
    retry_wait = asyncio.Event()
    drained = asyncio.Event()
    calls = 0

    async def cleanup():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("storage temporarily unavailable")
        attempted.set()
        try:
            await asyncio.Event().wait()
        finally:
            drained.set()

    async def sleep(delay):
        assert delay == 300
        retry_wait.set()

    # Replace the module's asyncio reference, not the process-wide sleep function.
    from types import SimpleNamespace

    import bedrock_server_manager.services.auth.session_service as module

    monkeypatch.setattr(
        module,
        "asyncio",
        SimpleNamespace(
            create_task=asyncio.create_task,
            CancelledError=asyncio.CancelledError,
            sleep=sleep,
        ),
    )
    monkeypatch.setattr(service, "cleanup", cleanup)
    await service.start()
    async with asyncio.timeout(5):
        await attempted.wait()
    await service.shutdown()
    assert retry_wait.is_set() and drained.is_set()
    assert "retrying in five minutes" in caplog.text


async def test_retention_stops_before_database_close(app_context, monkeypatch):
    service = app_context.session_service
    entered = asyncio.Event()
    drained = asyncio.Event()

    async def cleanup():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            drained.set()

    close = app_context._db.shutdown

    async def close_database():
        assert drained.is_set()
        await close()

    monkeypatch.setattr(service, "cleanup", cleanup)
    monkeypatch.setattr(app_context._db, "shutdown", close_database)
    await service.start()
    await entered.wait()
    await app_context.shutdown()


async def test_login_does_not_run_retention(app_context, monkeypatch):
    cleanup = AsyncMock(side_effect=AssertionError("retention on login path"))
    monkeypatch.setattr(app_context.session_service, "cleanup", cleanup)
    await app_context.session_service.throttle("account", "192.0.2.1")
    cleanup.assert_not_awaited()


async def test_peer_normalization_and_optional_prefix(app_context):
    service = app_context.session_service
    assert service.peer_key("::ffff:192.0.2.1") == service.peer_key("192.0.2.1")
    assert service.peer_key("2001:0db8:0:0::1") == service.peer_key("2001:db8::1")
    assert service.peer_key("2001:db8::1") != service.peer_key("2001:db8::2")
    await app_context.settings.set("security.auth_ipv6_prefix", 64)
    assert service.peer_key("2001:db8::1") == service.peer_key("2001:db8::2")
    assert service.peer_key("2001:db8:0:1::1") != service.peer_key("2001:db8::1")
    assert service.peer_key("testclient") == "testclient"


async def test_equivalent_peer_forms_share_one_budget(app_context, monkeypatch):
    from fastapi import HTTPException

    import bedrock_server_manager.services.auth.session_service as module

    monkeypatch.setattr(module.time, "time", lambda: 2000000000)
    await app_context.settings.set("security.auth_peer_attempts", 10)
    for attempt in range(10):
        await app_context.session_service.throttle(
            peer="::ffff:192.0.2.1" if attempt % 2 else "192.0.2.1"
        )
    with pytest.raises(HTTPException) as denied:
        await app_context.session_service.throttle(peer="192.0.2.1")
    assert denied.value.status_code == 429
    await app_context.session_service.throttle(peer="192.0.2.2")


async def test_security_notices_are_owner_scoped_and_contain_no_credentials(
    test_user, app_context, monkeypatch
):
    manager = MagicMock()
    manager.send_to_user = AsyncMock()
    monkeypatch.setattr(app_context, "_connection_manager", manager)
    async with app_context.storage.transaction() as session:
        owner = await session.scalar(select(User).where(User.username == "testuser"))
        user = UserResponse.model_validate(owner, from_attributes=True)
        owner_id = owner.access_id
    await app_context.session_service.publish(owner_id, "recovery_code_used")
    manager.send_to_user.assert_awaited_once()
    username, message = manager.send_to_user.call_args.args
    assert username == "testuser"
    assert set(message) == {"type", "action", "owner_id", "timestamp", "event_id"}
    authorization = await app_context.access_service.snapshot(user)
    assert (
        await app_context.access_service.filter_message(authorization, message)
        == message
    )
    assert (
        await app_context.access_service.filter_message(
            replace(authorization, owner_id="other"), message
        )
        is None
    )
    assert (
        await app_context.access_service.filter_message(
            replace(authorization, token_id="token"), message
        )
        is None
    )


async def test_throttle_cleanup_survives_configured_window_changes(
    test_user, app_context
):
    now = int(time.time())
    async with app_context.storage.transaction() as session:
        session.add(AuthThrottle(key="old-window", window=now - 90000, attempts=1))
    await app_context.settings.set("security.auth_window_seconds", 60)
    await app_context.session_service.throttle("window-test", "window-peer")
    # Retention is owned by application maintenance rather than login traffic.
    await app_context.session_service.cleanup()
    async with app_context.storage.transaction() as session:
        rows = (await session.scalars(select(AuthThrottle))).all()
        assert not any(row.key == "old-window" for row in rows)
        assert all(row.window >= now - 60 for row in rows)


async def owner_id(context):
    async with context.storage.transaction() as session:
        return await session.scalar(
            select(User.access_id).where(User.username == "testuser")
        )


async def enroll(context, *, confirm=True):
    owner = await owner_id(context)
    enrollment = await context.session_service.enrollment(owner, "testuser")
    otp = pyotp.TOTP(enrollment["secret"])
    result = (
        await context.session_service.confirm_enrollment(owner, otp.now())
        if confirm
        else None
    )
    return owner, otp, result


@pytest.mark.parametrize("factor", ["totp", "recovery"])
async def test_concurrent_factor_consumption_has_one_winner(
    app_context, test_user, factor
):
    owner, otp, confirmation = await enroll(app_context)
    code = (
        confirmation["recovery_codes"][0]
        if factor == "recovery"
        else otp.at((int(time.time()) // 30 + 1) * 30)
    )
    result = await asyncio.gather(
        *(app_context.session_service.verify_factor(owner, code) for _ in range(2))
    )
    assert sorted(result) == [False, True]
    if factor == "recovery":
        async with app_context.storage.transaction() as session:
            events = list(
                await session.scalars(
                    select(AuthSecurityEvent).where(
                        AuthSecurityEvent.owner_id == owner,
                        AuthSecurityEvent.action == "recovery_code_used",
                    )
                )
            )
            assert len(events) == 1


@pytest.mark.parametrize("change", ["revision", "disable", "factor"])
async def test_mfa_worker_runs_outside_transaction_and_rejects_changed_snapshot(
    app_context, test_user, monkeypatch, change
):
    owner, otp, _ = await enroll(app_context)
    service = app_context.session_service
    opened = ContextVar("mfa_transaction", default=False)
    transaction = app_context.storage.transaction

    @asynccontextmanager
    async def tracked():
        async with transaction() as session:
            ticket = opened.set(True)
            try:
                yield session
            finally:
                opened.reset(ticket)

    entered, release = asyncio.Event(), asyncio.Event()
    counter = service._counter

    async def delayed(*args):
        assert not opened.get()
        entered.set()
        await release.wait()
        return await counter(*args)

    monkeypatch.setattr(app_context.storage, "transaction", tracked)
    monkeypatch.setattr(service, "_counter", delayed)
    task = asyncio.create_task(
        service.verify_factor(owner, otp.at((int(time.time()) // 30 + 1) * 30))
    )
    await asyncio.wait_for(entered.wait(), 5)
    async with app_context.storage.transaction() as session:
        if change == "factor":
            await session.execute(
                update(AccountSecurity)
                .where(AccountSecurity.owner_id == owner)
                .values(version=AccountSecurity.version + 1)
            )
        else:
            values = (
                {"auth_revision": User.auth_revision + 1}
                if change == "revision"
                else {"is_active": False}
            )
            await session.execute(
                update(User).where(User.access_id == owner).values(**values)
            )
    release.set()
    assert await task is False


async def test_enrollment_rechecks_deadline_after_worker_wait(
    app_context, test_user, monkeypatch
):
    owner, otp, _ = await enroll(app_context, confirm=False)
    service = app_context.session_service
    counter = service._counter

    async def expire(*args):
        async with app_context.storage.transaction() as session:
            await session.execute(
                update(AccountSecurity)
                .where(AccountSecurity.owner_id == owner)
                .values(pending_until=int(time.time()) - 1)
            )
        return await counter(*args)

    monkeypatch.setattr(service, "_counter", expire)
    with pytest.raises(HTTPException) as failure:
        await service.confirm_enrollment(owner, otp.now())
    assert failure.value.status_code == 409
    async with app_context.storage.transaction() as session:
        assert (await session.get(AccountSecurity, owner)).totp_secret is None


async def test_active_devices_and_sessions_are_not_hidden_by_newer_history(
    app_context, test_user
):
    owner, _, _ = await enroll(app_context)
    now = int(time.time())
    async with app_context.storage.transaction() as session:
        revision = await session.scalar(
            select(User.auth_revision).where(User.access_id == owner)
        )
        for i in range(201):
            session.add(
                LoginSession(
                    id=uuid4().hex,
                    owner_id=owner,
                    name="old active" if i == 0 else "revoked",
                    user_agent="",
                    ip_address="",
                    created_at=1 if i == 0 else now,
                    last_seen_at=now,
                    expires_at=now + 3600,
                    verified_at=0,
                    revoked_at=None if i == 0 else now,
                )
            )
        for i in range(101):
            session.add(
                TrustedDevice(
                    id=uuid4().hex,
                    owner_id=owner,
                    auth_revision=revision,
                    token_digest=uuid4().hex * 2,
                    name="old active" if i == 0 else "revoked",
                    user_agent="",
                    ip_address="",
                    created_at=1 if i == 0 else now,
                    last_used_at=now,
                    expires_at=now + 3600,
                    revoked_at=None if i == 0 else now,
                )
            )
    sessions = await app_context.session_service.list_sessions(owner)
    devices = await app_context.trusted_device_service.list(owner)
    assert len(sessions) == 200 and sessions[0]["name"] == "old active"
    assert len(devices) == 100 and devices[0]["name"] == "old active"


async def test_concurrent_enrollment_confirmation_has_one_winner(
    app_context, test_user, monkeypatch
):
    owner, otp, _ = await enroll(app_context, confirm=False)
    counter = app_context.session_service._counter
    barrier = asyncio.Barrier(2)

    async def coordinated(*args):
        await barrier.wait()
        return await counter(*args)

    monkeypatch.setattr(app_context.session_service, "_counter", coordinated)
    outcomes = await asyncio.gather(
        *(
            app_context.session_service.confirm_enrollment(owner, otp.now())
            for _ in range(2)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, dict) for outcome in outcomes) == 1
    assert (
        sum(
            isinstance(outcome, HTTPException) and outcome.status_code == 409
            for outcome in outcomes
        )
        == 1
    )


async def issue(client, permissions, **extra):
    return await issue_token(
        client, {"name": "Scoped", "permissions": permissions, **extra}
    )


async def test_account_deletion_removes_security_material_but_keeps_history(
    auth_client, test_user, app_context
):
    token = await issue(auth_client, ["account:read"])
    async with app_context.storage.transaction() as session:
        from bedrock_server_manager.db.models import User

        user = await session.get(User, test_user.id)
        owner = user.access_id
        session.add(
            AccountSecurity(
                owner_id=owner,
                totp_secret="encrypted",
                recovery_hashes=["digest"],
                version=0,
                last_counter=-1,
            )
        )
        session.add(AccountServerAccess(owner_id=owner, assigned_only=True))
        session.add(
            ServerAccessGrant(
                owner_id=owner, server_id="a" * 32, permissions=["servers:read"]
            )
        )
        session.add(
            TrustedDevice(
                id="b" * 32,
                owner_id=owner,
                token_digest="c" * 64,
                auth_revision=0,
                name="device",
                user_agent="",
                ip_address="",
                created_at=1,
                last_used_at=1,
                expires_at=2000000000,
            )
        )
        await session.flush()
        await app_context.storage.user_repo.delete_user(session, user)
    async with app_context.storage.transaction() as session:
        for model in (
            AccountSecurity,
            AccountServerAccess,
            ServerAccessGrant,
            TrustedDevice,
            IntegrationToken,
            LoginSession,
        ):
            assert not list(
                await session.scalars(select(model).where(model.owner_id == owner))
            )
        assert list(
            await session.scalars(
                select(AuthSecurityEvent).where(AuthSecurityEvent.owner_id == owner)
            )
        )
    assert (await app_context.access_service.authenticate(token["token"])) is None


async def test_maintenance_removes_historical_orphaned_secrets(app_context):
    async with app_context.storage.transaction() as session:
        session.add(
            AccountSecurity(
                owner_id="missing",
                totp_secret="old-secret",
                recovery_hashes=["old-digest"],
                last_counter=-1,
                version=0,
            )
        )
        session.add(
            ServerAccessGrant(
                owner_id="missing", server_id="a" * 32, permissions=["servers:read"]
            )
        )
        session.add(
            AuthSecurityEvent(
                id="historical",
                owner_id="missing",
                action="account_deleted",
                timestamp=int(time.time()),
                details={},
            )
        )
    await app_context.session_service.cleanup()
    async with app_context.storage.transaction() as session:
        assert await session.get(AccountSecurity, "missing") is None
        assert await session.get(ServerAccessGrant, ("missing", "a" * 32)) is None
        assert await session.get(AuthSecurityEvent, "historical") is not None


async def test_queued_http_work_rechecks_credential_at_start(auth_client, app_context):
    from tests.bsm.web.helpers import finish_task

    for revoke in (False, True):
        issued = await issue(auth_client, ["account:read"])
        user, authorization = await app_context.access_service.authenticate(
            issued["token"]
        )
        manager = TaskManager(None, max_workers=1)
        ran = []
        await manager._execution_slots.acquire()

        async def work(*, app_context, r=ran):
            r.append(True)
            return {"done": True}

        ticket = current_authorization.set(authorization)
        permission_ticket = operation_permissions.set(frozenset({"account:read"}))
        try:
            identifier = await manager.run_task(
                work, username=user.username, app_context=app_context
            )
        finally:
            current_authorization.reset(ticket)
            operation_permissions.reset(permission_ticket)
        await asyncio.sleep(0)
        if revoke:
            await app_context.access_service.revoke_token(
                user, user.id, issued["credential"]["id"]
            )
        manager._execution_slots.release()

        result = await finish_task(manager, identifier)
        assert result.status == ("cancelled" if revoke else "completed")
        assert bool(ran) is not revoke
        await manager.shutdown()


async def test_queued_work_cannot_outlive_assignment_resource_or_session(
    auth_client, admin_auth_client, test_user, app_context
):
    from types import SimpleNamespace
    from uuid import uuid4

    from bedrock_server_manager.web.schemas import UserResponse
    from tests.bsm.web.helpers import finish_task

    await app_context.server_service.register_or_update_server(
        "alpha", status="STOPPED"
    )
    account = (await auth_client.get("/api/v1/account")).json()
    user = UserResponse.model_validate(test_user, from_attributes=True)

    for change in ("assignment", "server_identity", "session"):
        if change != "assignment":
            await admin_auth_client.put(
                f"/api/v1/access/users/{user.id}/servers",
                json={"mode": "all", "grants": []},
            )
        authorization = await app_context.access_service.snapshot(
            user, session_id=account["session_id"]
        )
        manager = TaskManager(None, max_workers=1)
        await manager._execution_slots.acquire()
        ran = []

        async def work(*, request, app_context, r=ran):
            r.append(request.server_name)

        ticket = current_authorization.set(authorization)
        scopes = operation_permissions.set(frozenset({"servers:read"}))
        try:
            identifier = await manager.run_task(
                work,
                username=user.username,
                request=SimpleNamespace(server_name="alpha"),
                app_context=app_context,
            )
        finally:
            current_authorization.reset(ticket)
            operation_permissions.reset(scopes)
        await asyncio.sleep(0)
        if change == "assignment":
            response = await admin_auth_client.put(
                f"/api/v1/access/users/{user.id}/servers",
                json={"mode": "assigned", "grants": []},
            )
            assert response.status_code == 200, response.text
        elif change == "server_identity":
            async with app_context.storage.transaction() as session:
                await session.execute(
                    update(Server)
                    .where(Server.server_name == "alpha")
                    .values(access_id=uuid4().hex)
                )
        else:
            await app_context.session_service.revoke(
                authorization.owner_id, identifier=authorization.session_id
            )
        manager._execution_slots.release()
        result = await finish_task(manager, identifier)
        assert result.status == "cancelled" and ran == []
        await manager.shutdown()


async def test_revocation_does_not_interrupt_work_already_running(
    auth_client, app_context
):
    from tests.bsm.web.helpers import finish_task

    issued = await issue(auth_client, ["account:read"])
    user, authorization = await app_context.access_service.authenticate(issued["token"])
    manager = TaskManager(None)
    started, release = asyncio.Event(), asyncio.Event()

    async def work(*, app_context):
        started.set()
        await release.wait()
        return {"committed": True}

    ticket = current_authorization.set(authorization)
    scopes = operation_permissions.set(frozenset({"account:read"}))
    try:
        identifier = await manager.run_task(
            work, username=user.username, app_context=app_context
        )
    finally:
        current_authorization.reset(ticket)
        operation_permissions.reset(scopes)
    async with asyncio.timeout(5):
        await started.wait()
    await app_context.access_service.revoke_token(
        user, user.id, issued["credential"]["id"]
    )
    release.set()
    result = await finish_task(manager, identifier)
    assert result.status == "completed" and result.result == {"committed": True}
    await manager.shutdown()
