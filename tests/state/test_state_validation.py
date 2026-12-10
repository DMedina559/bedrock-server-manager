"""Regression coverage for strict state boundaries and persistence behavior."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from bedrock_server_manager.api.contract import APIResponseValidationError
from bedrock_server_manager.api.settings import get_all_global_settings
from bedrock_server_manager.config import bcm_config
from bedrock_server_manager.core.data import ALLOWLIST, PERMISSIONS, ManifestRecord
from bedrock_server_manager.models import GetAllGlobalSettingsRequest
from bedrock_server_manager.services.plugin_service import PluginService
from bedrock_server_manager.services.settings_service import SettingsService
from bedrock_server_manager.services.task_service import TaskManager
from bedrock_server_manager.services.user_service import UserService
from bedrock_server_manager.state import AppState, ServerConfigState
from bedrock_server_manager.state.models import RuntimeState, ServerRuntimeInfo
from bedrock_server_manager.state.settings import SettingsState


def test_invalid_settings_never_change_live_state():
    state = SettingsState()
    before = state.to_dict()
    for key, value in (
        ("web.port", 0),
        ("web.port", 65536),
        ("web.port", "8080"),
        ("web.port", True),
        ("web.token_expires_weeks", 0),
        ("retention.backups", -1),
        ("retention.downloads", -1),
        ("monitoring.max_retries", -1),
        ("monitoring.process_interval_sec", 0),
        ("monitoring.player_interval_sec", 10),
        ("custom.value", float("nan")),
    ):
        with pytest.raises(ValidationError):
            state.set(key, value)
        assert state.to_dict() == before
        assert not state.is_dirty


def test_legacy_settings_migrate_without_weakening_new_writes():
    state = SettingsState.from_dict(
        {
            "web.port": "8080",
            "monitoring.max_retiries": "0",
            "retention.backups": "0",
            "extension.value": 42,
        }
    )
    assert state.web.port == 8080
    assert state.monitoring.max_retries == 0
    assert state.retention.backups == 0
    assert state.get("extension.value") == 42
    assert not state.is_dirty
    with pytest.raises(ValidationError):
        state.set("web.port", "8081")


def test_plugin_shorthand_reads_and_writes_use_same_namespace():
    state = SettingsState(plugin_settings={"example": {"enabled": False}})
    state.set("example.enabled", True)
    assert state.get("example.enabled") is True
    assert state.get("plugin_settings.example.enabled") is True
    assert "example" not in state.custom
    assert state.dirty_keys == {"plugin_settings"}


def test_settings_containers_are_snapshots_and_sections_are_frozen():
    state = SettingsState()
    with pytest.raises(ValidationError):
        state.web.port = 9000
    state.custom["bad"] = object()
    assert state.custom == {}
    assert not state.is_dirty
    state.custom = {"good": 42}
    assert state.is_dirty
    with pytest.raises(ValidationError):
        state.custom = {"bad": object()}
    assert state.custom == {"good": 42}


def test_noop_detection_preserves_json_types_and_still_validates():
    state = SettingsState()
    state.set("retention.backups", 1)
    with pytest.raises(ValidationError):
        state.set("retention.backups", True)
    state.set("custom.value", 1)
    assert state.set("custom.value", True)
    assert type(state.get("custom.value")) is bool
    assert not state.set("custom.value", True)


def test_persistent_flags_are_strict():
    for value in ("true", 1):
        with pytest.raises(ValidationError):
            ServerConfigState.model_validate(
                {"server_name": "example", "autostart": value}
            )


def test_entity_maps_do_not_expose_live_records():
    state = AppState()
    state.servers.set(ServerConfigState(server_name="example", custom={"a": 1}))
    state.servers.clear_dirty()
    state.servers.servers["example"].custom["a"] = object()
    state.servers.servers.clear()
    assert state.servers.get("example").custom == {"a": 1}
    assert not state.servers.is_dirty


def test_runtime_snapshot_is_revalidated_before_storage():
    state = RuntimeState()
    with pytest.raises(ValidationError):
        state.set_server_runtime(
            "example", ServerRuntimeInfo.model_construct(players_online=-1)
        )
    assert "example" not in state.servers


async def test_missing_null_setting_is_persisted(storage):
    state = await storage.load_state()
    await SettingsService(state, storage).update_setting("missing", None)
    loaded = await storage.load_state()
    assert "missing" in loaded.settings.custom
    assert loaded.settings.custom["missing"] is None


async def test_plugin_updates_appear_in_bulk_settings(app_context):
    await app_context.plugin_service.set_setting("example", "value", 42)
    result = await get_all_global_settings(
        GetAllGlobalSettingsRequest(), app_context=app_context
    )
    assert result.settings["plugin_settings"]["example"]["value"] == 42


async def test_nullable_entity_fields_can_be_cleared(storage):
    from bedrock_server_manager.state.updates import AccountPatch

    state = await storage.load_state()
    user_service = UserService(state, storage)
    await user_service.create_account("example", "hashed-pw", first_admin=True)
    await user_service.update_account(
        action="profile",
        username="example",
        values=AccountPatch(email="example@example.com"),
    )
    await user_service.update_account(
        action="theme", username="example", values=AccountPatch(theme="dark")
    )
    assert state.users.get("example").email == "example@example.com"
    await user_service.update_account(
        action="profile", username="example", values=AccountPatch(email=None)
    )

    plugin_service = PluginService(state, storage)
    await plugin_service.register_or_update_plugin("example", author="Author")
    await plugin_service.register_or_update_plugin("example", enabled=False)
    assert state.plugins.get("example").author == "Author"
    await plugin_service.register_or_update_plugin("example", author=None)

    reloaded = await storage.load_state()
    assert reloaded.users.get("example").email is None
    assert reloaded.plugins.get("example").author is None


async def test_deleting_dirty_server_cleans_up_after_commit(storage):
    state = await storage.load_state()
    state.servers.set(ServerConfigState(server_name="example"))
    await storage.flush(state)
    state.servers.set(ServerConfigState(server_name="example", status="PENDING"))
    await storage.delete_server(state, "example")
    await storage.flush(state)
    assert not state.servers.is_dirty
    assert (await storage.load_state()).servers.get("example") is None


async def test_failed_delete_preserves_live_state_and_dirtiness(storage, monkeypatch):
    state = await storage.load_state()
    state.servers.set(ServerConfigState(server_name="example"))
    monkeypatch.setattr(
        storage.server_repo,
        "delete_server",
        AsyncMock(side_effect=RuntimeError("failure")),
    )
    from bedrock_server_manager.error import StorageError

    with pytest.raises(StorageError):
        await storage.delete_server(state, "example")
    assert state.servers.get("example") is not None
    assert "example" in state.servers.dirty_servers


async def test_delete_waits_for_in_flight_flush(storage, monkeypatch):
    state = await storage.load_state()
    state.servers.set(ServerConfigState(server_name="example"))
    entered, release = asyncio.Event(), asyncio.Event()
    save = storage.server_repo.save_server

    async def delayed_save(session, record):
        entered.set()
        await release.wait()
        await save(session, record)

    monkeypatch.setattr(storage.server_repo, "save_server", delayed_save)
    flush = asyncio.create_task(storage.flush(state))
    await entered.wait()
    delete = asyncio.create_task(storage.delete_server(state, "example"))
    await asyncio.sleep(0)
    assert not delete.done()
    release.set()
    await asyncio.wait_for(asyncio.gather(flush, delete), 2)
    assert (await storage.load_state()).servers.get("example") is None
    assert not state.servers.is_dirty


async def test_type_change_during_commit_is_not_acknowledged(storage, monkeypatch):
    state = await storage.load_state()
    state.settings.set("custom.value", 1)
    save = storage.settings_repo.save_settings
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed_save(session, data):
        entered.set()
        await release.wait()
        await save(session, data)

    monkeypatch.setattr(storage.settings_repo, "save_settings", delayed_save)
    flush = asyncio.create_task(storage.flush(state))
    await entered.wait()
    state.settings.set("custom.value", True)
    release.set()
    await asyncio.wait_for(flush, 2)
    assert state.settings.is_dirty
    await storage.flush(state)
    loaded = await storage.load_state()
    assert type(loaded.settings.get("custom.value")) is bool


async def test_task_validation_is_atomic():
    manager = TaskManager(None)

    async def task():
        await asyncio.Event().wait()

    task_id = await manager.run_task(task)
    before = manager.tasks[task_id]
    for value in (float("nan"), float("inf"), {"bad": object()}, {1: "bad"}):
        with pytest.raises(APIResponseValidationError):
            await manager._update_task(task_id, "completed", "Done", value)
        assert manager.tasks[task_id] == before
    await manager.cancel_task(task_id)
    await manager.shutdown()


def test_bootstrap_config_rejects_bad_resolved_values(isolated_bcm_config, monkeypatch):
    import json
    from pathlib import Path

    from bedrock_server_manager.error import ConfigurationError

    for name in ("BSM_DATA_DIR", "BSM_DB_URL", "BSM_LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)
    bcm_config.set_custom_data_dir(None)
    bcm_config.set_custom_db_url(None)
    bcm_config.set_custom_log_level(None)
    Path(bcm_config.get_config_path()).parent.mkdir(parents=True, exist_ok=True)
    for field, value in (
        ("data_dir", 42),
        ("db_url", "invalid"),
        ("logging_level", "NOPE"),
    ):
        Path(bcm_config.get_config_path()).write_text(json.dumps({field: value}))
        with pytest.raises(ConfigurationError):
            bcm_config.load_config()


def test_minecraft_extensions_are_preserved_and_known_fields_are_strict():
    entry = ALLOWLIST.validate_python([{"name": "Player", "extension": {"a": 1}}])[0]
    assert entry.model_dump()["extension"] == {"a": 1}
    with pytest.raises(ValidationError):
        ALLOWLIST.validate_python([{"name": "Player", "ignoresPlayerLimit": "true"}])
    assert (
        PERMISSIONS.validate_python([{"xuid": "1", "permission": "OPERATOR"}])[
            0
        ].permission
        == "operator"
    )
    manifest = {
        "header": {"uuid": "example", "name": "Example", "version": [1, 0, 0]},
        "modules": [{"type": "data", "extension": True}],
        "extension": {"a": 1},
    }
    assert ManifestRecord.model_validate(manifest).model_dump()["extension"] == {"a": 1}
    manifest["header"]["version"] = [True, 0, 0]
    with pytest.raises(ValidationError):
        ManifestRecord.model_validate(manifest)


@pytest.mark.parametrize("layout", ["sections", "dotted", "mixed"])
def test_removed_legacy_settings_are_ignored_on_load(layout, caplog):
    import copy

    data = {
        "paths": {"servers": "/srv/bedrock", "backups": "/srv/backups"},
        "retention": {"backups": 5, "downloads": 2},
        "web": {"port": 12345, "jwt_secret_key": "keep-secret"},
        "custom": {"example": {"logs": "keep", "threads": 8}},
        "plugin_settings": {"example": {"logs": True, "threads": 2}},
    }
    for section, name, value in (
        ("paths", "logs", "/private/old-logs"),
        ("retention", "logs", 3),
        ("web", "threads", 4),
    ):
        if layout in ("sections", "mixed"):
            data[section][name] = value
        if layout in ("dotted", "mixed"):
            data[f"{section}.{name}"] = value
    original = copy.deepcopy(data)

    settings = SettingsState.from_dict(data)

    assert settings.paths.servers == "/srv/bedrock"
    assert settings.paths.backups == "/srv/backups"
    assert settings.retention.backups == 5
    assert settings.retention.downloads == 2
    assert settings.web.port == 12345
    assert settings.web.jwt_secret_key == "keep-secret"
    assert settings.custom == original["custom"]
    assert settings.plugin_settings == original["plugin_settings"]
    for section, name in (("paths", "logs"), ("retention", "logs"), ("web", "threads")):
        assert name not in settings.to_dict()[section]
        assert f"Ignoring removed legacy setting {section}.{name}" in caplog.text
    assert "/private/old-logs" not in caplog.text
    assert "keep-secret" not in caplog.text
    assert data == original
    assert not settings.is_dirty
    assert SettingsState.from_dict(settings.to_dict()).to_dict() == settings.to_dict()


def test_removed_and_unknown_settings_are_rejected():
    settings = SettingsState()
    original = settings.to_dict()
    for key in ("paths.logs", "retention.logs", "web.threads"):
        with pytest.raises(ValidationError):
            settings.set(key, 4)
        assert settings.to_dict() == original
        assert not settings.is_dirty
    for section in ("paths", "retention", "web"):
        with pytest.raises(ValidationError):
            SettingsState.from_dict({section: {"unknown_field": 4}})


def test_application_timezone_is_validated_and_defaults_for_old_settings():
    state = SettingsState.from_dict({"monitoring": {"max_retries": 4}})
    assert state.get("general.timezone") == "UTC"
    state.set("general.timezone", "America/Los_Angeles")
    assert state.get("general.timezone") == "America/Los_Angeles"
    assert (
        SettingsState.from_dict(state.to_dict()).get("general.timezone")
        == "America/Los_Angeles"
    )
    with pytest.raises(ValidationError):
        state.set("general.timezone", "PDT")
    assert state.get("general.timezone") == "America/Los_Angeles"


@pytest.mark.parametrize(
    "legacy",
    [
        {"monitoring": {"player_interval_sec": "obsolete", "process_interval_sec": 19}},
        {"monitoring.player_interval_sec": 10, "monitoring.process_interval_sec": 19},
    ],
)
def test_retired_player_interval_is_ignored_only_at_load_boundary(legacy):
    state = SettingsState.from_dict(legacy)
    assert state.monitoring.process_interval_sec == 19
    assert "player_interval_sec" not in state.to_dict()["monitoring"]
    assert (
        "player_interval_sec" not in state.monitoring.model_json_schema()["properties"]
    )
    with pytest.raises(ValidationError):
        state.set("monitoring.player_interval_sec", 10)
