"""Account writes stay coherent with cached state and audit transactions."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from bedrock_server_manager.error import StorageError, UserInputError
from bedrock_server_manager.state.updates import AccountPatch


async def create_user(app_context, name="alice", role="user"):
    async with app_context.storage.transaction() as session:
        user = await app_context.storage.user_repo.create_user(
            session, name, "hash", role
        )
        await session.flush()
        user_id = user.id
    await app_context.storage.load_state(app_context.state)
    return user_id


async def test_disable_survives_flush_of_pending_theme(app_context):
    user_id = await create_user(app_context)
    cached = app_context.state.users.get("alice")
    cached.theme = "dark"
    app_context.state.users.set(cached)
    await app_context.user_service.update_account(action="disable", user_id=user_id)
    assert not app_context.state.users.get("alice").is_active
    await app_context.storage.flush(app_context.state)
    async with app_context.storage.transaction() as session:
        user = await app_context.storage.user_repo.get_user_by_id(session, user_id)
        assert not user.is_active
        assert user.theme == "dark"


async def test_deleted_dirty_user_is_not_resurrected(app_context):
    user_id = await create_user(app_context)
    app_context.state.users.set(app_context.state.users.get("alice"))
    await app_context.user_service.update_account(action="delete", user_id=user_id)
    await app_context.storage.flush(app_context.state)
    assert app_context.state.users.get("alice") is None
    async with app_context.storage.transaction() as session:
        assert (
            await app_context.storage.user_repo.get_user_by_id(session, user_id) is None
        )


async def test_failed_audit_rolls_back_account_and_keeps_cache(
    app_context, monkeypatch
):
    user_id = await create_user(app_context)
    monkeypatch.setattr(
        app_context.storage.audit_log_repo,
        "create_audit_log",
        AsyncMock(side_effect=RuntimeError("failed")),
    )
    with pytest.raises(StorageError):
        await app_context.user_service.update_account(
            action="disable", user_id=user_id, actor_id=user_id
        )
    assert app_context.state.users.get("alice").is_active
    async with app_context.storage.transaction() as session:
        assert (
            await app_context.storage.user_repo.get_user_by_id(session, user_id)
        ).is_active


async def test_concurrent_admin_demotion_preserves_one_admin(app_context):
    first = await create_user(app_context, "first", "admin")
    second = await create_user(app_context, "second", "admin")
    results = await asyncio.gather(
        *[
            app_context.user_service.update_account(
                action="role", user_id=user_id, values=AccountPatch(role="user")
            )
            for user_id in (first, second)
        ],
        return_exceptions=True,
    )
    assert sum(isinstance(result, UserInputError) for result in results) == 1
    async with app_context.storage.transaction() as session:
        assert await app_context.storage.user_repo.count_active_admins(session) == 1


@pytest.mark.parametrize(
    "details", [{1: "bad"}, {"value": float("nan")}, {"value": object()}]
)
async def test_audit_details_validate_before_session_mutation(app_context, details):
    from pydantic import ValidationError

    async with app_context.db.session_manager() as session:
        with pytest.raises(ValidationError):
            await app_context.storage.audit_log_repo.create_audit_log(
                session, 1, "update", details
            )
        assert not session.new


async def test_registration_consumes_token_and_publishes_clean_account(app_context):
    import time

    async with app_context.storage.transaction() as session:
        await app_context.storage.user_repo.create_registration_token(
            session, "token", "user", int(time.time()) + 3600
        )
    record = await app_context.user_service.create_account(
        "registered", "hash", token="token"
    )
    assert record.id is not None
    assert app_context.state.users.get("registered") == record
    assert "registered" not in app_context.state.users.dirty_users
    async with app_context.storage.transaction() as session:
        assert (
            await app_context.storage.user_repo.get_registration_token(session, "token")
            is None
        )


async def test_failed_creation_does_not_publish_state_or_consume_token(
    app_context, monkeypatch
):
    import time

    async with app_context.storage.transaction() as session:
        await app_context.storage.user_repo.create_registration_token(
            session, "token", "user", int(time.time()) + 3600
        )
    monkeypatch.setattr(
        app_context.storage.user_repo,
        "create_user",
        AsyncMock(side_effect=RuntimeError("failed")),
    )
    with pytest.raises(StorageError):
        await app_context.user_service.create_account(
            "registered", "hash", token="token"
        )
    assert app_context.state.users.get("registered") is None
    async with app_context.storage.transaction() as session:
        assert (
            await app_context.storage.user_repo.get_registration_token(session, "token")
            is not None
        )


async def test_revocation_failure_preserves_committed_account_result(
    app_context, monkeypatch
):
    from bedrock_server_manager.error import IncompleteOperationError

    user_id = await create_user(app_context)

    async def fail_revoke(name):
        assert not app_context.storage.write_lock.locked()
        raise RuntimeError("revocation failed")

    monkeypatch.setattr(app_context.user_service, "revoke_connections", fail_revoke)
    with pytest.raises(IncompleteOperationError) as failure:
        await app_context.user_service.update_account(action="disable", user_id=user_id)
    assert failure.value.result.committed
    assert failure.value.result.resource == "alice"
    assert not app_context.state.users.get("alice").is_active
    async with app_context.storage.transaction() as session:
        user = await app_context.storage.user_repo.get_user_by_id(session, user_id)
        assert not user.is_active


@pytest.mark.parametrize(
    "modes", [("change", "change"), ("reset", "reset"), ("change", "reset")]
)
async def test_competing_password_updates_have_one_atomic_winner(
    auth_client, app_context, monkeypatch, modes
):
    from contextlib import asynccontextmanager
    from contextvars import ContextVar

    from sqlalchemy import select

    import bedrock_server_manager.web.security.auth as auth
    from bedrock_server_manager.db.models import AuthSecurityEvent, User

    active = ContextVar("password_test_transaction", default=0)
    original_transaction = app_context.storage.transaction
    original_hash = auth.get_password_hash_async
    original_verify = auth.verify_password_async
    barrier = asyncio.Barrier(2)
    async with original_transaction() as session:
        owner = await session.scalar(select(User).where(User.username == "testuser"))
        revision, owner_id = owner.auth_revision, owner.access_id

    @asynccontextmanager
    async def transaction():
        async with original_transaction() as session:
            token = active.set(active.get() + 1)
            try:
                yield session
            finally:
                active.reset(token)

    async def hash_password(password):
        assert active.get() == 0
        result = await original_hash(password)
        await barrier.wait()
        return result

    async def verify_password(*args):
        assert active.get() == 0
        return await original_verify(*args)

    monkeypatch.setattr(app_context.storage, "transaction", transaction)
    monkeypatch.setattr(auth, "get_password_hash_async", hash_password)
    monkeypatch.setattr(auth, "verify_password_async", verify_password)
    passwords = ["first replacement passphrase", "second replacement passphrase"]

    async def change(mode, password):
        if mode == "change":
            return await app_context.user_service.change_password(
                "testuser", "testpassword", password
            )
        return await app_context.user_service.reset_password("testuser", password)

    async with asyncio.timeout(10):
        results = await asyncio.gather(
            *(change(mode, password) for mode, password in zip(modes, passwords)),
            return_exceptions=True,
        )
    assert sum(result is True for result in results) == 1, results
    assert sum(isinstance(result, UserInputError) for result in results) == 1, results
    async with original_transaction() as session:
        owner = await session.scalar(select(User).where(User.username == "testuser"))
        assert owner.auth_revision == revision + 1
        stored_hash = owner.hashed_password
        events = list(
            await session.scalars(
                select(AuthSecurityEvent).where(
                    AuthSecurityEvent.owner_id == owner_id,
                    AuthSecurityEvent.action.in_(
                        ["password_changed", "password_reset"]
                    ),
                )
            )
        )
        assert len(events) == 1
    winner = results.index(True)
    assert await original_verify(passwords[winner], stored_hash)
    assert not await original_verify(passwords[1 - winner], stored_hash)
    assert (await auth_client.get("/api/v1/account")).status_code == 401


@pytest.mark.parametrize("mode", ["change", "reset"])
@pytest.mark.parametrize("mutation", ["disable", "delete"])
async def test_account_mutations_during_hashing_invalidate_password_commit(
    auth_client, app_context, monkeypatch, mode, mutation
):
    import bedrock_server_manager.web.security.auth as auth

    entered, release = asyncio.Event(), asyncio.Event()
    original = auth.get_password_hash_async

    async def hash_password(password):
        value = await original(password)
        entered.set()
        await release.wait()
        return value

    monkeypatch.setattr(auth, "get_password_hash_async", hash_password)
    service = app_context.user_service
    pending = asyncio.create_task(
        service.change_password(
            "testuser", "testpassword", "new replacement passphrase"
        )
        if mode == "change"
        else service.reset_password("testuser", "new replacement passphrase")
    )
    try:
        async with asyncio.timeout(10):
            await entered.wait()
            await service.update_account(action=mutation, username="testuser")
            release.set()
            with pytest.raises(UserInputError, match="credentials changed"):
                await pending
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
