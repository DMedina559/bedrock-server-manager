from pathlib import Path
from types import SimpleNamespace

import pytest

from bedrock_server_manager.cli.backup import backup
from bedrock_server_manager.foundation.concurrency import run_in_thread


@pytest.fixture
def invoke_backup(app_context, runner):
    async def invoke(*arguments):
        if arguments and arguments[0] == "restore" and app_context._db is not None:
            await app_context._db.shutdown()
        return await run_in_thread(
            runner.invoke,
            backup,
            list(arguments),
            obj={
                "config_dir": app_context.config_dir,
                "data_dir": app_context.data_dir,
                "db_url": app_context.db_url,
            },
        )

    return invoke


async def test_backup_offline_guard_blocks_when_running(
    invoke_backup, tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "bedrock_server_manager.backups.app.check_bsm_offline",
        lambda *args, **kwargs: (False, 9999),
    )
    result = await invoke_backup("create")
    assert result.exit_code != 0
    assert "Bedrock Server Manager is currently running" in result.output

    fake_file = tmp_path / "fake.bsmappbackup"
    fake_file.write_text("dummy")
    restore_res = await invoke_backup("restore", str(fake_file), "--yes")
    assert restore_res.exit_code != 0
    assert "Bedrock Server Manager is currently running" in restore_res.output


@pytest.mark.filterwarnings("error::ResourceWarning")
async def test_backup_create_inspect_list_restore_round_trip(
    invoke_backup, app_context, tmp_path
):
    # Setup test file in config
    cfg_file = Path(app_context.config_dir) / "test_config.json"
    cfg_file.write_text('{"app_test": 123}', encoding="utf-8")

    archive_path = tmp_path / "test_app_backup.bsmappbackup"

    # 1. Create unencrypted backup
    create_result = await invoke_backup(
        "create", "--output", str(archive_path), "--no-encrypt"
    )
    assert create_result.exit_code == 0, create_result.output
    assert archive_path.is_file()
    assert "Application backup successful!" in create_result.output

    # 2. Inspect backup
    inspect_result = await invoke_backup("inspect", str(archive_path))
    assert inspect_result.exit_code == 0, inspect_result.output
    assert "bsmappbackup" in inspect_result.output
    assert "Components Included:" in inspect_result.output

    # 3. List backups
    list_result = await invoke_backup("list", "--dir", str(tmp_path))
    assert list_result.exit_code == 0, list_result.output
    assert archive_path.name in list_result.output

    # 4. Modify config file, then restore
    cfg_file.write_text('{"app_test": 999}', encoding="utf-8")
    assert cfg_file.read_text(encoding="utf-8") == '{"app_test": 999}'

    restore_result = await invoke_backup("restore", str(archive_path), "--yes")
    assert restore_result.exit_code == 0, restore_result.output
    assert "Application restore completed successfully!" in restore_result.output

    # Verify restored content
    assert cfg_file.read_text(encoding="utf-8") == '{"app_test": 123}'


async def test_backup_encryption_and_drill(invoke_backup, app_context, tmp_path):
    archive_path = tmp_path / "encrypted_backup.bsmappbackup"
    key = "TestRecoveryKey123!Safe"

    # 1. Create with encryption
    create_result = await invoke_backup(
        "create",
        "--output",
        str(archive_path),
        "--recovery-key",
        key,
    )
    assert create_result.exit_code == 0, create_result.output
    assert archive_path.is_file()

    # 2. Inspect with wrong/missing key should fail
    fail_inspect = await invoke_backup("inspect", str(archive_path))
    assert fail_inspect.exit_code != 0
    assert "requires a recovery key" in fail_inspect.output

    # 3. Inspect with recovery key succeeds
    ok_inspect = await invoke_backup(
        "inspect", str(archive_path), "--recovery-key", key
    )
    assert ok_inspect.exit_code == 0, ok_inspect.output
    assert "Encrypted" in ok_inspect.output

    # 4. Run recovery drill
    drill_result = await invoke_backup(
        "drill", str(archive_path), "--recovery-key", key
    )
    assert drill_result.exit_code == 0, drill_result.output
    assert "PASSED" in drill_result.output
    assert "Checked Files:" in drill_result.output

    # 5. List shows encrypted and passed drill
    list_result = await invoke_backup("list", "--dir", str(tmp_path))
    assert list_result.exit_code == 0, list_result.output
    assert "Passed" in list_result.output
    assert "Encrypted" in list_result.output


async def test_backup_selective_component_restore(invoke_backup, app_context, tmp_path):
    cfg_file = Path(app_context.config_dir) / "selective_config.json"
    cfg_file.write_text('{"selected": "initial"}', encoding="utf-8")

    archive_path = tmp_path / "selective_backup.bsmappbackup"
    res = await invoke_backup("create", "-o", str(archive_path), "--no-encrypt")
    assert res.exit_code == 0, res.output

    # Modify config
    cfg_file.write_text('{"selected": "modified"}', encoding="utf-8")

    # Restore only config component
    restore_res = await invoke_backup(
        "restore", str(archive_path), "--components", "config", "--yes"
    )
    assert restore_res.exit_code == 0, restore_res.output
    assert cfg_file.read_text(encoding="utf-8") == '{"selected": "initial"}'


async def test_backup_interactive_menu_exit(invoke_backup, monkeypatch):
    monkeypatch.setattr(
        "questionary.select",
        lambda *args, **kwargs: SimpleNamespace(ask=lambda: "exit"),
    )
    result = await invoke_backup()
    assert result.exit_code == 0
    assert "Bedrock Server Manager - Offline Application Backup" in result.output


async def test_backup_interactive_create_flow(
    invoke_backup, app_context, tmp_path, monkeypatch
):
    archive_path = tmp_path / "interactive_backup.bsmappbackup"
    actions = ["create"]

    monkeypatch.setattr(
        "questionary.select",
        lambda *args, **kwargs: SimpleNamespace(ask=lambda: actions.pop(0)),
    )
    monkeypatch.setattr(
        "questionary.text",
        lambda *args, **kwargs: SimpleNamespace(ask=lambda: str(archive_path)),
    )
    monkeypatch.setattr(
        "questionary.checkbox",
        lambda *args, **kwargs: SimpleNamespace(ask=lambda: ["config", "database"]),
    )
    monkeypatch.setattr(
        "questionary.confirm",
        lambda *args, **kwargs: SimpleNamespace(ask=lambda: False),
    )

    result = await invoke_backup()
    assert result.exit_code == 0, result.output
    assert archive_path.is_file()
    assert "Application backup created successfully!" in result.output


async def test_backup_always_excludes_servers_and_backups(
    invoke_backup, app_context, tmp_path
):
    # Setup dummy server directories in both config_dir and data_dir
    config_servers = Path(app_context.config_dir) / "servers" / "survival"
    config_servers.mkdir(parents=True, exist_ok=True)
    (config_servers / "bedrock_server.exe").write_text("binary", encoding="utf-8")

    config_backups = Path(app_context.config_dir) / "backups"
    config_backups.mkdir(parents=True, exist_ok=True)
    (config_backups / "world_snapshot.tar.gz").write_text("archive", encoding="utf-8")

    data_servers = Path(app_context.data_dir) / "servers" / "creative"
    data_servers.mkdir(parents=True, exist_ok=True)
    (data_servers / "server.properties").write_text("motd=test", encoding="utf-8")

    data_backups = Path(app_context.data_dir) / "backups"
    data_backups.mkdir(parents=True, exist_ok=True)
    (data_backups / "snapshot.tar.gz").write_text("archive", encoding="utf-8")

    archive_path = tmp_path / "app_backup_no_servers.bsmappbackup"
    res = await invoke_backup("create", "-o", str(archive_path), "--no-encrypt")
    assert res.exit_code == 0, res.output

    from bedrock_server_manager.backups.app import inspect_app_backup

    _, manifest = inspect_app_backup(archive_path)
    file_paths = [f.path for f in manifest.files]

    # Verify no server or world backup files are included anywhere in the archive
    assert not any("servers/" in p for p in file_paths)
    assert not any("backups/" in p for p in file_paths)
    assert not any(
        p.endswith("bedrock_server.exe") or p.endswith("/bedrock_server")
        for p in file_paths
    )
    assert not any("server.properties" in p for p in file_paths)


async def test_backup_does_not_duplicate_plugins_or_plugin_data(
    invoke_backup, app_context, tmp_path
):
    # Installed plugin module in data_dir/plugins
    installed_plugins_dir = Path(app_context.data_dir) / "plugins"
    installed_plugins_dir.mkdir(parents=True, exist_ok=True)
    plugin_module = installed_plugins_dir / "custom_plugin.py"
    plugin_module.write_text("# custom plugin code", encoding="utf-8")

    # Plugin runtime data in config_dir/plugins/<plugin_name>/
    plugin_data_dir = Path(app_context.config_dir) / "plugins" / "custom_plugin"
    plugin_data_dir.mkdir(parents=True, exist_ok=True)
    plugin_data_file = plugin_data_dir / "state.json"
    plugin_data_file.write_text('{"counter": 42}', encoding="utf-8")

    archive_path = tmp_path / "dedup_backup.bsmappbackup"
    res = await invoke_backup("create", "-o", str(archive_path), "--no-encrypt")
    assert res.exit_code == 0, res.output

    from bedrock_server_manager.backups.app import inspect_app_backup

    _, manifest = inspect_app_backup(archive_path)
    file_paths = [f.path for f in manifest.files]

    # Installed plugin appears only once under data/plugins/
    assert file_paths.count("data/plugins/custom_plugin.py") == 1
    assert not any(p.startswith("data/plugins/plugins/") for p in file_paths)

    # Plugin runtime data appears only once under plugins/, never under config/plugins/ or data/plugins/
    assert file_paths.count("plugins/custom_plugin/state.json") == 1
    assert not any(p.startswith("config/plugins/") for p in file_paths)
    assert not any(p.startswith("data/plugins/custom_plugin/") for p in file_paths)
    assert not any(p.startswith("config/db/") for p in file_paths)

    # Verify component mapping
    file_map = {f.path: f.component for f in manifest.files}
    assert file_map["data/plugins/custom_plugin.py"] == "plugins"
    assert file_map["plugins/custom_plugin/state.json"] == "data"

    # Verify round-trip restore puts both back in their respective locations
    plugin_module.unlink()
    plugin_data_file.unlink()

    restore_res = await invoke_backup("restore", str(archive_path), "--yes")
    assert restore_res.exit_code == 0, restore_res.output
    assert plugin_module.read_text(encoding="utf-8") == "# custom plugin code"
    assert plugin_data_file.read_text(encoding="utf-8") == '{"counter": 42}'


async def test_backup_selective_plugin_component_restore(
    invoke_backup, app_context, tmp_path
):
    installed_plugins_dir = Path(app_context.data_dir) / "plugins"
    installed_plugins_dir.mkdir(parents=True, exist_ok=True)
    plugin_module = installed_plugins_dir / "selective_plugin.py"
    plugin_module.write_text("# initial plugin code", encoding="utf-8")

    plugin_data_dir = Path(app_context.config_dir) / "plugins" / "selective_plugin"
    plugin_data_dir.mkdir(parents=True, exist_ok=True)
    plugin_data_file = plugin_data_dir / "state.json"
    plugin_data_file.write_text('{"v": 1}', encoding="utf-8")

    archive_path = tmp_path / "selective_plugin_backup.bsmappbackup"
    res = await invoke_backup("create", "-o", str(archive_path), "--no-encrypt")
    assert res.exit_code == 0, res.output

    # Mutate both
    plugin_module.write_text("# modified plugin code", encoding="utf-8")
    plugin_data_file.write_text('{"v": 2}', encoding="utf-8")

    # Restore only plugins component
    restore_res = await invoke_backup(
        "restore", str(archive_path), "--components", "plugins", "--yes"
    )
    assert restore_res.exit_code == 0, restore_res.output
    # Only installed plugin is reverted
    assert plugin_module.read_text(encoding="utf-8") == "# initial plugin code"
    assert plugin_data_file.read_text(encoding="utf-8") == '{"v": 2}'

    # Restore only data component
    restore_res_data = await invoke_backup(
        "restore", str(archive_path), "--components", "data", "--yes"
    )
    assert restore_res_data.exit_code == 0, restore_res_data.output
    # Now plugin data is reverted
    assert plugin_data_file.read_text(encoding="utf-8") == '{"v": 1}'


async def test_backup_recovery_key_file_and_invalid_components(invoke_backup, tmp_path):
    key_file = tmp_path / "recovery.key"
    key_file.write_text("FileBackedSecretKey!99\n", encoding="utf-8")
    archive_path = tmp_path / "keyfile_backup.bsmappbackup"

    create_res = await invoke_backup(
        "create",
        "--output",
        str(archive_path),
        "--recovery-key-file",
        str(key_file),
    )
    assert create_res.exit_code == 0, create_res.output
    assert "Warning: passing --recovery-key" not in create_res.output

    inspect_res = await invoke_backup(
        "inspect",
        str(archive_path),
        "--recovery-key-file",
        str(key_file),
    )
    assert inspect_res.exit_code == 0, inspect_res.output

    bad_comp_res = await invoke_backup(
        "create",
        "--output",
        str(tmp_path / "bad.bsmappbackup"),
        "--components",
        "config,bogus_component",
        "--no-encrypt",
    )
    assert bad_comp_res.exit_code != 0
    assert "Unknown component(s): bogus_component" in bad_comp_res.output

    # H11: empty / comma-only --components must be rejected
    for empty_val in ("", " , "):
        empty_comp_res = await invoke_backup(
            "restore",
            str(archive_path),
            "--components",
            empty_val,
            "--recovery-key-file",
            str(key_file),
            "--yes",
        )
        assert empty_comp_res.exit_code != 0
        assert "At least one component must be selected" in empty_comp_res.output

    # H12: conflicting explicit recovery-key options must be rejected
    conflict_res = await invoke_backup(
        "inspect",
        str(archive_path),
        "--recovery-key",
        "inline-key",
        "--recovery-key-file",
        str(key_file),
    )
    assert conflict_res.exit_code != 0
    assert "Specify at most one of" in conflict_res.output

    # H12: empty key file must fail cleanly
    empty_key_file = tmp_path / "empty.key"
    empty_key_file.write_text("   \n", encoding="utf-8")
    empty_file_res = await invoke_backup(
        "inspect",
        str(archive_path),
        "--recovery-key-file",
        str(empty_key_file),
    )
    assert empty_file_res.exit_code != 0
    assert "is empty" in empty_file_res.output


async def test_backup_recursive_plugin_credentials_encrypted_and_unencrypted(
    invoke_backup, app_context, tmp_path
):
    import os
    import stat

    from bedrock_server_manager.backups.app import inspect_app_backup
    from bedrock_server_manager.plugins.host.files import (
        read_plugin_content,
        write_plugin_content,
    )

    cfg = app_context.config_dir
    core_jwt = Path(cfg) / "credentials" / "jwt.key"
    core_jwt.parent.mkdir(parents=True, exist_ok=True)
    core_jwt.write_text("host-signing-key\n", encoding="utf-8")

    write_plugin_content(
        cfg,
        "demo_plugin",
        "api.key",
        "plugin-secret-1",
        scope="credentials",
        format="key",
    )
    write_plugin_content(
        cfg,
        "demo_plugin",
        "oauth/token.json",
        {"access_token": "tok-123"},
        scope="credentials",
        format="json",
    )

    # 1. Encrypted backup includes core and nested plugin credentials, passes drill, and restores recursively
    enc_archive = tmp_path / "creds_encrypted.bsmappbackup"
    key = "CredsBackupKey!42"
    create_enc = await invoke_backup(
        "create", "--output", str(enc_archive), "--recovery-key", key
    )
    assert create_enc.exit_code == 0, create_enc.output

    _, enc_manifest = inspect_app_backup(enc_archive, recovery_key=key)
    assert not enc_manifest.warnings
    enc_map = {f.path: f.component for f in enc_manifest.files}
    assert enc_map["credentials/jwt.key"] == "credentials"
    assert enc_map["credentials/plugins/demo_plugin/api.key"] == "credentials"
    assert enc_map["credentials/plugins/demo_plugin/oauth/token.json"] == "credentials"

    drill_res = await invoke_backup("drill", str(enc_archive), "--recovery-key", key)
    assert drill_res.exit_code == 0, drill_res.output
    assert "PASSED" in drill_res.output

    # Wipe credentials directory and restore only credentials component
    import shutil

    shutil.rmtree(Path(cfg) / "credentials")
    restore_enc = await invoke_backup(
        "restore",
        str(enc_archive),
        "--components",
        "credentials",
        "--recovery-key",
        key,
        "--yes",
    )
    assert restore_enc.exit_code == 0, restore_enc.output
    assert core_jwt.read_text(encoding="utf-8") == "host-signing-key\n"
    assert (
        read_plugin_content(
            cfg, "demo_plugin", "api.key", scope="credentials", format="key"
        )
        == "plugin-secret-1"
    )
    assert read_plugin_content(
        cfg, "demo_plugin", "oauth/token.json", scope="credentials", format="json"
    ) == {"access_token": "tok-123"}
    if os.name != "nt":
        creds_dir = Path(cfg) / "credentials"
        assert stat.S_IMODE(creds_dir.stat().st_mode) == 0o700
        assert (
            stat.S_IMODE((creds_dir / "plugins" / "demo_plugin").stat().st_mode)
            == 0o700
        )
        assert (
            stat.S_IMODE(
                (creds_dir / "plugins" / "demo_plugin" / "oauth").stat().st_mode
            )
            == 0o700
        )
        assert (
            stat.S_IMODE(
                (creds_dir / "plugins" / "demo_plugin" / "api.key").stat().st_mode
            )
            == 0o600
        )

    # 2. Unencrypted backup remains optional, surfaces a clear warning, and still restores recursively
    plain_archive = tmp_path / "creds_plain.bsmappbackup"
    create_plain = await invoke_backup(
        "create", "--output", str(plain_archive), "--no-encrypt"
    )
    assert create_plain.exit_code == 0, create_plain.output
    assert "Warnings:" in create_plain.output
    assert "unencrypted and contains host or plugin credentials" in create_plain.output

    _, plain_manifest = inspect_app_backup(plain_archive)
    assert any("unencrypted" in w for w in plain_manifest.warnings)
    assert any(
        f.path == "credentials/plugins/demo_plugin/oauth/token.json"
        for f in plain_manifest.files
    )

    # 3. Restore refuses symlinks inside credentials/plugins/ before writing any files
    outside = tmp_path / "outside.json"
    outside.write_text("untouched", encoding="utf-8")
    target_nested = (
        Path(cfg) / "credentials" / "plugins" / "demo_plugin" / "oauth" / "token.json"
    )
    target_nested.unlink()
    try:
        target_nested.symlink_to(outside)
    except (OSError, NotImplementedError):
        return
    symlink_restore = await invoke_backup(
        "restore",
        str(enc_archive),
        "--components",
        "credentials",
        "--recovery-key",
        key,
        "--yes",
    )
    assert symlink_restore.exit_code != 0
    assert "symbolic link" in symlink_restore.output
    assert outside.read_text(encoding="utf-8") == "untouched"
