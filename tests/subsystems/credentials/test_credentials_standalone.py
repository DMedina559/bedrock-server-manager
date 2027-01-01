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
    (src / ".mfa.key.lock").write_text("", encoding="utf-8")
    (src / ".backup.key.lock").write_text("", encoding="utf-8")
    (src / "mfa.key.next").write_text("staged\n", encoding="utf-8")
    (src / "backup.key.legacy.20260101T000000000000Z.bak").write_text(
        "legacy\n", encoding="utf-8"
    )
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
    assert "backup.key.legacy.20260101T000000000000Z.bak" in rels
    assert "plugins/data/credentials.json" in rels
    assert "plugins/tmp_example/credentials.json" in rels
    assert "plugins/demo/logs/api.key" in rels
    assert "plugins/demo/session.lock" in rels

    assert ".jwt.key.lock" not in rels
    assert ".mfa.key.lock" not in rels
    assert ".backup.key.lock" not in rels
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


def test_locked_credential_file_windows_post_lock_io_error_unlocks_immediately(
    tmp_path, monkeypatch
):
    import os as real_os
    from types import SimpleNamespace

    from bedrock_server_manager.credentials import storage as storage_mod

    real_lock_path = tmp_path / ".test.key.lock"

    class FakeLockPath:
        def __fspath__(self) -> str:
            return str(real_lock_path)

        def is_symlink(self) -> bool:
            return False

        def stat(self):
            raise OSError("simulated post-lock stat failure")

    lock_ops: list[int] = []
    fake_msvcrt = SimpleNamespace(
        LK_NBLCK=1,
        LK_UNLCK=2,
        locking=lambda fd, mode, nbytes: lock_ops.append(mode),
    )
    fake_os = SimpleNamespace(
        name="nt",
        open=real_os.open,
        fdopen=real_os.fdopen,
        O_RDWR=real_os.O_RDWR,
        O_CREAT=real_os.O_CREAT,
        O_NOFOLLOW=getattr(real_os, "O_NOFOLLOW", 0),
    )

    monkeypatch.setattr(storage_mod, "os", fake_os)
    monkeypatch.setattr(storage_mod, "protect", lambda path, *, directory=False: None)
    monkeypatch.setattr(storage_mod, "import_module", lambda name: fake_msvcrt)

    with pytest.raises(OSError, match="simulated post-lock stat failure"):
        with storage_mod.locked_credential_file(FakeLockPath()):  # type: ignore[arg-type]
            pytest.fail("body should not execute when post-lock I/O fails")

    # Must acquire once and unlock immediately without retrying LK_NBLCK.
    assert lock_ops == [fake_msvcrt.LK_NBLCK, fake_msvcrt.LK_UNLCK]


def test_backup_credentials_readonly_rejects_incompatible_and_skips_protect_on_cache_hit(
    tmp_path, monkeypatch
):
    from bedrock_server_manager.credentials import backup as backup_mod
    from bedrock_server_manager.credentials.backup import (
        BackupCredentials,
        KeyRecord,
        KeyStore,
        _serialize_keyring,
    )
    from bedrock_server_manager.credentials.storage import atomic_bytes

    creds = BackupCredentials(str(tmp_path))
    creds.directory.mkdir(parents=True, exist_ok=True)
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
    legacy_bytes = _serialize_keyring(legacy_store)
    atomic_bytes(creds.path, legacy_bytes)

    # Read-only calls must NOT overwrite backup.key or create legacy backups
    with pytest.raises(ConfigurationError, match="incompatible key identifiers"):
        creds.get()
    with pytest.raises(ConfigurationError, match="incompatible key identifiers"):
        creds.metadata()
    assert creds.path.read_bytes() == legacy_bytes
    assert list(creds.directory.glob("backup.key.legacy*.bak")) == []

    # Explicit rotate preserves timestamped legacy backup
    rotated_1 = creds.rotate()
    baks_1 = sorted(creds.directory.glob("backup.key.legacy.*.bak"))
    assert len(baks_1) == 1
    assert baks_1[0].read_bytes() == legacy_bytes

    # A second incompatible incident creates a distinct second timestamped backup
    atomic_bytes(creds.path, legacy_bytes)
    rotated_2 = creds.rotate()
    assert rotated_2.key_id != rotated_1.key_id
    baks_2 = sorted(creds.directory.glob("backup.key.legacy.*.bak"))
    assert len(baks_2) == 2

    # Repeated reads on an unchanged file must skip protect() (no Windows ACL churn)
    protect_calls = 0
    orig_protect = backup_mod.protect

    def counting_protect(path, *, directory=False):
        nonlocal protect_calls
        protect_calls += 1
        return orig_protect(path, directory=directory)

    monkeypatch.setattr(backup_mod, "protect", counting_protect)
    assert creds.get().key_id == rotated_2.key_id
    assert creds.metadata()["active"] == rotated_2.key_id
    assert protect_calls == 0


def test_extract_generated_secret_spec_rejects_bool_and_invalid_types():
    from bedrock_server_manager.credentials import extract_generated_secret_spec

    bad_specs = [
        "not-a-dict",
        {"nbytes": True},
        {"nbytes": False},
        {"nbytes": "32"},
        {"kind": 123},
        {"kind": "unknown_kind"},
        {"prefix": 42},
        {"auto_init": "yes"},
        {"reveal_once": 1},
    ]
    for bad in bad_specs:

        class BadModel(BaseModel):
            secret: SecretStr | None = Field(
                default=None, json_schema_extra={"x-bsm-generate": bad}
            )

        with pytest.raises(ValueError):
            extract_generated_secret_spec(BadModel.model_fields["secret"])
        with pytest.raises(ConfigurationError):
            validate_credentials_model(BadModel)


async def test_jwt_async_locks_are_scoped_per_config_dir(tmp_path):
    from bedrock_server_manager.credentials.jwt import _get_async_lock

    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    lock_a1 = _get_async_lock(dir_a)
    lock_a2 = _get_async_lock(str(dir_a))
    lock_b = _get_async_lock(dir_b)

    assert lock_a1 is lock_a2
    assert lock_a1 is not lock_b
