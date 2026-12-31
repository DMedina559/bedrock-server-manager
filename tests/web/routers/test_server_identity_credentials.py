"""Integration and unit tests for Bedrock server identity key credentials."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from bedrock_server_manager.api.server import send_command
from bedrock_server_manager.bedrock.server.identity import parse_identity_pem
from bedrock_server_manager.error import BlockedCommandError, UserInputError
from bedrock_server_manager.models import SendCommandRequest


def _generate_p384_pem(*, passphrase: bytes | None = None) -> str:
    key = ec.generate_private_key(ec.SECP384R1())
    enc: serialization.KeySerializationEncryption = (
        serialization.BestAvailableEncryption(passphrase)
        if passphrase
        else serialization.NoEncryption()
    )
    return str(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=enc,
        ).decode("utf-8")
    )


def _generate_p256_pem() -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    return str(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
    )


def _generate_rsa_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return str(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
    )


def test_parse_identity_pem_validation():
    """Validate unencrypted P-384 keys and reject encrypted, wrong-curve, or non-EC keys."""
    valid_pem = _generate_p384_pem()
    parsed = parse_identity_pem(valid_pem.encode("utf-8"))
    assert parsed.curve == "secp384r1"
    assert parsed.fingerprint.startswith("sha256:")
    assert len(parsed.fingerprint) == len("sha256:") + 64

    with pytest.raises(UserInputError, match="empty"):
        parse_identity_pem(b"   ")

    with pytest.raises(UserInputError, match="passphrase"):
        parse_identity_pem(_generate_p384_pem(passphrase=b"secret").encode("utf-8"))

    with pytest.raises(UserInputError, match="secp384r1"):
        parse_identity_pem(_generate_p256_pem().encode("utf-8"))

    with pytest.raises(UserInputError, match="elliptic curve"):
        parse_identity_pem(_generate_rsa_pem().encode("utf-8"))

    with pytest.raises(UserInputError, match="Invalid server identity PEM"):
        parse_identity_pem(b"not a pem key")


@pytest.mark.parametrize(
    "cmd",
    [
        "serveridentity",
        "serveridentity status",
        "serveridentity save",
        "serveridentity delete",
        "/SERVERIDENTITY delete",
    ],
)
async def test_send_command_blocks_serveridentity(
    app_context, real_bedrock_server, cmd
):
    """Ensure general send_command blocks all serveridentity subcommands."""
    with pytest.raises(BlockedCommandError):
        await send_command(
            SendCommandRequest(
                server_name=real_bedrock_server.server_name,
                command=cmd,
            ),
            app_context=app_context,
        )


async def test_server_identity_credentials_http_lifecycle(
    admin_auth_client, auth_client, unauth_client, real_bedrock_server, monkeypatch
):
    """Test list, get, import, export, BDS save, delete, and RBAC on /credentials/servers."""
    name = real_bedrock_server.server_name
    key_path = Path(real_bedrock_server.paths.server_identity_key_path)

    # RBAC checks
    assert (await unauth_client.get("/api/v1/credentials/servers")).status_code == 401
    assert (await auth_client.get("/api/v1/credentials/servers")).status_code == 403
    assert (
        await auth_client.put(
            f"/api/v1/credentials/servers/{name}",
            json={"pem": _generate_p384_pem()},
        )
    ).status_code == 403

    # Initially unconfigured
    resp = await admin_auth_client.get("/api/v1/credentials/servers")
    assert resp.status_code == 200
    items = resp.json()["servers"]
    match = next(item for item in items if item["server_name"] == name)
    assert match["readiness"] == "unconfigured"
    assert match["configured"] is False
    assert match["fingerprint"] is None

    # Save while stopped fails cleanly
    save_stopped = await admin_auth_client.post(
        f"/api/v1/credentials/servers/{name}/save"
    )
    assert save_stopped.status_code == 409

    # Import invalid PEM rejected without writing
    bad_import = await admin_auth_client.put(
        f"/api/v1/credentials/servers/{name}",
        json={"pem": _generate_p256_pem()},
    )
    assert bad_import.status_code == 400
    assert not key_path.exists()

    # Import valid P-384 PEM while stopped
    pem_one = _generate_p384_pem()
    imp = await admin_auth_client.put(
        f"/api/v1/credentials/servers/{name}",
        json={"pem": pem_one},
    )
    assert imp.status_code == 200
    imp_data = imp.json()
    assert imp_data["restart_required"] is False
    assert imp_data["identity"]["configured"] is True
    assert imp_data["identity"]["readiness"] == "configured"
    assert imp_data["identity"]["curve"] == "secp384r1"
    assert imp_data["identity"]["fingerprint"].startswith("sha256:")
    assert key_path.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

    # Get single status returns non-secret metadata only
    get_one = await admin_auth_client.get(f"/api/v1/credentials/servers/{name}")
    assert get_one.status_code == 200
    assert "BEGIN PRIVATE KEY" not in get_one.text
    assert (
        get_one.json()["identity"]["fingerprint"] == imp_data["identity"]["fingerprint"]
    )

    # Export returns validated PEM with no-store header
    exp = await admin_auth_client.get(f"/api/v1/credentials/servers/{name}/export")
    assert exp.status_code == 200
    assert exp.headers["cache-control"] == "no-store"
    assert "application/x-pem-file" in exp.headers["content-type"]
    assert exp.text.strip() == pem_one.strip()

    # Delete while stopped removes file
    delete_resp = await admin_auth_client.delete(f"/api/v1/credentials/servers/{name}")
    assert delete_resp.status_code == 200
    assert delete_resp.json()["deleted"] is True
    assert delete_resp.json()["restart_required"] is False
    assert delete_resp.json()["identity"]["configured"] is False
    assert not key_path.exists()

    # Generate using BSM's built-in P-384 generator while stopped
    gen_resp = await admin_auth_client.post(
        f"/api/v1/credentials/servers/{name}/generate",
        json={"overwrite": False},
    )
    assert gen_resp.status_code == 200
    gen_fp = gen_resp.json()["identity"]["fingerprint"]
    assert gen_resp.json()["identity"]["configured"] is True
    assert gen_resp.json()["identity"]["curve"] == "secp384r1"
    assert gen_resp.json()["restart_required"] is False
    assert "BEGIN EC PRIVATE KEY" in key_path.read_text(encoding="utf-8")

    # Idempotent when overwrite=False
    gen_again = await admin_auth_client.post(
        f"/api/v1/credentials/servers/{name}/generate",
        json={"overwrite": False},
    )
    assert gen_again.status_code == 200
    assert gen_again.json()["identity"]["fingerprint"] == gen_fp

    # Rotates to a new fingerprint when overwrite=True
    gen_rotate = await admin_auth_client.post(
        f"/api/v1/credentials/servers/{name}/generate",
        json={"overwrite": True},
    )
    assert gen_rotate.status_code == 200
    assert gen_rotate.json()["identity"]["fingerprint"] != gen_fp

    # Delete generated key and confirm export returns 404
    assert (
        await admin_auth_client.delete(f"/api/v1/credentials/servers/{name}")
    ).status_code == 200
    assert (
        await admin_auth_client.get(f"/api/v1/credentials/servers/{name}/export")
    ).status_code == 404

    # Simulate running server invoking BDS built-in serveridentity save & delete
    pem_two = _generate_p384_pem()
    sent_commands: list[str] = []

    async def fake_is_running(*_args, **_kwargs) -> bool:
        return True

    async def fake_send_command(cmd: str) -> None:
        sent_commands.append(cmd)
        if cmd == "serveridentity save":
            key_path.parent.mkdir(parents=True, exist_ok=True)
            key_path.write_text(pem_two, encoding="utf-8")
        elif cmd == "serveridentity delete":
            key_path.unlink(missing_ok=True)

    monkeypatch.setattr(real_bedrock_server, "is_running", fake_is_running)
    monkeypatch.setattr(real_bedrock_server, "send_command", fake_send_command)

    save_running = await admin_auth_client.post(
        f"/api/v1/credentials/servers/{name}/save"
    )
    assert save_running.status_code == 200
    assert sent_commands[-1] == "serveridentity save"
    assert save_running.json()["identity"]["configured"] is True
    assert save_running.json()["identity"]["server_running"] is True

    delete_running = await admin_auth_client.delete(
        f"/api/v1/credentials/servers/{name}"
    )
    assert delete_running.status_code == 200
    assert sent_commands[-1] == "serveridentity delete"
    assert delete_running.json()["deleted"] is True
    assert delete_running.json()["restart_required"] is True
    assert not key_path.exists()
