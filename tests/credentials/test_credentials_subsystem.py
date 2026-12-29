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
from bedrock_server_manager.plugins.host.files import write_plugin_content
from bedrock_server_manager.plugins.host.installer import delete_user_plugin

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
    assert "mfa.key.next" in rels
    assert "plugins/data/credentials.json" in rels
    assert "plugins/tmp_example/credentials.json" in rels
    assert "plugins/demo/logs/api.key" in rels
    assert "plugins/demo/session.lock" in rels

    assert ".jwt.key.lock" not in rels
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
    assert (await admin_auth_client.get("/api/v1/credentials/host")).status_code == 200

    before = await app_context.credentials.jwt.metadata()
    assert before["configured"] is True
    assert before["fingerprint"] is not None
    assert before["active_sessions_count"] >= 1

    rotated = await app_context.credentials.rotate_host("jwt")
    assert rotated["kind"] == "jwt"
    assert rotated["fingerprint"] != before["fingerprint"]
    assert rotated["sessions_revoked"] >= 1

    # Old JWT is now rejected with 401
    assert (await admin_auth_client.get("/api/v1/credentials/host")).status_code == 401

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


# ---------------------------------------------------------------------------
# Follow-up Audit S01–S09 Regression Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mfa_rotation_interrupted_after_commit_recovers_on_retry(
    app_context, monkeypatch
):
    """S01: Retrying an interrupted MFA rotation promotes mfa.key.next before rotating again."""
    initial_cipher = app_context.credentials.mfa.cipher(create=True)
    secret = pyotp.random_base32()
    encrypted = initial_cipher.encrypt(secret.encode("utf-8")).decode("utf-8")
    async with app_context.storage.transaction() as session:
        session.add(
            AccountSecurity(
                owner_id="crash-owner",
                totp_secret=encrypted,
                recovery_hashes=[],
                last_counter=-1,
                version=1,
            )
        )

    # Simulate crash right after DB commit (before promoting mfa.key.next)
    real_promote = app_context.credentials.mfa._promote_next_key_sync

    def crash_on_promote():
        raise RuntimeError("Simulated crash before promotion")

    monkeypatch.setattr(
        app_context.credentials.mfa, "_promote_next_key_sync", crash_on_promote
    )
    with pytest.raises(RuntimeError, match="Simulated crash"):
        await app_context.credentials.rotate_host("mfa")

    assert app_context.credentials.mfa.next_path.exists()

    # Restore promotion and retry rotation: must recover mfa.key.next first, never lose data
    monkeypatch.setattr(
        app_context.credentials.mfa, "_promote_next_key_sync", real_promote
    )
    rotated = await app_context.credentials.rotate_host("mfa")
    assert rotated["reencrypted_accounts"] == 1
    assert not app_context.credentials.mfa.next_path.exists()

    final_cipher = app_context.credentials.mfa.cipher(create=False)
    async with app_context.storage.transaction() as session:
        row = await session.get(AccountSecurity, "crash-owner")
        assert row is not None and row.totp_secret is not None
        assert (
            final_cipher.decrypt(row.totp_secret.encode("utf-8")).decode("utf-8")
            == secret
        )


@pytest.mark.asyncio
async def test_mfa_rotation_interrupted_before_commit_cleans_stale_next_key(
    app_context,
):
    """S01: A stale mfa.key.next left before DB commit is cleaned up cleanly on recovery."""
    initial_cipher = app_context.credentials.mfa.cipher(create=True)
    secret = pyotp.random_base32()
    encrypted = initial_cipher.encrypt(secret.encode("utf-8")).decode("utf-8")
    async with app_context.storage.transaction() as session:
        session.add(
            AccountSecurity(
                owner_id="pre-crash-owner",
                totp_secret=encrypted,
                recovery_hashes=[],
                last_counter=-1,
                version=1,
            )
        )

    # Plant an unused mfa.key.next (simulating crash before DB commit)
    stale_key = generate_secret("fernet").encode("ascii")
    app_context.credentials.mfa._stage_next_key_sync(stale_key)
    assert app_context.credentials.mfa.next_path.exists()

    rotated = await app_context.credentials.rotate_host("mfa")
    assert rotated["reencrypted_accounts"] == 1
    assert not app_context.credentials.mfa.next_path.exists()

    final_cipher = app_context.credentials.mfa.cipher(create=False)
    async with app_context.storage.transaction() as session:
        row = await session.get(AccountSecurity, "pre-crash-owner")
        assert row is not None and row.totp_secret is not None
        assert (
            final_cipher.decrypt(row.totp_secret.encode("utf-8")).decode("utf-8")
            == secret
        )


@pytest.mark.asyncio
async def test_concurrent_mfa_enrollment_and_rotation_stay_consistent(app_context):
    """S02: Concurrent enrollment and MFA key rotation never leave pending_secret unreadable."""
    import asyncio

    app_context.credentials.mfa.cipher(create=True)
    enrollment_result, _ = await asyncio.gather(
        app_context.session_service.enrollment("enroll-race-owner", "race_user"),
        app_context.credentials.rotate_host("mfa"),
    )
    final_cipher = app_context.credentials.mfa.cipher(create=False)
    async with app_context.storage.transaction() as session:
        row = await session.get(AccountSecurity, "enroll-race-owner")
        assert row is not None and row.pending_secret is not None
        decrypted = final_cipher.decrypt(row.pending_secret.encode("utf-8")).decode(
            "utf-8"
        )
        assert decrypted == enrollment_result["secret"]


@pytest.mark.asyncio
async def test_generated_credentials_fail_validation_before_persisting(app_context):
    """S03: Generated secret violating field constraints must never overwrite a valid credential."""

    class ConstrainedCreds(BaseModel):
        token: SecretStr | None = generated_secret(
            kind="hex", nbytes=16, min_length=100, reveal_once=True
        )

    app_context.plugin_service.credentials_models["constrained_demo"] = ConstrainedCreds
    valid_token = "a" * 120
    await app_context.credentials.plugins.update(
        "constrained_demo", {"token": valid_token}
    )

    with pytest.raises(UserInputError, match="does not satisfy"):
        await app_context.credentials.plugins.generate(
            "constrained_demo", fields=["token"], force=True
        )

    # Original valid credential remains untouched
    loaded = await app_context.credentials.plugins.load_validated("constrained_demo")
    assert loaded is not None
    assert loaded.token.get_secret_value() == valid_token


@pytest.mark.asyncio
async def test_secret_collections_and_nested_and_choice_aliases_roundtrip(app_context):
    """S04 & S05: set[SecretStr], nested aliases, and AliasChoices round-trip losslessly."""
    from pydantic import AliasChoices

    class NestedAuth(BaseModel):
        inner_secret: SecretStr = Field(alias="innerSecret")

    class AdvancedCreds(BaseModel):
        tokens: set[SecretStr]
        nested: NestedAuth
        choice_key: SecretStr = Field(
            validation_alias=AliasChoices("primaryKey", "legacyKey")
        )

    app_context.plugin_service.credentials_models["adv_creds"] = AdvancedCreds
    res = await app_context.credentials.plugins.update(
        "adv_creds",
        {
            "tokens": ["tok-one", "tok-two"],
            "nested": {"innerSecret": "deep-secret"},
            "legacyKey": "chosen-secret",
        },
    )
    assert res["status"] == "configured"

    loaded = await app_context.credentials.plugins.load_validated("adv_creds")
    assert loaded is not None
    assert {s.get_secret_value() for s in loaded.tokens} == {"tok-one", "tok-two"}
    assert loaded.nested.inner_secret.get_secret_value() == "deep-secret"
    assert loaded.choice_key.get_secret_value() == "chosen-secret"

    status = await app_context.credentials.plugins.get_status("adv_creds")
    assert status["status"] == "configured"
    assert "primaryKey" in status["fields"]
    assert "primaryKey" in status["credentials_schema"]["properties"]
    assert status["fields"]["primaryKey"]["configured"] is True


@pytest.mark.asyncio
async def test_jwt_rotation_aligns_in_memory_key_even_if_db_commit_fails(
    app_context, monkeypatch
):
    """S06: If settings DB commit fails after jwt.key write, process uses the new key."""
    await app_context.credentials.jwt.get_signing_key(create=True)
    old_key = app_context.settings._jwt_signing_credential

    async def fail_commit(*args, **kwargs):
        raise RuntimeError("DB temporarily unavailable")

    monkeypatch.setattr(app_context.settings.storage, "commit_settings", fail_commit)
    with pytest.raises(RuntimeError, match="DB temporarily unavailable"):
        await app_context.credentials.rotate_host("jwt")

    on_disk = app_context.credentials.jwt.path.read_text(encoding="utf-8").strip()
    assert on_disk != old_key
    assert app_context.settings._jwt_signing_credential == on_disk


@pytest.mark.asyncio
async def test_credential_event_is_registered_and_overview_is_fault_isolated(
    admin_auth_client, app_context
):
    """S07 & S08: Event is registered as built-in, and corrupt stores isolate cleanly."""
    from bedrock_server_manager.events.registry import builtin_events

    assert builtin_events.declared("after_plugin_credentials_update")
    defn = builtin_events.definition("after_plugin_credentials_update")
    assert defn.phase == "after"

    # External custom-event endpoint cannot spoof built-in event name
    spoof = await admin_auth_client.post(
        "/api/v1/plugins/trigger_event",
        json={"event_name": "after_plugin_credentials_update", "payload": {}},
    )
    assert spoof.status_code in (400, 403)

    # S08: Corrupt one plugin's credentials.json; overview still lists healthy plugins
    class GoodCreds(BaseModel):
        key: SecretStr

    app_context.plugin_service.credentials_models["healthy_p"] = GoodCreds
    app_context.plugin_service.credentials_models["corrupt_p"] = GoodCreds
    corrupt_dir = Path(app_context.config_dir) / "credentials" / "plugins" / "corrupt_p"
    corrupt_dir.mkdir(parents=True, exist_ok=True)
    (corrupt_dir / "credentials.json").write_text("{not-valid-json", encoding="utf-8")

    plugins_resp = await admin_auth_client.get("/api/v1/credentials/plugins")
    assert plugins_resp.status_code == 200
    by_id = {p["plugin_id"]: p for p in plugins_resp.json()["plugins"]}
    assert by_id["healthy_p"]["readiness"] == "unconfigured"
    assert by_id["corrupt_p"]["readiness"] == "corrupt"
    assert by_id["corrupt_p"]["error"] is not None

    # Corrupt backup.key; host overview still returns jwt and mfa cleanly
    backup_key_path = Path(app_context.config_dir) / "credentials" / "backup.key"
    backup_key_path.parent.mkdir(parents=True, exist_ok=True)
    backup_key_path.write_text("CORRUPT-HEADER\n", encoding="utf-8")
    host_resp = await admin_auth_client.get("/api/v1/credentials/host")
    assert host_resp.status_code == 200
    host_data = host_resp.json()
    assert host_data["jwt"]["configured"] is True
    assert host_data["backup"]["configured"] is False
    assert host_data["backup"]["error"] is not None


@pytest.mark.asyncio
async def test_installer_rejects_secret_bytes_credentials_model_at_upload(
    admin_auth_client,
):
    """S09: Staged plugin upload validation rejects unsupported SecretBytes fields."""
    bad_plugin = b"""
from pydantic import BaseModel, SecretBytes
from bedrock_server_manager.plugins import PluginBase

class BadCreds(BaseModel):
    raw: SecretBytes

class BadUploadPlugin(PluginBase):
    version = "1.0.0"
    credentials_model = BadCreds
"""
    resp = await admin_auth_client.post(
        "/api/v1/plugins/upload",
        files={"file": ("bad_secret_bytes.py", bad_plugin, "text/x-python")},
    )
    assert resp.status_code == 400
    assert "SecretBytes" in resp.text


@pytest.mark.asyncio
async def test_mfa_mixed_key_recovery_preserves_keys_on_db_commit_failure(
    app_context, monkeypatch
):
    """Mixed-key recovery must not promote mfa.key.next if the DB commit fails and rolls back."""
    from contextlib import asynccontextmanager

    old_cipher = app_context.credentials.mfa.cipher(create=True)
    next_key = generate_secret("fernet").encode("ascii")
    next_cipher = Fernet(next_key)
    app_context.credentials.mfa._stage_next_key_sync(next_key)

    secret_old = pyotp.random_base32()
    secret_next = pyotp.random_base32()
    async with app_context.storage.transaction() as session:
        session.add(
            AccountSecurity(
                owner_id="mixed-old",
                totp_secret=old_cipher.encrypt(secret_old.encode("utf-8")).decode(
                    "utf-8"
                ),
                recovery_hashes=[],
                last_counter=-1,
                version=1,
            )
        )
        session.add(
            AccountSecurity(
                owner_id="mixed-next",
                totp_secret=next_cipher.encrypt(secret_next.encode("utf-8")).decode(
                    "utf-8"
                ),
                recovery_hashes=[],
                last_counter=-1,
                version=1,
            )
        )

    real_tx = app_context.storage.transaction

    @asynccontextmanager
    async def failing_commit_tx(*, durable: bool = False):
        async with real_tx(durable=durable) as session:
            yield session
            raise RuntimeError("Simulated DB commit failure")

    from bedrock_server_manager.error import StorageError

    monkeypatch.setattr(app_context.storage, "transaction", failing_commit_tx)
    with pytest.raises(StorageError):
        async with app_context.credentials.mfa.async_lock():
            await app_context.credentials.mfa.recover_pending_rotation()

    # Both keys must still exist on disk and both DB rows remain decryptable via MultiFernet
    assert app_context.credentials.mfa.path.exists()
    assert app_context.credentials.mfa.next_path.exists()

    monkeypatch.setattr(app_context.storage, "transaction", real_tx)
    recovery_cipher = app_context.credentials.mfa.cipher(create=False)
    async with app_context.storage.transaction() as session:
        row_old = await session.get(AccountSecurity, "mixed-old")
        row_next = await session.get(AccountSecurity, "mixed-next")
        assert row_old is not None and row_old.totp_secret is not None
        assert row_next is not None and row_next.totp_secret is not None
        assert (
            recovery_cipher.decrypt(row_old.totp_secret.encode("utf-8")).decode("utf-8")
            == secret_old
        )
        assert (
            recovery_cipher.decrypt(row_next.totp_secret.encode("utf-8")).decode(
                "utf-8"
            )
            == secret_next
        )

    # Retrying recovery now succeeds and promotes mfa.key.next cleanly
    async with app_context.credentials.mfa.async_lock():
        recovered = await app_context.credentials.mfa.recover_pending_rotation()
    assert recovered is True
    assert not app_context.credentials.mfa.next_path.exists()


@pytest.mark.asyncio
async def test_jwt_rotation_still_disconnects_websockets_on_db_failure(
    app_context, monkeypatch
):
    """WebSocket session invalidation runs even if DB settings commit fails after jwt.key write."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    await app_context.credentials.jwt.get_signing_key(create=True)
    disconnected = []

    class FakeCM:
        active_connections = {
            "c1": SimpleNamespace(
                id="c1", authorization=SimpleNamespace(token_id=None)
            ),
            "c2": SimpleNamespace(
                id="c2", authorization=SimpleNamespace(token_id="tok-123")
            ),
        }

        async def _authorization_changed(self, client):
            disconnected.append(client.id)

    app_context._connection_manager = FakeCM()
    monkeypatch.setattr(
        app_context.settings.storage,
        "commit_settings",
        AsyncMock(side_effect=RuntimeError("DB commit failed")),
    )

    with pytest.raises(RuntimeError, match="DB commit failed"):
        await app_context.credentials.rotate_host("jwt")

    # Session-backed socket c1 was disconnected; integration-token socket c2 was untouched
    assert disconnected == ["c1"]
    app_context._connection_manager = None
