import pytest

from bedrock_server_manager.api.settings import get_all_global_settings
from bedrock_server_manager.db.storage import Storage
from bedrock_server_manager.models import GetAllGlobalSettingsRequest
from bedrock_server_manager.services.auth.user_service import UserService
from bedrock_server_manager.services.plugin_service import PluginService
from bedrock_server_manager.services.server_service import ServerService
from bedrock_server_manager.services.settings_service import SettingsService
from bedrock_server_manager.state.app_state import AppState
from bedrock_server_manager.state.updates import AccountPatch


@pytest.mark.parametrize(
    "explicit_di", [False, True], ids=["app_context", "explicit_di"]
)
async def test_core_service_mutations(app_context, db, tmp_path, explicit_di):
    if explicit_di:
        state = AppState()
        storage = Storage(db, data_dir=str(tmp_path))
        server_svc = ServerService(state=state, storage=storage)
        plugin_svc = PluginService(state=state, storage=storage)
        user_svc = UserService(state=state, storage=storage)
        settings_svc = SettingsService(state=state, storage=storage)
    else:
        state = app_context.state
        server_svc = app_context.server_service
        plugin_svc = app_context.plugin_service
        user_svc = app_context.user_service
        settings_svc = app_context.settings_service

    await settings_svc.update_setting("web.port", 9090)
    assert settings_svc.get("web.port") == 9090
    assert (await settings_svc.get_all_settings())["web"]["port"] == 9090

    config = await server_svc.register_or_update_server(
        "srv1", installed_version="1.20", status="STOPPED", autostart=True
    )
    assert config.server_name == "srv1"
    assert state.servers.get("srv1").autostart is True
    await server_svc.set_autostart("srv1", False)
    assert state.servers.get("srv1").autostart is False

    plugin = await plugin_svc.register_or_update_plugin(
        "test_plugin", enabled=True, version="1.0"
    )
    assert plugin.plugin_name == "test_plugin"
    assert plugin.enabled is True
    await plugin_svc.register_or_update_plugin("test_plugin", enabled=False)
    assert state.plugins.get("test_plugin").enabled is False

    user = await user_svc.create_account("john_doe", "hashed-pw", first_admin=True)
    assert user is not None
    assert user.username == "john_doe"
    assert user.role == "admin"
    updated = await user_svc.update_account(
        action="profile",
        username="john_doe",
        values=AccountPatch(full_name="John Doe"),
    )
    assert updated is not None
    assert state.users.get("john_doe").full_name == "John Doe"


async def test_invalid_plugin_settings_do_not_publish_metadata(app_context):
    import pytest
    from pydantic import ValidationError

    from bedrock_server_manager.state.models import PluginInfoState

    service = app_context.plugin_service
    app_context.state.plugins.publish(
        PluginInfoState(plugin_name="sample", enabled=False)
    )
    with pytest.raises(ValidationError):
        await service.register_or_update_plugin(
            "sample", enabled=True, settings={"invalid": object()}
        )
    assert app_context.state.plugins.get("sample").enabled is False
    assert not app_context.state.plugins.is_dirty
    assert not app_context.state.settings.is_dirty


async def test_plugin_settings_keep_dotted_identity_and_snapshot_isolation(
    state, storage
):
    service = PluginService(state, storage)
    await service.set_setting("a.b", "nested.value", [False, 0])
    assert service.get_setting("a.b", "nested.value") == [False, 0]
    assert service.get_setting("a", "b.nested.value") is None
    value = service.get_setting("a.b", "nested.value")
    value.append(1)
    assert service.get_setting("a.b", "nested.value") == [False, 0]
    await service.register_or_update_plugin("a.b", enabled=False)
    assert service.get_setting("a.b", "nested.value") == [False, 0]


async def test_partial_updates_preserve_existing_fields(state, storage):
    servers = ServerService(state, storage)
    users = UserService(state, storage)
    await servers.register_or_update_server(
        "example", installed_version="1.2", status="RUNNING"
    )
    await servers.register_or_update_server("example")
    assert state.servers.get("example").installed_version == "1.2"
    assert state.servers.get("example").status == "RUNNING"
    await users.create_account("owner", "hashed-pw", first_admin=True)
    await users.update_account(
        action="theme", username="owner", values=AccountPatch(theme="dark")
    )
    await users.update_account(
        action="profile", username="owner", values=AccountPatch(full_name="Owner")
    )
    assert state.users.get("owner").role == "admin"
    assert state.users.get("owner").theme == "dark"
    assert state.users.get("owner").full_name == "Owner"


async def test_plugin_updates_appear_in_bulk_settings(app_context):
    await app_context.plugin_service.set_setting("example", "value", 42)
    result = await get_all_global_settings(
        GetAllGlobalSettingsRequest(), app_context=app_context
    )
    assert result.settings["plugin_settings"]["example"]["value"] == 42
