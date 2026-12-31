"""Standalone BSM-agnostic tests for the credentials subsystem."""

from __future__ import annotations

from typing import Annotated

import pytest
from cryptography.fernet import Fernet
from pydantic import BaseModel, Field, SecretBytes, SecretStr

from bedrock_server_manager.credentials import (
    GeneratedSecret,
    copy_credentials_tree,
    evaluate_credentials_status,
    generate_secret,
    generated_secret,
    sanitize_credentials_schema,
    validate_credentials_model,
)
from bedrock_server_manager.error import ConfigurationError
from bedrock_server_manager.marketplace.credentials import (
    has_source_token,
    load_source_token,
)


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


def test_credentials_rotate_incompatible_keyring_and_stat_cache(tmp_path, monkeypatch):
    from pydantic import SecretStr

    from bedrock_server_manager.credentials import backup as creds_module
    from bedrock_server_manager.credentials.backup import (
        BackupCredentials,
        KeyRecord,
        KeyStore,
        _serialize_keyring,
    )
    from bedrock_server_manager.credentials.storage import atomic_bytes

    creds = BackupCredentials(tmp_path)
    creds.directory.mkdir(parents=True, exist_ok=True)
    # Write a structurally valid keyring with a mismatched (incompatible) key_id
    legacy_store = KeyStore(
        version=1,
        active="legacy-mismatched-id",
        keys=[
            KeyRecord(
                key_id="legacy-mismatched-id",
                secret=SecretStr("legacy-secret-value-1234567890"),
                created_at="2026-01-01T00:00:00+00:00",
            )
        ],
    )
    atomic_bytes(creds.path, _serialize_keyring(legacy_store))

    # Rotating must not self-deadlock on the keyring file lock when rotating incompatible store
    rotated = creds.rotate()
    assert rotated.key_id
    assert rotated.key_id != "legacy-mismatched-id"
    assert creds.get().key_id == rotated.key_id

    # Repeated reads with unchanged file mtime/size should hit the stat cache
    parse_calls = 0
    original_parse = creds_module._parse_keyring_bytes

    def counting_parse(raw):
        nonlocal parse_calls
        parse_calls += 1
        return original_parse(raw)

    monkeypatch.setattr(creds_module, "_parse_keyring_bytes", counting_parse)
    assert creds.get().key_id == rotated.key_id
    assert creds.metadata()
    assert parse_calls == 0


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


def test_credential_storage_lazy_dir_and_internal_symlink_rejection(tmp_path):
    from bedrock_server_manager.error import ConfigurationError
    from bedrock_server_manager.marketplace.credentials import (
        delete_source_token,
        save_source_token,
    )

    creds_dir = tmp_path / "credentials" / "marketplace_sources"
    assert load_source_token(tmp_path, "missing_src") is None
    assert has_source_token(tmp_path, "missing_src") is False
    assert delete_source_token(tmp_path, "missing_src") is False
    # Read/delete on absent credentials must not create the directory.
    assert not creds_dir.exists()

    # Create a real credential and a symlink pointing to it inside the same directory.
    save_source_token(tmp_path, "real_src", "secret-token")
    symlink_path = creds_dir / "alias_src.json"
    try:
        symlink_path.symlink_to(creds_dir / "real_src.json")
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this host.")

    with pytest.raises(ConfigurationError):
        load_source_token(tmp_path, "alias_src")
    with pytest.raises(ConfigurationError):
        delete_source_token(tmp_path, "alias_src")
