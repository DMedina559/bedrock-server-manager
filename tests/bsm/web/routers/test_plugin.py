import pytest
from fastapi import APIRouter, Security

from bedrock_server_manager.web.deps.auth import require_permissions


async def test_http_plugin_lifecycle_persists_configuration(
    admin_auth_client, app_context, plugin_factory
):
    plugin = await plugin_factory(
        "integration",
        "from bedrock_server_manager import PluginBase\nclass Integration(PluginBase):\n    version = '1.0'\n",
    )
    response = await admin_auth_client.get("/api/v1/plugins")
    assert response.status_code == 200
    assert response.json()["plugins"]["integration"]["enabled"] is True
    response = await admin_auth_client.post(
        "/api/v1/plugins/integration", json={"enabled": False}
    )
    assert response.status_code == 200
    assert not any(
        item.api._plugin_name == "integration"
        for item in app_context.plugin_manager.plugins
    )
    await app_context.plugin_manager._synchronize_config_with_disk()
    assert app_context.plugin_manager.plugin_config["integration"]["enabled"] is False
    response = await admin_auth_client.post(
        "/api/v1/plugins/integration", json={"enabled": True}
    )
    assert response.status_code == 200
    assert (
        next(
            item
            for item in app_context.plugin_manager.plugins
            if item.api._plugin_name == "integration"
        )
        is not plugin
    )
    previous = next(
        item
        for item in app_context.plugin_manager.plugins
        if item.api._plugin_name == "integration"
    )
    response = await admin_auth_client.post("/api/v1/plugins/integration/reload")
    assert response.status_code == 200
    assert (
        next(
            item
            for item in app_context.plugin_manager.plugins
            if item.api._plugin_name == "integration"
        )
        is not previous
    )
    assert (await admin_auth_client.put("/api/v1/plugins/reload")).status_code == 200
    assert any(
        item.api._plugin_name == "integration"
        for item in app_context.plugin_manager.plugins
    )


async def test_http_external_event_reaches_real_plugin(
    admin_auth_client, plugin_factory
):
    plugin = await plugin_factory(
        "events",
        "from bedrock_server_manager import PluginBase\nclass Events(PluginBase):\n    version = '1.0'\n",
    )
    received = []

    async def listener(*args, **kwargs):
        received.append((args, kwargs))

    plugin.api.events.listen("integration_event", listener)
    response = await admin_auth_client.post(
        "/api/v1/plugins/trigger_event",
        json={"event_name": "integration_event", "payload": {"value": 7}},
    )
    assert response.status_code == 200
    assert len(received) == 1
    assert received[0][1]["value"] == 7


async def test_plugin_management_requires_admin_and_rejects_unknown(
    unauth_client, auth_client, admin_auth_client
):
    assert (await unauth_client.get("/api/v1/plugins")).status_code == 401
    assert (await auth_client.get("/api/v1/plugins")).status_code == 403
    assert (
        await admin_auth_client.post("/api/v1/plugins/missing", json={"enabled": True})
    ).status_code == 400


async def test_typed_plugin_settings_are_validated_and_persisted(
    admin_auth_client, unauth_client, app_context
):
    import pytest
    from sqlalchemy import select

    from bedrock_server_manager.db.models import PluginSetting
    from bedrock_server_manager.error import UserInputError

    (app_context.plugin_manager.plugin_dirs[0] / "typed_settings.py").write_text(
        """from pydantic import BaseModel, ConfigDict, Field, SecretStr
from bedrock_server_manager import PluginBase
class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int = Field(default=3, ge=1, le=10, description="How many attempts")
    enabled: bool = True
    token: SecretStr = SecretStr("initial")
class TypedPlugin(PluginBase):
    version = "1.0"
    settings_model = Settings
"""
    )
    listed = (await admin_auth_client.get("/api/v1/plugins")).json()
    assert listed["plugins"]["typed_settings"]["has_settings"] is True
    path = "/api/v1/plugins/typed_settings/settings"
    assert (await unauth_client.get(path)).status_code == 401
    response = await admin_auth_client.get(path)
    assert response.status_code == 200
    data = response.json()
    assert data["settings"] == {"count": 3, "enabled": True, "token": "initial"}
    assert data["settings_schema"]["properties"]["count"]["maximum"] == 10
    assert (
        await admin_auth_client.put(
            path, json={"settings": {"count": "5", "token": "private-value"}}
        )
    ).status_code == 400
    assert (
        "private-value"
        not in (
            await admin_auth_client.put(
                path, json={"settings": {"count": 0, "token": "private-value"}}
            )
        ).text
    )
    values = {"count": 5, "enabled": False, "token": "saved-secret"}
    assert (
        await admin_auth_client.put(path, json={"settings": values})
    ).status_code == 200
    with pytest.raises(UserInputError):
        await app_context.settings_service.update_setting(
            "plugin_settings.typed_settings.count", "bad"
        )
    await app_context.settings.reload()
    assert (await admin_auth_client.get(path)).json()["settings"] == values
    async with app_context.db.session_manager() as session:
        stored = (
            await session.execute(
                select(PluginSetting).where(
                    PluginSetting.plugin_name == "typed_settings"
                )
            )
        ).scalar_one()
        assert stored.settings == values


async def test_settings_availability_for_untyped_plugins(
    admin_auth_client, plugin_factory, app_context
):
    await plugin_factory(
        "no_settings",
        "from bedrock_server_manager import PluginBase\nclass Empty(PluginBase):\n    version = '1.0'\n",
    )
    response = await admin_auth_client.get("/api/v1/plugins")
    assert response.json()["plugins"]["no_settings"]["has_settings"] is False
    await app_context.plugin_service.set_setting("no_settings", "enabled_feature", True)
    response = await admin_auth_client.get("/api/v1/plugins")
    assert response.json()["plugins"]["no_settings"]["has_settings"] is True


async def test_bundled_notification_settings(admin_auth_client, plugin_factory):
    from pathlib import Path

    import bedrock_server_manager.plugins.default as bundled

    for filename, values in [
        (
            "server_lifecycle_notifications",
            {
                "stop_warning_delay": 0,
                "post_stop_settle_delay": 0,
                "post_start_settle_delay": 0,
            },
        ),
        (
            "world_operation_notifications",
            {"notify_export": False, "notify_import": False, "notify_reset": False},
        ),
    ]:
        plugin = await plugin_factory(
            filename, (Path(bundled.__file__).parent / (filename + ".py")).read_text()
        )
        path = f"/api/v1/plugins/{filename}/settings"
        response = await admin_auth_client.get(path)
        assert response.status_code == 200
        assert response.json()["settings_schema"]["additionalProperties"] is False
        assert (
            await admin_auth_client.put(path, json={"settings": values})
        ).status_code == 200
        for key, value in values.items():
            assert await plugin.get_plugin_setting(key) == value
        if filename == "server_lifecycle_notifications":
            assert (
                await admin_auth_client.put(
                    path, json={"settings": {"stop_warning_delay": -1}}
                )
            ).status_code == 400
            await plugin._send_ingame_message("missing", "test", "test")
        else:
            await plugin.send_export_warning(server_name="missing")
            await plugin.send_import_warning(server_name="missing")
            await plugin.send_reset_warning(server_name="missing")


async def test_backup_settings_use_live_valid_server_choices(
    admin_auth_client, plugin_factory, real_bedrock_server, app_context
):
    from pathlib import Path

    import bedrock_server_manager.plugins.default as bundled

    plugin = await plugin_factory(
        "backup_settings",
        (Path(bundled.__file__).parent / "backup_on_start.py").read_text(),
    )
    name = real_bedrock_server.server_name
    path = "/api/v1/plugins/backup_settings/settings"
    data = (await admin_auth_client.get(path)).json()
    assert data["settings"]["servers"] == []
    assert name in data["settings_schema"]["properties"]["servers"]["items"]["enum"]
    assert (
        await admin_auth_client.put(path, json={"settings": {"servers": [name]}})
    ).status_code == 200
    assert (
        await admin_auth_client.put(path, json={"settings": {"servers": ["missing"]}})
    ).status_code == 400
    result = await plugin.api.server.get_valid_server_names(request={})
    assert name in result.server_names
    Path(real_bedrock_server.paths.server_properties_path).unlink()
    assert (
        name
        not in (await plugin.api.server.get_valid_server_names(request={})).server_names
    )
    assert (
        await admin_auth_client.put(path, json={"settings": {"servers": [name]}})
    ).status_code == 400
    assert (
        name
        not in (await admin_auth_client.get(path)).json()["settings_schema"][
            "properties"
        ]["servers"]["items"]["enum"]
    )
    assert (
        await admin_auth_client.put(path, json={"settings": {"servers": []}})
    ).status_code == 200


async def test_backup_components_share_valid_schema_and_save_from_plugin_form(
    admin_auth_client, plugin_factory
):
    from pathlib import Path

    import bedrock_server_manager.plugins.default as bundled
    from bedrock_server_manager.backups.kernel.contents import (
        COMPONENT_LABELS,
        DEFAULT_COMPONENTS,
    )
    from bedrock_server_manager.state.settings import BackupSettings
    from bedrock_server_manager.web.schemas.backup import SnapshotCreatePayload

    await plugin_factory(
        "backup_on_start",
        (Path(bundled.__file__).parent / "backup_on_start.py").read_text(),
    )
    path = "/api/v1/plugins/backup_on_start/settings"
    response = await admin_auth_client.get(path)
    assert response.status_code == 200, response.text
    data = response.json()
    field = data["settings_schema"]["properties"]["components"]
    assert field["items"]["enum"] == list(COMPONENT_LABELS)
    assert "server_directory" not in field["items"]["enum"]
    assert field["uniqueItems"] is True
    assert field["minItems"] == 1
    assert data["settings"]["components"] == list(DEFAULT_COMPONENTS)
    api_field = next(
        item
        for item in SnapshotCreatePayload.model_json_schema()["properties"][
            "components"
        ]["anyOf"]
        if item.get("type") == "array"
    )
    global_field = BackupSettings.model_json_schema()["properties"]["components"]
    for candidate in (api_field, global_field):
        assert candidate["items"] == field["items"]
        assert candidate["x-bsm-choice-labels"] == field["x-bsm-choice-labels"]
        assert candidate["x-bsm-default-components"] == list(DEFAULT_COMPONENTS)
    values = {
        **data["settings"],
        "backup_mode": "selected",
        "components": list(COMPONENT_LABELS),
    }
    saved = await admin_auth_client.put(path, json={"settings": values})
    assert saved.status_code == 200, saved.text
    assert (await admin_auth_client.get(path)).json()["settings"]["components"] == list(
        COMPONENT_LABELS
    )
    for invalid in ([], ["world", "world"], ["server_directory"], ["not-a-component"]):
        rejected = await admin_auth_client.put(
            path, json={"settings": {**values, "components": invalid}}
        )
        assert rejected.status_code == 400
        assert "components" in rejected.json()["error"]["message"]


async def test_plugin_pages_route_and_auth(admin_auth_client, unauth_client):
    assert (await unauth_client.get("/api/v1/plugins/pages")).status_code == 401
    res = await admin_auth_client.get("/api/v1/plugins/pages")
    assert res.status_code == 200, res.text
    assert isinstance(res.json(), dict)


async def test_plugin_settings_use_their_own_scope(
    auth_client, admin_auth_client, plugin_factory, app_context
):
    from tests.bsm.web.helpers import SCOPED_SETTINGS_PLUGIN_SOURCE as SOURCE

    await plugin_factory("profiles", SOURCE)
    await app_context.server_service.register_or_update_server("one")
    path = "/api/v1/plugins/profiles/settings"
    assert (
        await auth_client.get(path, params={"scope": "server", "server_name": "one"})
    ).status_code == 200
    assert (await auth_client.get(path)).status_code == 403
    assert (await auth_client.get(path, params={"scope": "global"})).status_code == 403
    issued = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={"name": "Global profiles", "permissions": ["settings:read"]},
    )
    headers = {"Authorization": "Bearer " + issued.json()["token"]}
    assert (
        await admin_auth_client.get(path, params={"scope": "global"}, headers=headers)
    ).status_code == 200
    assert (await admin_auth_client.get(path, headers=headers)).status_code == 403


async def test_plugin_routes_reject_collisions_without_mounting(app_context, test_app):
    manager = app_context.plugin_manager
    original = list(test_app.routes)
    router = APIRouter()

    @router.get("/plugin-audit", operation_id="get_account")
    async def collision(user=Security(require_permissions, scopes=["account:read"])):
        return {}

    with pytest.raises(ValueError, match="operationId"):
        await manager._register_routers("collision", [router])
    assert list(test_app.routes) == original
    assert "collision" not in manager._router_owners
    another = APIRouter()

    @another.get("/items/{first}/status", operation_id="first_operation")
    async def first_binding(
        user=Security(require_permissions, scopes=["servers:read"])
    ):
        return {}

    @another.get("/items/{second}/status", operation_id="second_operation")
    async def second_binding(
        user=Security(require_permissions, scopes=["servers:read"])
    ):
        return {}

    with pytest.raises(ValueError, match="Duplicate HTTP route"):
        await manager._register_routers("alias", [another])
    assert list(test_app.routes) == original

    hijack = APIRouter()

    @hijack.get("/api/v1/server/{different}/status", operation_id="hijack_operation")
    async def hijack_binding(
        user=Security(require_permissions, scopes=["servers:read"])
    ):
        return {}

    with pytest.raises(ValueError, match="must be relative"):
        await manager._register_routers("hijack", [hijack])
    assert list(test_app.routes) == original


async def test_server_scoped_plugin_tokens_cannot_cross_servers(
    admin_auth_client, app_context, plugin_factory
):
    from tests.bsm.web.helpers import SCOPED_SETTINGS_PLUGIN_SOURCE as SOURCE

    await plugin_factory("profiles", SOURCE)
    for name in ("one", "two"):
        await app_context.server_service.register_or_update_server(name)
    identity = (await app_context.access_service.server_identities())["one"]
    issued = await admin_auth_client.post(
        "/api/v1/account/tokens",
        json={
            "name": "One profile",
            "permissions": ["servers:read", "servers:configure"],
            "server_ids": [identity],
        },
    )
    assert issued.status_code == 201, issued.text
    headers = {"Authorization": "Bearer " + issued.json()["token"]}
    path = "/api/v1/plugins/profiles/settings"
    for name, code in [("one", 200), ("two", 403)]:
        assert (
            await admin_auth_client.get(
                path, headers=headers, params={"scope": "server", "server_name": name}
            )
        ).status_code == code
        assert (
            await admin_auth_client.put(
                path,
                headers=headers,
                json={
                    "scope": "server",
                    "server_name": name,
                    "settings": {"a": 3, "b": True},
                },
            )
        ).status_code == code
    assert (await admin_auth_client.get(path, headers=headers)).status_code == 403


async def test_unknown_plugin_scope_is_rejected_before_mount(app_context, test_app):
    original = list(test_app.routes)
    router = APIRouter()

    @router.get("/unknown-plugin-scope", operation_id="scope_audit_unknown")
    async def endpoint(user=Security(require_permissions, scopes=["missing:scope"])):
        return {}

    with pytest.raises(ValueError):
        await app_context.plugin_manager._register_routers("unknown-scope", [router])
    assert list(test_app.routes) == original
    assert "unknown-scope" not in app_context.plugin_manager._router_owners
