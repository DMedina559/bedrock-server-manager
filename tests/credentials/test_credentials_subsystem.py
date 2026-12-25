"""Tests for the dedicated credentials/ subsystem, generators, host rotation, and audit hardening."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import pyotp
import pytest
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, SecretBytes, SecretStr
from sqlalchemy import select

from bedrock_server_manager.backups.app import create_app_backup, restore_app_backup
from bedrock_server_manager.credentials import (
    GeneratedSecret,
    copy_credentials_tree,
    evaluate_credentials_status,
    generate_secret,
    generated_secret,
    sanitize_credentials_schema,
    validate_credentials_model,
)
from bedrock_server_manager.db.models import AccountSecurity, LoginSession
from bedrock_server_manager.error import ConfigurationError, UserInputError
from bedrock_server_manager.plugins.files import write_plugin_content
from bedrock_server_manager.plugins.installer import delete_user_plugin

# ---------------------------------------------------------------------------
# Generators & Pydantic declarative metadata
# ---------------------------------------------------------------------------


def test_generate_secret_kinds_and_validation():
    urlsafe = generate_secret("urlsafe", nbytes=32, prefix="whsec_")
    assert urlsafe.startswith("whsec_")
    assert len(urlsafe) > len("whsec_") + 32

    hex_val = generate_secret("hex", nbytes=24, prefix="k_")
    assert hex_val.startswith("k_")
    assert len(hex_val) == len("k_") + 48

    fernet_val = generate_secret("fernet")
    Fernet(fernet_val.encode("ascii"))

    uuid_val = generate_secret("uuid", prefix="id_")
    assert uuid_val.startswith("id_")
    assert len(uuid_val) == len("id_") + 32

    alpha = generate_secret("alphanumeric", nbytes=20)
    assert len(alpha) == 20
    assert alpha.isalnum()

    with pytest.raises(ValueError):
        generate_secret("fernet", prefix="bad_")
    with pytest.raises(ValueError):
        generate_secret("urlsafe", nbytes=4)
    with pytest.raises(ValueError):
        generate_secret("urlsafe", prefix="bad space!")
    with pytest.raises(ValueError):
        generated_secret(default_factory=lambda: "nope")
    with pytest.raises(ValueError):
        generated_secret(default="hardcoded")


# ---------------------------------------------------------------------------
# Audit C02 & C03: SecretBytes rejection & recursive schema sanitization
# ---------------------------------------------------------------------------


def test_secret_bytes_rejected_in_credentials_model():
    class BadCreds(BaseModel):
        token: SecretBytes

    with pytest.raises(ConfigurationError, match="SecretBytes"):
        validate_credentials_model(BadCreds)

    class NestedBad(BaseModel):
        raw: SecretBytes

    class OuterBad(BaseModel):
        nested: NestedBad

    with pytest.raises(ConfigurationError, match="SecretBytes"):
        validate_credentials_model(OuterBad)


def test_recursive_schema_sanitization_strips_nested_defaults_and_preserves_generate():
    class NestedAuth(BaseModel):
        secret: str = Field(default="leaked-default", examples=["ex1"])

    class ComplexCreds(BaseModel):
        auth: NestedAuth
        webhook: SecretStr | None = generated_secret(
            kind="urlsafe",
            nbytes=32,
            prefix="whsec_",
            auto_init=True,
            reveal_once=True,
        )
        fernet_key: Annotated[
            SecretStr | None,
            GeneratedSecret(kind="fernet", auto_init=False),
        ] = None

    schema = sanitize_credentials_schema(ComplexCreds)
    nested_prop = schema["$defs"]["NestedAuth"]["properties"]["secret"]
    assert "default" not in nested_prop
    assert "examples" not in nested_prop
    assert nested_prop["writeOnly"] is True
    assert nested_prop["format"] == "password"

    assert schema["properties"]["webhook"]["x-bsm-generate"] == {
        "kind": "urlsafe",
        "nbytes": 32,
        "prefix": "whsec_",
        "auto_init": True,
        "reveal_once": True,
    }
    assert schema["properties"]["fernet_key"]["x-bsm-generate"] == {
        "kind": "fernet",
        "nbytes": 32,
        "prefix": "",
        "auto_init": False,
        "reveal_once": False,
    }


# ---------------------------------------------------------------------------
# Audit C04, C05, C09: Unified readiness, aliases, schema evolution
# ---------------------------------------------------------------------------


def test_optional_only_readiness_and_schema_evolution():
    class OptionalCreds(BaseModel):
        playerdb_token: SecretStr | None = None
        geyser_token: SecretStr | None = None

    empty_status = evaluate_credentials_status("opt_plugin", OptionalCreds, {}, None)
    assert empty_status["status"] == "unconfigured"
    assert empty_status["configured"] is False

    set_status = evaluate_credentials_status(
        "opt_plugin", OptionalCreds, {"playerdb_token": "abc"}, None
    )
    assert set_status["status"] == "configured"
    assert set_status["configured"] is True

    class StrictCreds(BaseModel):
        token: SecretStr = Field(min_length=10)

    invalid_status = evaluate_credentials_status(
        "strict_plugin", StrictCreds, {"token": "short"}, None
    )
    assert invalid_status["status"] == "invalid"
    assert invalid_status["configured"] is False


@pytest.mark.asyncio
async def test_aliased_credentials_roundtrip(app_context):
    class AliasedCreds(BaseModel):
        token: SecretStr = Field(alias="apiToken")
        optional_key: SecretStr | None = generated_secret(
            kind="hex", nbytes=16, alias="backupHex"
        )

    app_context.plugin_service.credentials_models["alias_plugin"] = AliasedCreds

    # Update via alias
    res = await app_context.credentials.plugins.update(
        "alias_plugin", {"apiToken": "super-secret-value"}
    )
    assert res["status"] == "configured"
    assert res["fields"]["apiToken"]["configured"] is True

    # Load validated model
    loaded = await app_context.credentials.plugins.load_validated("alias_plugin")
    assert loaded is not None
    assert loaded.token.get_secret_value() == "super-secret-value"

    # Generate via alias
    gen_fields, _, gen_status = await app_context.credentials.plugins.generate(
        "alias_plugin", fields=["backupHex"]
    )
    assert gen_fields == ["backupHex"]
    assert gen_status["fields"]["backupHex"]["configured"] is True

    # Delete single field via alias
    deleted, del_status = await app_context.credentials.plugins.delete(
        "alias_plugin", field="backupHex"
    )
    assert deleted is True
    assert del_status["fields"]["backupHex"]["configured"] is False


# ---------------------------------------------------------------------------
# Audit C01 & C10: Backup tree copying & Unicode key-file byte limits
# ---------------------------------------------------------------------------


def test_copy_credentials_tree_includes_special_plugin_names_and_excludes_staging(
    tmp_path,
):
    src = tmp_path / "credentials"
    (src / "plugins" / "data").mkdir(parents=True)
    (src / "plugins" / "tmp_example").mkdir(parents=True)
    (src / "plugins" / "demo" / "logs").mkdir(parents=True)

    (src / "jwt.key").write_text("jwt-secret\n", encoding="utf-8")
    (src / ".jwt.key.lock").write_text("", encoding="utf-8")
    (src / "mfa.key.next").write_text("staged\n", encoding="utf-8")
    (src / "plugins" / "data" / "credentials.json").write_text("{}", encoding="utf-8")
    (src / "plugins" / "tmp_example" / "credentials.json").write_text(
        "{}", encoding="utf-8"
    )
    (src / "plugins" / "demo" / "logs" / "api.key").write_text("k\n", encoding="utf-8")
    (src / "plugins" / "demo" / "session.lock").write_text("ok", encoding="utf-8")
    (src / "plugins" / "demo" / ".bsm-stale").write_text("tmp", encoding="utf-8")

    dst = tmp_path / "dst"
    copied = copy_credentials_tree(src, dst)
    rels = {rel for _, rel in copied}

    assert "jwt.key" in rels
    assert "plugins/data/credentials.json" in rels
    assert "plugins/tmp_example/credentials.json" in rels
    assert "plugins/demo/logs/api.key" in rels
    assert "plugins/demo/session.lock" in rels

    assert ".jwt.key.lock" not in rels
    assert "mfa.key.next" not in rels
    assert "plugins/demo/.bsm-stale" not in rels


def test_app_backup_preserves_plugin_named_data_and_tmp(tmp_path):
    cfg = tmp_path / "cfg"
    data = tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    write_plugin_content(
        str(cfg), "data", "credentials.json", {"k": "v1"}, scope="credentials"
    )
    write_plugin_content(
        str(cfg), "tmp_plugin", "credentials.json", {"k": "v2"}, scope="credentials"
    )

    archive_path = tmp_path / "app.bsmappbackup"
    db_url = f"sqlite:///{tmp_path / 'bsm.db'}"
    create_app_backup(
        str(cfg),
        str(data),
        db_url,
        output_path=archive_path,
        components={"credentials"},
        encrypt=False,
    )

    restore_cfg = tmp_path / "restore_cfg"
    restore_data = tmp_path / "restore_data"
    restore_cfg.mkdir()
    restore_data.mkdir()
    restore_app_backup(
        archive_path,
        str(restore_cfg),
        str(restore_data),
        f"sqlite:///{tmp_path / 'restore.db'}",
        components={"credentials"},
    )
    assert json.loads(
        (
            restore_cfg / "credentials" / "plugins" / "data" / "credentials.json"
        ).read_text(encoding="utf-8")
    ) == {"k": "v1"}
    assert json.loads(
        (
            restore_cfg / "credentials" / "plugins" / "tmp_plugin" / "credentials.json"
        ).read_text(encoding="utf-8")
    ) == {"k": "v2"}


def test_unicode_key_file_rejects_oversized_utf8_bytes(tmp_path):
    # 3,000 4-byte emoji characters = 12,000 UTF-8 bytes > 8,192 MAX_KEY_FILE_BYTES
    huge_unicode = "\U0001f680" * 3000
    with pytest.raises(UserInputError, match="maximum allowed size"):
        write_plugin_content(
            str(tmp_path),
            "unicode_demo",
            "api.key",
            huge_unicode,
            scope="credentials",
            format="key",
        )


# ---------------------------------------------------------------------------
# Host Credentials: JWT & MFA Rotation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jwt_rotation_revokes_sessions_and_invalidates_old_tokens(
    app_context, admin_auth_client
):
    assert (await admin_auth_client.get("/api/credentials/host")).status_code == 200

    before = await app_context.credentials.jwt.metadata()
    assert before["configured"] is True
    assert before["fingerprint"] is not None
    assert before["active_sessions_count"] >= 1

    rotated = await app_context.credentials.rotate_host("jwt")
    assert rotated["kind"] == "jwt"
    assert rotated["fingerprint"] != before["fingerprint"]
    assert rotated["sessions_revoked"] >= 1

    # Old JWT is now rejected with 401
    assert (await admin_auth_client.get("/api/credentials/host")).status_code == 401

    # All LoginSessions marked revoked in DB
    async with app_context.storage.transaction() as session:
        active = (
            await session.scalars(
                select(LoginSession).where(LoginSession.revoked_at.is_(None))
            )
        ).all()
        assert active == []


@pytest.mark.asyncio
async def test_mfa_rotation_reencrypts_db_totp_secrets_and_recovers(app_context):
    # Enroll an account so mfa.key is created and totp_secret + pending_secret exist
    cipher_before = app_context.credentials.mfa.cipher(create=True)
    secret_a = pyotp.random_base32()
    secret_b = pyotp.random_base32()
    enc_a = cipher_before.encrypt(secret_a.encode("utf-8")).decode("utf-8")
    enc_b = cipher_before.encrypt(secret_b.encode("utf-8")).decode("utf-8")

    async with app_context.storage.transaction() as session:
        session.add(
            AccountSecurity(
                owner_id="owner-a",
                totp_secret=enc_a,
                pending_secret=None,
                recovery_hashes=[],
                last_counter=-1,
                version=1,
            )
        )
        session.add(
            AccountSecurity(
                owner_id="owner-b",
                totp_secret=None,
                pending_secret=enc_b,
                pending_until=9999999999,
                recovery_hashes=[],
                last_counter=-1,
                version=1,
            )
        )

    before = await app_context.credentials.mfa.metadata()
    assert before["configured"] is True
    assert before["enrolled_accounts_count"] == 1

    rotated = await app_context.credentials.rotate_host("mfa")
    assert rotated["kind"] == "mfa"
    assert rotated["reencrypted_accounts"] == 2
    assert rotated["fingerprint"] != before["fingerprint"]
    assert not app_context.credentials.mfa.next_path.exists()

    # Old cipher can no longer decrypt the re-encrypted DB rows; new cipher can!
    cipher_after = app_context.credentials.mfa.cipher(create=False)
    async with app_context.storage.transaction() as session:
        row_a = await session.get(AccountSecurity, "owner-a")
        row_b = await session.get(AccountSecurity, "owner-b")
        assert row_a is not None and row_a.totp_secret is not None
        assert row_b is not None and row_b.pending_secret is not None

        with pytest.raises(InvalidToken):
            cipher_before.decrypt(row_a.totp_secret.encode("utf-8"))
        assert (
            cipher_after.decrypt(row_a.totp_secret.encode("utf-8")).decode("utf-8")
            == secret_a
        )
        assert (
            cipher_after.decrypt(row_b.pending_secret.encode("utf-8")).decode("utf-8")
            == secret_b
        )


# ---------------------------------------------------------------------------
# Plugin Runtime: auto_init, C11 identity, reserved file, events, C07/C08
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_plugin_auto_init_events_reserved_file_and_context_identity(app_context):
    user_plugins_dir = Path(app_context.data_dir) / "plugins"
    user_plugins_dir.mkdir(parents=True, exist_ok=True)
    plugin_file = user_plugins_dir / "auto_cred_demo.py"
    plugin_file.write_text(
        """
from pydantic import BaseModel, SecretStr, field_validator
from bedrock_server_manager.plugins import PluginBase, generated_secret

class AutoCreds(BaseModel):
    webhook_secret: SecretStr | None = generated_secret(
        kind="urlsafe", nbytes=24, prefix="whsec_", auto_init=True, reveal_once=True
    )
    api_key: SecretStr | None = None

    @field_validator("api_key")
    @classmethod
    def check_ctx(cls, v, info):
        if v is not None:
            assert info.context["plugin_name"] == "auto_cred_demo"
        return v

class AutoCredDemo(PluginBase):
    name = "Custom Display Name"
    version = "1.0.0"
    credentials_model = AutoCreds

    def on_load(self):
        pass
""",
        encoding="utf-8",
    )

    pm = app_context.plugin_manager
    await pm._synchronize_config_with_disk()
    pm.plugin_config["auto_cred_demo"]["enabled"] = True
    await pm._save_config()

    events_seen = []
    app_context.events.subscribe(
        "after_plugin_credentials_update",
        lambda **kw: events_seen.append(kw),
        owner="test",
    )

    loaded = await pm.load_plugin_by_name("auto_cred_demo")
    assert loaded is True
    inst = pm.get_plugin("auto_cred_demo")
    assert inst is not None

    # auto_init generated webhook_secret automatically before on_load
    creds = await inst.get_plugin_credentials()
    assert creds is not None
    assert creds.webhook_secret is not None
    initial_secret = creds.webhook_secret.get_secret_value()
    assert initial_secret.startswith("whsec_")
    assert await inst.has_plugin_credentials() is True

    # Direct write to reserved credentials.json is blocked
    with pytest.raises(UserInputError, match="managed by credentials_model"):
        await inst.api.runtime.write_plugin_file(
            "credentials.json", {"bad": "write"}, scope="credentials"
        )

    # Context-aware validator passes registered plugin_id ("auto_cred_demo"), not display name
    await app_context.credentials.plugins.update(
        "auto_cred_demo", {"api_key": "my-valid-key"}
    )
    creds2 = await inst.get_plugin_credentials()
    assert creds2 is not None
    assert creds2.api_key.get_secret_value() == "my-valid-key"

    # Regenerate from plugin runtime
    rotated = await inst.regenerate_plugin_credential("webhook_secret")
    assert rotated.get_secret_value().startswith("whsec_")
    assert rotated.get_secret_value() != initial_secret

    # Verify events fired with metadata only (no secret values)
    assert len(events_seen) >= 2
    serialized_events = json.dumps(events_seen)
    assert initial_secret not in serialized_events
    assert rotated.get_secret_value() not in serialized_events
    assert "my-valid-key" not in serialized_events


@pytest.mark.asyncio
async def test_delete_plugin_preflights_symlinked_credentials_before_removing_files(
    app_context, tmp_path
):
    if os.name == "nt":
        pytest.skip("Symlink preflight test requires POSIX symlinks")

    user_plugins_dir = Path(app_context.data_dir) / "plugins"
    user_plugins_dir.mkdir(parents=True, exist_ok=True)
    plugin_file = user_plugins_dir / "symlink_cred_plugin.py"
    plugin_file.write_text(
        """
from bedrock_server_manager.plugins import PluginBase

class SymlinkCredPlugin(PluginBase):
    version = "1.0.0"
    def on_load(self):
        pass
""",
        encoding="utf-8",
    )

    pm = app_context.plugin_manager
    await pm._synchronize_config_with_disk()

    # Create a symlink inside the plugin's credentials dir
    creds_dir = (
        Path(app_context.config_dir) / "credentials" / "plugins" / "symlink_cred_plugin"
    )
    creds_dir.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    (creds_dir / "link.key").symlink_to(outside)

    # Preflight must reject purge BEFORE deleting plugin_file
    with pytest.raises(UserInputError, match="symlink"):
        await delete_user_plugin(pm, "symlink_cred_plugin", purge_credentials=True)

    assert plugin_file.exists()
    assert outside.exists()
