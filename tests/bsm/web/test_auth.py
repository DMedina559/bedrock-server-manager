import asyncio
import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import bcrypt
from sqlalchemy import select

from bedrock_server_manager.db.models import User
from bedrock_server_manager.web.schemas import UserResponse
from bedrock_server_manager.web.security.auth import (
    authenticate_user,
    create_access_token,
    get_jwt_secret_key,
    get_password_hash,
    resolve_session_token,
    verify_password,
)


async def test_jwt_secret_key_and_access_token_lifecycle(app_context):
    """Test JWT secret key creation, persistence across reloads, and token generation."""
    key = await get_jwt_secret_key(app_context.settings)
    assert key
    assert (Path(app_context.config_dir) / "credentials" / "jwt.key").is_file()
    assert app_context.settings.get("web.jwt_secret_key") is None
    assert await get_jwt_secret_key(app_context.settings) == key

    await app_context.storage.load_state(app_context.state)
    app_context.settings._jwt_signing_credential = None
    assert await get_jwt_secret_key(app_context.settings) == key

    from jose import jwt

    token = await create_access_token(app_context, {"sub": "test_user"})
    decoded = jwt.decode(token, key, algorithms=["HS256"])
    assert decoded["sub"] == "test_user"
    assert "exp" in decoded

    custom_token = await create_access_token(
        app_context,
        {"sub": "test_user"},
        expires_delta=datetime.timedelta(minutes=15),
    )
    custom_decoded = jwt.decode(custom_token, key, algorithms=["HS256"])
    assert custom_decoded["sub"] == "test_user"
    assert custom_decoded["exp"] < decoded["exp"]


async def test_password_hashing_authentication_and_session_resolution(
    app_context, db, password_hashes
):
    """Test password hashing, authenticate_user, and resolve_session_token scenarios."""
    password = "supersecretpassword"
    hashed = get_password_hash(password)
    assert hashed != password
    assert verify_password(password, hashed) is True
    assert verify_password("wrongpassword", hashed) is False

    app_context._db = db
    async with db.session_manager() as session:
        session.add(
            User(
                username="auth_user",
                hashed_password=password_hashes["user"],
                role="admin",
                is_active=True,
            )
        )
        await session.commit()

    # authenticate_user success, wrong password, missing user
    assert (
        await authenticate_user(app_context, "auth_user", "testpassword") == "auth_user"
    )
    assert await authenticate_user(app_context, "auth_user", "wrong_password") is None
    assert await authenticate_user(app_context, "ghost_user", "password") is None

    # resolve_session_token success, invalid token, missing user
    token = await create_access_token(app_context, {"sub": "auth_user"})
    session_info = await resolve_session_token(app_context, token)
    assert session_info is not None
    assert session_info.user.username == "auth_user"
    assert session_info.authorization.username == "auth_user"

    assert await resolve_session_token(app_context, "invalid_token_string") is None
    missing_token = await create_access_token(app_context, {"sub": "non_existent_user"})
    assert await resolve_session_token(app_context, missing_token) is None

    # Token resolution does not publish a partial cached profile
    async with app_context.storage.transaction() as session:
        user = await app_context.storage.user_repo.create_user(
            session, "profile", "hash", "user"
        )
        user.full_name = "Full Name"
        user.email = "user@example.com"
    profile_token = await create_access_token(
        data={"sub": "profile"}, app_context=app_context
    )
    assert await resolve_session_token(app_context, profile_token) is not None
    assert app_context.state.users.get("profile") is None
    async with app_context.storage.transaction() as session:
        profile = await app_context.storage.user_repo.get_user_by_username(
            session, "profile"
        )
        assert profile.full_name == "Full Name" and profile.email == "user@example.com"


async def test_token_cache_fill_cannot_overwrite_concurrent_disable(
    app_context, monkeypatch
):
    async with app_context.storage.transaction() as session:
        user = await app_context.storage.user_repo.create_user(
            session, "racing", "hash", "user"
        )
        await session.flush()
        user_id = user.id
    token = await create_access_token(data={"sub": "racing"}, app_context=app_context)
    entered = asyncio.Event()
    release = asyncio.Event()
    original = app_context.storage.user_repo.get_user_by_username
    first = True

    async def delayed(session, username):
        nonlocal first
        record = await original(session, username)
        if first and username == "racing":
            first = False
            entered.set()
            await release.wait()
        return record

    monkeypatch.setattr(app_context.storage.user_repo, "get_user_by_username", delayed)
    lookup = asyncio.create_task(resolve_session_token(app_context, token))
    await entered.wait()
    disable = asyncio.create_task(
        app_context.user_service.update_account(action="disable", user_id=user_id)
    )
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(lookup, disable)
    assert not app_context.state.users.get("racing").is_active
    assert await resolve_session_token(app_context, token) is None


def test_verify_password_bcrypt_over_72_bytes_and_malformed_hash():
    import bcrypt

    prefix = "a" * 72
    legacy_hash = bcrypt.hashpw(prefix.encode("utf-8"), bcrypt.gensalt()).decode(
        "utf-8"
    )
    assert verify_password(prefix, legacy_hash) is True
    # Over 72 UTF-8 bytes must be rejected rather than silently truncated
    assert verify_password(prefix + "extra", legacy_hash) is False
    assert verify_password("any", "not-a-valid-hash") is False
    assert verify_password("any", "$argon2id$corrupt") is False


async def test_integration_token_rejected_when_passed_in_cookie(
    admin_auth_client, unauth_client
):
    issued = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Cookie Rejected", "permissions": ["servers:read"]},
    )
    assert issued.status_code == 201, issued.text
    token = issued.json()["token"]
    assert token.startswith("bsm_it_")

    unauth_client.cookies.set("access_token_cookie", token)
    try:
        res = await unauth_client.get("/api/v1/account")
        assert res.status_code == 401
    finally:
        unauth_client.cookies.clear()


async def test_inactive_user_rejected_with_valid_password(
    app_context, unauth_client, test_user
):
    await app_context.user_service.update_account(
        action="disable", username=test_user.username
    )
    assert (
        await authenticate_user(app_context, test_user.username, "testpassword") is None
    )
    res = await unauth_client.post(
        "/api/v1/auth/token",
        data={"username": test_user.username, "password": "testpassword"},
    )
    assert res.status_code == 401


async def test_cookie_mutations_fail_closed_when_authenticated_proof_is_missing(
    auth_client, monkeypatch
):
    from bedrock_server_manager.web.middleware import auth

    async def identity(request):
        request.state.credential_source = "cookie"
        return UserResponse(id=1, username="testuser", role="user", is_active=True)

    monkeypatch.setattr(auth, "get_current_user_optional", identity)
    response = await auth_client.post(
        "/api/v1/account/theme", json={"theme": "default"}
    )
    assert response.status_code == 403
    assert "CSRF" in response.text


async def test_invalid_cookie_clears_only_cookie_authentication(auth_client):
    cookie = {"Cookie": "access_token_cookie=invalid-token"}
    response = await auth_client.get("/api/v1/account", headers=cookie)
    assert response.status_code == 401
    assert response.headers["X-BSM-Session-Invalid"] == "1"
    assert 'access_token_cookie=""' in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]
    bearer = await auth_client.get(
        "/api/v1/account", headers={**cookie, "Authorization": "Bearer invalid-token"}
    )
    assert bearer.status_code == 401
    assert "set-cookie" not in bearer.headers


async def test_legacy_bcrypt_login_upgrades_hash_without_revoking_existing_sessions(
    auth_client, app_context
):
    async with app_context.storage.transaction() as session:
        user = await session.scalar(select(User).where(User.username == "testuser"))
        user.hashed_password = bcrypt.hashpw(
            b"testpassword", bcrypt.gensalt(rounds=4)
        ).decode()
        revision = user.auth_revision
    login = await auth_client.post(
        "/api/v1/auth/token", data={"username": "testuser", "password": "testpassword"}
    )
    assert login.status_code == 200, login.text
    async with app_context.storage.transaction() as session:
        user = await session.scalar(select(User).where(User.username == "testuser"))
        assert user.hashed_password.startswith("$argon2id$")
        assert user.auth_revision == revision
    assert (await auth_client.get("/api/v1/account")).status_code == 200


async def test_unknown_accounts_do_not_skip_password_verification(
    app_context, test_user, monkeypatch
):
    verify = AsyncMock(return_value=False)
    monkeypatch.setattr(
        "bedrock_server_manager.web.security.auth.verify_password_async", verify
    )
    assert (
        await authenticate_user(app_context, "unknown-account", "any password") is None
    )
    verify.assert_awaited_once()
    assert verify.call_args.args[1].startswith("$argon2id$")


async def test_new_password_policy_keeps_legacy_login_and_accepts_long_passphrases(
    auth_client,
):
    assert (
        await auth_client.post(
            "/api/v1/auth/token",
            data={"username": "testuser", "password": "testpassword"},
        )
    ).status_code == 200
    for weak in [
        "tiny-pw",
        "PaSsWoRd",
        "12345678",
        "passwordpassword",
        "aaaaaaaaaaaaaaaa",
    ]:
        rejected = await auth_client.post(
            "/api/v1/account/change-password",
            json={"current_password": "testpassword", "new_password": weak},
        )
        assert rejected.status_code == 422
        assert weak not in rejected.text
    changed = await auth_client.post(
        "/api/v1/account/change-password",
        json={"current_password": "testpassword", "new_password": "Otter42!"},
    )
    assert changed.status_code == 200, changed.text
    assert (
        await auth_client.post(
            "/api/v1/auth/token", data={"username": "testuser", "password": "Otter42!"}
        )
    ).status_code == 200
    long_password = "a long memorable Unicode passphrase 🦊 " * 4
    changed = await auth_client.post(
        "/api/v1/account/change-password",
        json={"current_password": "Otter42!", "new_password": long_password},
    )
    assert changed.status_code == 200, changed.text
    assert (
        await auth_client.post(
            "/api/v1/auth/token",
            data={"username": "testuser", "password": long_password},
        )
    ).status_code == 200
