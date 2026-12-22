"""Unit tests for scoped plugin file storage in bedrock_server_manager.plugins.files."""

import pytest

from bedrock_server_manager.error import UserInputError
from bedrock_server_manager.plugins.files import (
    RESERVED_PLUGIN_NAMES,
    plugin_path,
    read_plugin_content,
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
