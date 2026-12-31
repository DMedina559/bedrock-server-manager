"""End-to-end tests for passkeys (WebAuthn), unified .key credential stores, and step-up hardening."""

from __future__ import annotations

import asyncio
import hashlib
import json
import struct
import time
import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bedrock_server_manager.credentials import (
    BACKUP_KEYRING_HEADER,
    BackupCredentials,
)
from bedrock_server_manager.db.models import (
    AuthSecurityEvent,
    LoginSession,
    PasskeyChallenge,
    User,
)
from bedrock_server_manager.services.auth.webauthn import (
    FLAG_AT,
    FLAG_BE,
    FLAG_BS,
    FLAG_UP,
    FLAG_UV,
    b64url_encode,
)


def _cbor_uint(major: int, value: int) -> bytes:
    prefix = major << 5
    if value < 24:
        return bytes([prefix | value])
    if value < 256:
        return bytes([prefix | 24, value])
    if value < 65536:
        return bytes([prefix | 25]) + struct.pack(">H", value)
    return bytes([prefix | 26]) + struct.pack(">I", value)


def _cbor_encode(value) -> bytes:
    if isinstance(value, int):
        if value >= 0:
            return _cbor_uint(0, value)
        return _cbor_uint(1, -1 - value)
    if isinstance(value, bytes):
        return _cbor_uint(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return _cbor_uint(3, len(raw)) + raw
    if isinstance(value, list):
        return _cbor_uint(4, len(value)) + b"".join(
            _cbor_encode(item) for item in value
        )
    if isinstance(value, dict):
        parts = [_cbor_uint(5, len(value))]
        for k, v in value.items():
            parts.append(_cbor_encode(k))
            parts.append(_cbor_encode(v))
        return b"".join(parts)
    raise TypeError(f"Unsupported CBOR test type: {type(value)}")


class FakeAuthenticator:
    """Simulated FIDO2/WebAuthn authenticator supporting ES256 and EdDSA."""

    def __init__(self, *, alg: str = "ES256", sign_count: int = 1):
        self.alg = alg
        self.sign_count = sign_count
        self.credential_id_bytes = uuid.uuid4().bytes + uuid.uuid4().bytes
        self.credential_id = b64url_encode(self.credential_id_bytes)
        self.aaguid = uuid.UUID("00000000-0000-0000-0000-000000000001").bytes
        if alg == "ES256":
            self.private_key = ec.generate_private_key(ec.SECP256R1())
            numbers = self.private_key.public_key().public_numbers()
            x = numbers.x.to_bytes(32, "big")
            y = numbers.y.to_bytes(32, "big")
            self.cose_key = _cbor_encode({1: 2, 3: -7, -1: 1, -2: x, -3: y})
        elif alg == "EdDSA":
            self.private_key = ed25519.Ed25519PrivateKey.generate()
            x = self.private_key.public_key().public_bytes_raw()
            self.cose_key = _cbor_encode({1: 1, 3: -8, -1: 6, -2: x})
        else:
            raise ValueError(f"Unsupported algorithm: {alg}")

    def create(
        self,
        *,
        challenge: str,
        rp_id: str = "testserver",
        origin: str = "http://testserver",
        uv: bool = True,
        transports: list[str] | None = None,
    ) -> dict:
        client_data = json.dumps(
            {
                "type": "webauthn.create",
                "challenge": challenge,
                "origin": origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")
        rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
        flags = FLAG_UP | FLAG_AT | FLAG_BE | FLAG_BS | (FLAG_UV if uv else 0)
        auth_data = (
            rp_id_hash
            + bytes([flags])
            + struct.pack(">I", self.sign_count)
            + self.aaguid
            + struct.pack(">H", len(self.credential_id_bytes))
            + self.credential_id_bytes
            + self.cose_key
        )
        attestation = _cbor_encode(
            {"fmt": "none", "attStmt": {}, "authData": auth_data}
        )
        return {
            "id": self.credential_id,
            "rawId": self.credential_id,
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url_encode(client_data),
                "attestationObject": b64url_encode(attestation),
                "transports": transports or ["internal", "hybrid"],
            },
        }

    def get(
        self,
        *,
        challenge: str,
        rp_id: str = "testserver",
        origin: str = "http://testserver",
        uv: bool = True,
        increment: int = 1,
    ) -> dict:
        self.sign_count += increment
        client_data = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": challenge,
                "origin": origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")
        rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
        flags = FLAG_UP | FLAG_BE | FLAG_BS | (FLAG_UV if uv else 0)
        auth_data = rp_id_hash + bytes([flags]) + struct.pack(">I", self.sign_count)
        signed_payload = auth_data + hashlib.sha256(client_data).digest()
        if self.alg == "ES256":
            signature = self.private_key.sign(signed_payload, ec.ECDSA(hashes.SHA256()))
        else:
            signature = self.private_key.sign(signed_payload)
        return {
            "id": self.credential_id,
            "rawId": self.credential_id,
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url_encode(client_data),
                "authenticatorData": b64url_encode(auth_data),
                "signature": b64url_encode(signature),
            },
        }


async def test_backup_keyring_uses_credentials_directory(app_context):
    """Backup keyring lives in credentials/backup.key with no legacy security/ directory."""
    config_dir = Path(app_context.config_dir)
    credentials_dir = config_dir / "credentials"
    credentials_dir.mkdir(parents=True, exist_ok=True)

    # 1. Backup keyring stored in credentials/backup.key (# BSM-KEYRING-V1)
    backup_creds = BackupCredentials(str(config_dir))
    rotated = backup_creds.rotate()
    assert (
        backup_creds.get().secret.get_secret_value()
        == rotated.secret.get_secret_value()
    )
    assert (credentials_dir / "backup.key").is_file()
    assert (
        (credentials_dir / "backup.key")
        .read_text(encoding="utf-8")
        .startswith(BACKUP_KEYRING_HEADER)
    )
    assert not (config_dir / "security").exists()


@pytest.mark.parametrize("alg", ["ES256", "EdDSA"])
async def test_passkey_registration_login_and_step_up_verification(
    auth_client, unauth_client, app_context, test_user, alg
):
    authenticator = FakeAuthenticator(alg=alg)

    # 1. Begin & complete registration
    begin = await auth_client.post("/api/v1/account/security/passkeys/register/options")
    assert begin.status_code == 200, begin.text
    options = begin.json()
    challenge = options["public_key"]["challenge"]
    assert options["public_key"]["rp"]["id"] == "testserver"

    created = await auth_client.post(
        "/api/v1/account/security/passkeys/register/verify",
        json={
            "challenge_id": options["challenge_id"],
            "name": f"YubiKey ({alg})",
            "credential": authenticator.create(challenge=challenge),
        },
    )
    assert created.status_code == 201, created.text
    passkey_info = created.json()
    passkey_id = passkey_info["id"]
    assert passkey_info["name"] == f"YubiKey ({alg})"
    assert passkey_info["active"] is True
    assert "public_key" not in passkey_info

    # Duplicate registration of same credential ID is rejected
    dup_begin = await auth_client.post(
        "/api/v1/account/security/passkeys/register/options"
    )
    assert authenticator.credential_id in [
        item["id"] for item in dup_begin.json()["public_key"]["excludeCredentials"]
    ]

    # 2. Security status & list passkeys reflect enrolled passkey
    sec_status = (await auth_client.get("/api/v1/account/security")).json()
    assert sec_status["passkeys_enabled"] is True
    assert sec_status["passkey_count"] == 1

    listed = await auth_client.get("/api/v1/account/security/passkeys")
    assert listed.status_code == 200
    assert len(listed.json()) == 1 and listed.json()[0]["id"] == passkey_id

    # 3. Rename passkey
    renamed = await auth_client.patch(
        f"/api/v1/account/security/passkeys/{passkey_id}",
        json={"name": "Primary Passkey"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Primary Passkey"

    # 4. Passwordless login with passkey (Bearer mode & Cookie mode)
    login_opts = await unauth_client.post(
        "/api/v1/auth/passkey/options", json={"username": test_user.username}
    )
    assert login_opts.status_code == 200, login_opts.text
    login_data = login_opts.json()
    assert login_data["public_key"]["allowCredentials"][0]["id"] == (
        authenticator.credential_id
    )

    login_res = await unauth_client.post(
        "/api/v1/auth/passkey/verify",
        json={
            "challenge_id": login_data["challenge_id"],
            "credential": authenticator.get(
                challenge=login_data["public_key"]["challenge"]
            ),
            "remember_me": True,
        },
    )
    assert login_res.status_code == 200, login_res.text
    bearer_token = login_res.json()["access_token"]
    assert bearer_token
    me = await unauth_client.get(
        "/api/v1/account", headers={"Authorization": f"Bearer {bearer_token}"}
    )
    assert me.status_code == 200 and me.json()["username"] == test_user.username

    # Discoverable (usernameless) login in Cookie mode
    disc_opts = await unauth_client.post("/api/v1/auth/passkey/options", json={})
    assert disc_opts.status_code == 200
    assert disc_opts.json()["public_key"]["allowCredentials"] == []
    cookie_login = await unauth_client.post(
        "/api/v1/auth/passkey/verify",
        headers={"X-BSM-Auth-Mode": "cookie", "Origin": "http://testserver"},
        json={
            "challenge_id": disc_opts.json()["challenge_id"],
            "credential": authenticator.get(
                challenge=disc_opts.json()["public_key"]["challenge"]
            ),
        },
    )
    assert cookie_login.status_code == 200
    assert cookie_login.json()["access_token"] == ""
    assert "access_token_cookie" in cookie_login.cookies

    # 5. Step-up verification using passkey after verified_at expires
    account_info = (await auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as session:
        await session.execute(
            update(LoginSession)
            .where(LoginSession.id == account_info["session_id"])
            .values(verified_at=0)
        )
    # Deleting passkey while unverified requires recent auth
    denied = await auth_client.delete(f"/api/v1/account/security/passkeys/{passkey_id}")
    assert denied.status_code == 403
    assert denied.headers["X-BSM-Recent-Auth"] == "required"

    step_opts = await auth_client.post(
        "/api/v1/account/security/passkeys/verify/options"
    )
    assert step_opts.status_code == 200
    step_verified = await auth_client.post(
        "/api/v1/account/security/passkeys/verify",
        json={
            "challenge_id": step_opts.json()["challenge_id"],
            "credential": authenticator.get(
                challenge=step_opts.json()["public_key"]["challenge"]
            ),
        },
    )
    assert step_verified.status_code == 200
    assert step_verified.json()["verified_until"] > int(time.time())

    # 6. Counter regression (cloned authenticator) is rejected and logged
    bad_opts = await unauth_client.post("/api/v1/auth/passkey/options", json={})
    cloned = await unauth_client.post(
        "/api/v1/auth/passkey/verify",
        json={
            "challenge_id": bad_opts.json()["challenge_id"],
            "credential": authenticator.get(
                challenge=bad_opts.json()["public_key"]["challenge"],
                increment=0,
            ),
        },
    )
    assert cloned.status_code == 401
    assert "regression" in cloned.json()["error"]["message"].lower()

    # 7. Revoke passkey after step-up verification
    revoked = await auth_client.delete(
        f"/api/v1/account/security/passkeys/{passkey_id}"
    )
    assert revoked.status_code == 200


async def test_passkey_satisfies_require_admin_mfa_policy(
    admin_auth_client, app_context
):
    await app_context.settings.set("security.require_admin_mfa", True)
    # Without TOTP or passkey enrolled, admin routes outside security enrollment are blocked
    blocked = await admin_auth_client.get("/api/v1/settings/get")
    assert blocked.status_code == 403
    assert blocked.headers.get("X-BSM-MFA-Enrollment") == "required"

    # Admin can enroll a passkey while mfa_enrollment_required is active
    authenticator = FakeAuthenticator()
    begin = await admin_auth_client.post(
        "/api/v1/account/security/passkeys/register/options"
    )
    assert begin.status_code == 200, begin.text
    created = await admin_auth_client.post(
        "/api/v1/account/security/passkeys/register/verify",
        json={
            "challenge_id": begin.json()["challenge_id"],
            "name": "Admin Hardware Key",
            "credential": authenticator.create(
                challenge=begin.json()["public_key"]["challenge"]
            ),
        },
    )
    assert created.status_code == 201, created.text
    passkey_id = created.json()["id"]

    # Admin now has full permissions!
    allowed = await admin_auth_client.get("/api/v1/settings/get")
    assert allowed.status_code == 200

    # Admin cannot revoke their sole MFA factor while require_admin_mfa is True
    cannot_remove = await admin_auth_client.delete(
        f"/api/v1/account/security/passkeys/{passkey_id}"
    )
    assert cannot_remove.status_code == 403


async def test_sensitive_mutations_require_recent_verification_and_disable_revokes_tokens(
    admin_auth_client, auth_client, app_context, test_user, real_bedrock_server
):
    # Issue an integration token for test_user, then disable and re-enable test_user
    issued = await auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "CI Token", "permissions": ["account:read"]},
    )
    assert issued.status_code == 201
    raw_token = issued.json()["token"]

    await app_context.user_service.update_account(
        action="disable", user_id=test_user.id
    )
    await app_context.user_service.update_account(action="enable", user_id=test_user.id)
    assert (await app_context.access_service.authenticate(raw_token)) is None

    # Expire recent verification on admin_auth_client session
    account = (await admin_auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as session:
        await session.execute(
            update(LoginSession)
            .where(LoginSession.id == account["session_id"])
            .values(verified_at=0)
        )

    for method, path, body in [
        ("POST", "/api/v1/credentials/host/backup/rotate", None),
        ("POST", "/api/v1/credentials/host/jwt/rotate", None),
        ("POST", "/api/v1/credentials/host/mfa/rotate", None),
        ("PUT", "/api/v1/credentials/plugins/any", {"credentials": {}}),
        ("POST", "/api/v1/credentials/plugins/any/generate", {"force": False}),
        ("DELETE", "/api/v1/credentials/plugins/any", None),
        (
            "POST",
            f"/api/v1/server/{real_bedrock_server.server_name}/backups/example.bsmbackup/export",
            {},
        ),
        ("DELETE", f"/api/v1/server/{real_bedrock_server.server_name}/delete", None),
        ("POST", "/api/v1/settings/set", {"key": "retention.downloads", "value": 5}),
    ]:
        response = await admin_auth_client.request(method, path, json=body)
        assert response.status_code == 403, (method, path, response.text)
        assert response.headers.get("X-BSM-Recent-Auth") == "required"


async def enroll(client):
    device = FakeAuthenticator(sign_count=0)
    options = (
        await client.post("/api/v1/account/security/passkeys/register/options")
    ).json()
    created = await client.post(
        "/api/v1/account/security/passkeys/register/verify",
        json={
            "challenge_id": options["challenge_id"],
            "credential": device.create(challenge=options["public_key"]["challenge"]),
        },
    )
    assert created.status_code == 201, created.text
    return device, created.json()


async def assertion(client, device, *, uv=True, step_up=False):
    path = (
        "/api/v1/account/security/passkeys/verify/options"
        if step_up
        else "/api/v1/auth/passkey/options"
    )
    options = (await client.post(path, json={})).json()
    return {
        "challenge_id": options["challenge_id"],
        "credential": device.get(
            challenge=options["public_key"]["challenge"], uv=uv, increment=0
        ),
    }


async def test_passkey_only_admin_cannot_use_password_alone(
    admin_auth_client, unauth_client, app_context
):
    from bedrock_server_manager.web.security.auth import get_password_hash_async

    await app_context.settings.set("security.require_admin_mfa", True)
    await enroll(admin_auth_client)
    async with app_context.storage.transaction() as session:
        owner = await session.scalar(select(User).where(User.role == "admin"))
        username = owner.username
        owner.hashed_password = await get_password_hash_async("AuditPassword42!")
    response = await unauth_client.post(
        "/api/v1/auth/token",
        data={"username": username, "password": "AuditPassword42!"},
    )
    assert response.status_code == 401
    assert response.headers["X-BSM-MFA"] == "passkey"
    assert "access_token_cookie" not in response.cookies
    response = await admin_auth_client.post(
        "/api/v1/account/security/verify", json={"password": "AuditPassword42!"}
    )
    assert response.status_code == 401
    assert response.headers["X-BSM-MFA"] == "passkey"


async def test_user_verification_required_for_login_and_step_up(
    auth_client, unauth_client
):
    device, _ = await enroll(auth_client)
    for client, step_up, path in [
        (unauth_client, False, "/api/v1/auth/passkey/verify"),
        (auth_client, True, "/api/v1/account/security/passkeys/verify"),
    ]:
        response = await client.post(
            path, json=await assertion(client, device, uv=False, step_up=step_up)
        )
        assert response.status_code == 401, response.text


async def test_registration_requires_user_verification(auth_client):
    device = FakeAuthenticator()
    options = (
        await auth_client.post("/api/v1/account/security/passkeys/register/options")
    ).json()
    assert (
        options["public_key"]["authenticatorSelection"]["userVerification"]
        == "required"
    )
    response = await auth_client.post(
        "/api/v1/account/security/passkeys/register/verify",
        json={
            "challenge_id": options["challenge_id"],
            "credential": device.create(
                challenge=options["public_key"]["challenge"], uv=False
            ),
        },
    )
    assert response.status_code == 400


async def test_concurrent_zero_counter_challenge_is_consumed_once(
    auth_client, unauth_client, monkeypatch
):
    device, _ = await enroll(auth_client)
    original = AsyncSession.get

    for step_up in (False, True):
        client = auth_client if step_up else unauth_client
        payload = await assertion(client, device, step_up=step_up)
        both_read = asyncio.Event()
        reads = 0

        async def synchronized_get(
            self,
            entity,
            ident,
            *args,
            cid=payload["challenge_id"],
            br=both_read,
            **kwargs,
        ):
            nonlocal reads
            row = await original(self, entity, ident, *args, **kwargs)
            if entity is PasskeyChallenge and ident == cid:
                reads += 1
                if reads == 2:
                    br.set()
                await asyncio.wait_for(br.wait(), 5)
            return row

        with monkeypatch.context() as fault:
            fault.setattr(AsyncSession, "get", synchronized_get)
            path = (
                "/api/v1/account/security/passkeys/verify"
                if step_up
                else "/api/v1/auth/passkey/verify"
            )
            responses = await asyncio.gather(
                *[client.post(path, json=payload) for _ in range(2)]
            )
        assert sorted(r.status_code for r in responses) == [200, 401], [
            r.text for r in responses
        ]


async def test_revoked_passkey_cannot_finish_new_login(
    auth_client, unauth_client, app_context, monkeypatch
):
    device, key = await enroll(auth_client)
    payload = await assertion(unauth_client, device)
    service = app_context.session_service
    original = service.complete_passkey_login

    async def revoke_before_return(payload, request):
        username, proof = await original(payload, request)
        await service.revoke_passkey(proof.owner_id, key["id"])
        return username, proof

    monkeypatch.setattr(service, "complete_passkey_login", revoke_before_return)
    response = await unauth_client.post("/api/v1/auth/passkey/verify", json=payload)
    assert response.status_code == 401, response.text


async def test_oversized_auth_body_and_chunked_body_rejected(unauth_client):
    response = await unauth_client.post(
        "/api/v1/auth/passkey/verify", content=b"x" * 65537
    )
    assert response.status_code == 413

    async def chunks():
        for _ in range(5):
            yield b"x" * 16384

    response = await unauth_client.post("/api/v1/auth/passkey/verify", content=chunks())
    assert response.status_code == 413


async def test_concurrent_counter_rejection_keeps_audit_event(
    auth_client, unauth_client, app_context, monkeypatch
):
    from bedrock_server_manager.db.models import PasskeyCredential

    service = app_context.session_service.passkeys
    device, key = await enroll(auth_client)
    options = (await unauth_client.post("/api/v1/auth/passkey/options", json={})).json()
    payload = {
        "challenge_id": options["challenge_id"],
        "credential": device.get(challenge=options["public_key"]["challenge"]),
    }
    original = service._verify

    async def advance_counter(function, **kwargs):
        verified = await original(function, **kwargs)
        async with app_context.storage.transaction() as session:
            await session.execute(
                update(PasskeyCredential)
                .where(PasskeyCredential.id == key["id"])
                .values(sign_count=verified.sign_count)
            )
        return verified

    monkeypatch.setattr(service, "_verify", advance_counter)
    response = await unauth_client.post("/api/v1/auth/passkey/verify", json=payload)
    assert response.status_code == 401
    async with app_context.storage.transaction() as session:
        event = await session.scalar(
            select(AuthSecurityEvent).where(
                AuthSecurityEvent.action == "passkey_clone_detected"
            )
        )
        assert event is not None


async def test_assertion_must_match_origin_rp_and_challenge(auth_client, unauth_client):
    device, _ = await enroll(auth_client)
    for change in ("origin", "rp_id", "challenge"):
        options = (
            await unauth_client.post("/api/v1/auth/passkey/options", json={})
        ).json()
        args = {"challenge": options["public_key"]["challenge"], "increment": 0}
        args[change] = (
            "https://untrusted.example" if change == "origin" else "untrusted.example"
        )
        response = await unauth_client.post(
            "/api/v1/auth/passkey/verify",
            json={
                "challenge_id": options["challenge_id"],
                "credential": device.get(**args),
            },
        )
        assert response.status_code == 401


async def test_enrollment_revokes_other_password_sessions(
    auth_client, app_context, test_user
):
    from jose import jwt

    from bedrock_server_manager.web.security.auth import create_access_token

    other = await create_access_token(app_context, {"sub": test_user.username})
    other_session = jwt.get_unverified_claims(other)["sid"]
    await enroll(auth_client)
    assert await app_context.session_service.validate(other_session) is None
    assert (await auth_client.get("/api/v1/account")).status_code == 200


async def test_old_password_only_session_cannot_inherit_enrolled_factor(
    auth_client, app_context
):
    from bedrock_server_manager.db.models import LoginSession

    await enroll(auth_client)
    account = (await auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as session:
        await session.execute(
            update(LoginSession)
            .where(LoginSession.id == account["session_id"])
            .values(factor_verified=False, authentication_method="unknown")
        )
    response = await auth_client.get("/api/v1/account")
    assert response.status_code == 401
    assert response.headers["X-BSM-Session-Invalid"] == "1"


async def test_backup_recovery_secret_requires_recent_interactive_auth(
    admin_auth_client, app_context, monkeypatch
):
    account = (await admin_auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as session:
        await session.execute(
            update(LoginSession)
            .where(LoginSession.id == account["session_id"])
            .values(verified_at=0)
        )
    export = AsyncMock(return_value="private-key")
    monkeypatch.setattr(app_context.credentials, "backup_emergency_kit", export)
    response = await admin_auth_client.get(
        "/api/v1/credentials/host/backup/example/emergency-kit"
    )
    assert response.status_code == 403
    assert response.headers["X-BSM-Recent-Auth"] == "required"
    export.assert_not_awaited()

    # Plugin credential mutations also require recent interactive verification
    for method, path, body in (
        ("PUT", "/api/v1/credentials/plugins/demo", {"credentials": {"k": "v"}}),
        ("DELETE", "/api/v1/credentials/plugins/demo", None),
        ("POST", "/api/v1/credentials/plugins/demo/generate", {"force": False}),
    ):
        resp = await admin_auth_client.request(method, path, json=body)
        assert resp.status_code == 403, (method, path, resp.text)
        assert resp.headers["X-BSM-Recent-Auth"] == "required"
