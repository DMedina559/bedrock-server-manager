"""Unit tests for scoped plugin file storage in bedrock_server_manager.plugins.host.files."""

import os
import stat
from datetime import timezone

import pytest

from bedrock_server_manager.error import BackupRestoreError, UserInputError
from bedrock_server_manager.plugins.host.files import (
    RESERVED_PLUGIN_NAMES,
    PluginFileStat,
    delete_plugin_file,
    list_plugin_files,
    plugin_file_exists,
    plugin_path,
    purge_plugin_credentials,
    read_plugin_content,
    stat_plugin_file,
    write_plugin_content,
)


def test_plugin_content_json_text_and_bytes_round_trip(tmp_path):
    cfg = str(tmp_path)

    write_plugin_content(cfg, "demo_plugin", "data.json", {"ok": True}, format="json")
    assert read_plugin_content(cfg, "demo_plugin", "data.json", format="json") == {
        "ok": True
    }

    write_plugin_content(cfg, "demo_plugin", "notes.txt", "hello world", format="text")
    assert (
        read_plugin_content(cfg, "demo_plugin", "notes.txt", format="text")
        == "hello world"
    )

    write_plugin_content(
        cfg, "demo_plugin", "blob.bin", bytearray(b"\x00\x01\xff"), format="bytes"
    )
    assert (
        read_plugin_content(cfg, "demo_plugin", "blob.bin", format="bytes")
        == b"\x00\x01\xff"
    )

    # Public scope writes into shared public directory
    write_plugin_content(
        cfg, "demo_plugin", "shared.txt", "public-data", scope="public", format="text"
    )
    assert (
        read_plugin_content(cfg, "", "shared.txt", scope="public", format="text")
        == "public-data"
    )


def test_plugin_content_validation_errors(tmp_path):
    cfg = str(tmp_path)

    # Type mismatches for text / bytes formats
    with pytest.raises(UserInputError, match="string"):
        write_plugin_content(cfg, "demo_plugin", "a.txt", 123, format="text")
    with pytest.raises(UserInputError, match="bytes"):
        write_plugin_content(cfg, "demo_plugin", "a.bin", "not-bytes", format="bytes")

    # Invalid format and scope
    with pytest.raises(UserInputError, match="format"):
        write_plugin_content(cfg, "demo_plugin", "a.raw", "x", format="yaml")  # type: ignore[arg-type]
    with pytest.raises(UserInputError, match="format"):
        write_plugin_content(cfg, "demo_plugin", "a.txt", "ok", format="text")
        read_plugin_content(cfg, "demo_plugin", "a.txt", format="yaml")  # type: ignore[arg-type]
    with pytest.raises(UserInputError, match="scope"):
        plugin_path(cfg, "demo_plugin", "a.txt", scope="invalid")  # type: ignore[arg-type]

    # Reserved plugin names rejected in both private and public scopes
    for reserved in RESERVED_PLUGIN_NAMES:
        with pytest.raises(UserInputError, match="Invalid plugin identifier"):
            plugin_path(cfg, reserved, "a.txt", scope="private")
        with pytest.raises(UserInputError, match="Invalid plugin identifier"):
            plugin_path(cfg, reserved.upper(), "a.txt", scope="public")


def test_plugin_path_rejects_symlinks(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")

    # Symlinked config_dir
    linked_cfg = tmp_path / "linked_cfg"
    try:
        linked_cfg.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Creating symlinks requires platform support/privileges")
    with pytest.raises(UserInputError, match="symbolic links"):
        plugin_path(str(linked_cfg), "demo_plugin", "a.txt")

    # Symlinked plugins root
    cfg1 = tmp_path / "cfg1"
    cfg1.mkdir()
    (cfg1 / "plugins").symlink_to(outside, target_is_directory=True)
    with pytest.raises(UserInputError, match="symbolic links"):
        plugin_path(str(cfg1), "demo_plugin", "a.txt")

    # Symlinked file inside plugin dir
    cfg2 = tmp_path / "cfg2"
    plugin_dir = cfg2 / "plugins" / "demo_plugin"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "leak.txt").symlink_to(outside / "secret.txt")
    with pytest.raises(UserInputError, match="symbolic links"):
        read_plugin_content(str(cfg2), "demo_plugin", "leak.txt", format="text")
    with pytest.raises(UserInputError, match="symbolic links"):
        write_plugin_content(
            str(cfg2), "demo_plugin", "leak.txt", "overwrite", format="text"
        )


def test_credentials_scope_formats_crud_stat_and_permissions(tmp_path):
    cfg = str(tmp_path)

    # Non-existent scope queries must not create directories
    assert list_plugin_files(cfg, "alpha", scope="credentials") == []
    assert plugin_file_exists(cfg, "alpha", "api.key", scope="credentials") is False
    assert not (tmp_path / "credentials").exists()

    # Round-trip key, json, text, bytes (including nested paths and .key files)
    write_plugin_content(
        cfg, "alpha", "api.key", "tok-secret-123", scope="credentials", format="key"
    )
    write_plugin_content(
        cfg,
        "alpha",
        "oauth/token.json",
        {"access": "abc", "refresh": "def"},
        scope="credentials",
        format="json",
    )
    write_plugin_content(
        cfg,
        "alpha",
        "tls/client.key",
        "-----BEGIN PRIVATE KEY-----\nLINE1\n-----END PRIVATE KEY-----\n",
        scope="credentials",
        format="text",
    )
    write_plugin_content(
        cfg,
        "alpha",
        "raw.bin",
        b"\x00\x01\xfe\xff",
        scope="credentials",
        format="bytes",
    )

    assert (
        read_plugin_content(cfg, "alpha", "api.key", scope="credentials", format="key")
        == "tok-secret-123"
    )
    assert read_plugin_content(
        cfg, "alpha", "oauth/token.json", scope="credentials", format="json"
    ) == {"access": "abc", "refresh": "def"}
    assert "BEGIN PRIVATE KEY" in read_plugin_content(
        cfg, "alpha", "tls/client.key", scope="credentials", format="text"
    )
    assert (
        read_plugin_content(
            cfg, "alpha", "raw.bin", scope="credentials", format="bytes"
        )
        == b"\x00\x01\xfe\xff"
    )

    # Verify directory layout & POSIX permissions
    creds_root = tmp_path / "credentials"
    plugin_root = creds_root / "plugins" / "alpha"
    key_file = plugin_root / "api.key"
    nested_dir = plugin_root / "oauth"
    assert key_file.is_file()
    assert key_file.read_bytes() == b"tok-secret-123\n"
    if os.name != "nt":
        for directory in (creds_root, creds_root / "plugins", plugin_root, nested_dir):
            assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE(key_file.stat().st_mode) == 0o600

    # List (recursive & non-recursive, with prefix, skipping .bsm-* staging files)
    (plugin_root / ".bsm-temp-staging").write_bytes(b"tmp")
    assert list_plugin_files(cfg, "alpha", scope="credentials") == [
        "api.key",
        "oauth/token.json",
        "raw.bin",
        "tls/client.key",
    ]
    assert list_plugin_files(cfg, "alpha", scope="credentials", recursive=False) == [
        "api.key",
        "raw.bin",
    ]
    assert list_plugin_files(cfg, "alpha", "oauth", scope="credentials") == [
        "oauth/token.json"
    ]
    assert list_plugin_files(cfg, "alpha", "missing_dir", scope="credentials") == []
    with pytest.raises(NotADirectoryError):
        list_plugin_files(cfg, "alpha", "api.key", scope="credentials")

    # Exists & Stat
    assert plugin_file_exists(cfg, "alpha", "api.key", scope="credentials") is True
    assert plugin_file_exists(cfg, "alpha", "oauth", scope="credentials") is False
    info = stat_plugin_file(cfg, "alpha", "oauth/token.json", scope="credentials")
    assert isinstance(info, PluginFileStat)
    assert info.path == "oauth/token.json"
    assert info.scope == "credentials"
    assert info.size > 0
    assert info.modified_at.tzinfo == timezone.utc
    with pytest.raises(FileNotFoundError):
        stat_plugin_file(cfg, "alpha", "nope.key", scope="credentials")
    with pytest.raises(IsADirectoryError):
        stat_plugin_file(cfg, "alpha", "oauth", scope="credentials")

    # Delete
    assert delete_plugin_file(cfg, "alpha", "raw.bin", scope="credentials") is True
    assert plugin_file_exists(cfg, "alpha", "raw.bin", scope="credentials") is False
    assert (
        delete_plugin_file(
            cfg, "alpha", "raw.bin", scope="credentials", missing_ok=True
        )
        is False
    )
    with pytest.raises(FileNotFoundError):
        delete_plugin_file(cfg, "alpha", "raw.bin", scope="credentials")
    with pytest.raises(IsADirectoryError):
        delete_plugin_file(cfg, "alpha", "oauth", scope="credentials")


def test_credentials_isolation_key_validation_symlinks_and_purge(tmp_path):
    cfg = str(tmp_path)

    # Seed core host credential & sibling plugin credential
    creds_root = tmp_path / "credentials"
    creds_root.mkdir()
    core_jwt = creds_root / "jwt.key"
    core_jwt.write_text("core-jwt-secret\n", encoding="utf-8")

    write_plugin_content(
        cfg, "alpha", "secret.key", "alpha-secret", scope="credentials", format="key"
    )
    write_plugin_content(
        cfg, "beta", "secret.key", "beta-secret", scope="credentials", format="key"
    )

    # Core credentials and traversal are unreachable
    assert plugin_file_exists(cfg, "alpha", "jwt.key", scope="credentials") is False
    for bad in ("../jwt.key", "../../jwt.key", "/etc/passwd", "../beta/secret.key"):
        with pytest.raises(BackupRestoreError):
            read_plugin_content(cfg, "alpha", bad, scope="credentials", format="text")
        with pytest.raises(BackupRestoreError):
            delete_plugin_file(cfg, "alpha", bad, scope="credentials")

    # Reserved/empty plugin identifiers rejected
    assert "credentials" in RESERVED_PLUGIN_NAMES
    with pytest.raises(UserInputError, match="Invalid plugin identifier"):
        plugin_path(cfg, "", "a.key", scope="credentials")
    with pytest.raises(UserInputError, match="Invalid plugin identifier"):
        plugin_path(cfg, "credentials", "a.key", scope="credentials")

    # Key format validation
    for bad_key in ("", "line1\nline2", "bad\x00byte", "x" * 5000, 123):
        with pytest.raises(UserInputError, match="Key plugin"):
            write_plugin_content(
                cfg, "alpha", "bad.key", bad_key, scope="credentials", format="key"
            )

    # Purge removes only alpha's credentials, preserving core & beta
    assert purge_plugin_credentials(cfg, "alpha") is True
    assert purge_plugin_credentials(cfg, "alpha") is False
    assert core_jwt.read_text(encoding="utf-8") == "core-jwt-secret\n"
    assert (
        read_plugin_content(
            cfg, "beta", "secret.key", scope="credentials", format="key"
        )
        == "beta-secret"
    )

    # Symlink rejection inside credentials tree (including dangling links)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "leak.key").write_text("leaked\n", encoding="utf-8")
    beta_dir = creds_root / "plugins" / "beta"
    try:
        (beta_dir / "linked.key").symlink_to(outside / "leak.key")
        (beta_dir / "dangling.key").symlink_to(outside / "nonexistent.key")
    except (OSError, NotImplementedError):
        pytest.skip("Creating symlinks requires platform support/privileges")

    assert list_plugin_files(cfg, "beta", scope="credentials") == ["secret.key"]
    with pytest.raises(UserInputError, match="symbolic links"):
        read_plugin_content(
            cfg, "beta", "linked.key", scope="credentials", format="key"
        )
    with pytest.raises(UserInputError, match="symbolic links"):
        write_plugin_content(
            cfg, "beta", "dangling.key", "nope", scope="credentials", format="key"
        )
    with pytest.raises(UserInputError, match="symbolic links"):
        stat_plugin_file(cfg, "beta", "linked.key", scope="credentials")
    with pytest.raises(UserInputError, match="symbolic links"):
        delete_plugin_file(cfg, "beta", "linked.key", scope="credentials")
    with pytest.raises(UserInputError, match="symbolic links"):
        purge_plugin_credentials(cfg, "beta")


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
