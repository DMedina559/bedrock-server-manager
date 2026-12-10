from bedrock_server_manager.db.storage import Storage
from bedrock_server_manager.services.plugin_service import PluginService
from bedrock_server_manager.services.server_service import ServerService
from bedrock_server_manager.services.settings_service import SettingsService
from bedrock_server_manager.services.user_service import UserService
from bedrock_server_manager.state.app_state import AppState
from bedrock_server_manager.state.updates import AccountPatch


async def test_settings_service_get_and_update(app_context):
    service = app_context.settings_service
    await service.update_setting("web.port", 9090)
    assert service.get("web.port") == 9090
    all_settings = await service.get_all_settings()
    assert all_settings["web"]["port"] == 9090


async def test_server_service_mutations(app_context):
    service = app_context.server_service
    config = await service.register_or_update_server(
        "srv1", installed_version="1.20", status="STOPPED", autostart=True
    )
    assert config.server_name == "srv1"
    assert config.autostart is True

    snapshot = app_context.state.servers.get("srv1")
    assert snapshot is not None
    assert snapshot.autostart is True

    await service.set_autostart("srv1", False)
    assert app_context.state.servers.get("srv1").autostart is False


async def test_plugin_service_mutations(app_context):
    service = app_context.plugin_service
    plugin = await service.register_or_update_plugin(
        "test_plugin", enabled=True, version="1.0"
    )
    assert plugin.plugin_name == "test_plugin"
    assert plugin.enabled is True

    await service.register_or_update_plugin("test_plugin", enabled=False)
    assert app_context.state.plugins.get("test_plugin").enabled is False


async def test_user_service_mutations(app_context):
    service = app_context.user_service
    user = await service.create_account("john_doe", "hashed-pw", first_admin=True)
    assert user is not None
    assert user.username == "john_doe"
    assert user.role == "admin"
    updated = await service.update_account(
        action="profile",
        username="john_doe",
        values=AccountPatch(full_name="John Doe"),
    )
    assert updated is not None
    assert app_context.state.users.get("john_doe").full_name == "John Doe"


async def test_explicit_di_services(db, tmp_path):
    state = AppState()
    storage = Storage(db, data_dir=str(tmp_path))

    server_svc = ServerService(state=state, storage=storage)
    plugin_svc = PluginService(state=state, storage=storage)
    user_svc = UserService(state=state, storage=storage)
    settings_svc = SettingsService(state=state, storage=storage)

    # Server mutation
    srv = await server_svc.register_or_update_server("di_srv", autostart=True)
    assert srv.server_name == "di_srv"
    assert state.servers.get("di_srv").autostart is True

    # Plugin mutation
    p = await plugin_svc.register_or_update_plugin("di_plugin", enabled=True)
    assert p.plugin_name == "di_plugin"
    assert state.plugins.get("di_plugin").enabled is True

    # User mutation
    u = await user_svc.create_account("di_user", "hashed-pw", first_admin=True)
    assert u is not None
    assert u.username == "di_user"
    assert state.users.get("di_user").role == "admin"

    # Setting mutation
    await settings_svc.update_setting("custom.key", "custom_val")
    assert state.settings.get("custom.key") == "custom_val"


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
