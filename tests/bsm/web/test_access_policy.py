"""Authorization migration invariants and schema agreement."""

import re
from unittest.mock import AsyncMock

import pytest
from fastapi import APIRouter, FastAPI, Security
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import select

from bedrock_server_manager.web.deps.auth import get_current_user, require_permissions
from bedrock_server_manager.web.deps.server import (
    validate_server_exists,
    validate_server_registered,
)
from bedrock_server_manager.web.schemas import UserResponse
from bedrock_server_manager.web.security.access_metadata import (
    api_routes,
    configure_access_schema,
    dependency_tree,
)
from bedrock_server_manager.web.security.access_policy import AccessPolicy, Permission
from bedrock_server_manager.web.security.auth import create_access_token


def test_core_schema_is_classified_and_scopes_match(core_openapi_schema):
    schema = core_openapi_schema
    policy = AccessPolicy()
    for item in schema["paths"].values():
        for operation in item.values():
            access = operation["x-bsm-access"]
            assert access["classification"] != "unknown"
            policy.validate(access["required_permissions"])
            if access["classification"] == "permission":
                assert access["required_permissions"]
                assert access["allowed_roles"] == [
                    role
                    for role in ("user", "moderator", "admin")
                    if set(access["required_permissions"]) <= policy.resolve(role)
                ]
                assert {
                    "OAuth2PasswordBearer": access["required_permissions"]
                } in operation["security"]
                assert {"APIKeyCookie": []} in operation["security"]
    assert (
        "permissions"
        not in schema["components"]["schemas"]["UserResponse"]["properties"]
    )
    assert (
        "permissions"
        in schema["components"]["schemas"]["CurrentAccountResponse"]["properties"]
    )


async def test_permissions_require_all_and_fail_closed():
    policy = AccessPolicy()
    for role in ("user", "moderator", "admin"):
        for scopes in (
            [Permission.SERVERS_READ],
            [Permission.SERVERS_LIFECYCLE],
            [Permission.SERVERS_READ, Permission.USERS_MANAGE],
            ["unknown:permission"],
        ):
            app = FastAPI()
            app.state.access_policy = policy
            app.dependency_overrides[get_current_user] = lambda r=role: UserResponse(
                id=1, username="operator", role=r, is_active=True
            )

            @app.get("/")
            async def endpoint(user=Security(require_permissions, scopes=scopes)):
                return user.username

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.get("/")
            assert response.status_code == (
                200 if set(scopes) <= policy.resolve(role) else 403
            )


def test_nested_dependencies_and_plugin_invalidation():
    app = FastAPI()
    policy = AccessPolicy(lambda: setattr(app, "openapi_schema", None))
    router = APIRouter(
        dependencies=[Security(require_permissions, scopes=[Permission.SERVERS_READ])]
    )

    @router.get("/nested")
    async def nested(
        user=Security(require_permissions, scopes=[Permission.SERVERS_LIFECYCLE])
    ):
        pass

    @router.get("/unknown")
    async def unknown():
        pass

    app.include_router(router)
    configure_access_schema(app, policy)
    schema = app.openapi()
    assert schema["paths"]["/nested"]["get"]["x-bsm-access"][
        "required_permissions"
    ] == ["servers:lifecycle", "servers:read"]
    policy.register("example", "plugin:example:jobs:run", "Run jobs", ["user"])
    assert app.openapi_schema is None
    assert "plugin:example:jobs:run" in policy.resolve("user")
    assert "plugin:example:jobs:run" not in policy.resolve("admin")
    with pytest.raises(ValueError):
        policy.register("example", "plugin:example:jobs:run", "Collision", ["admin"])
    with pytest.raises(ValueError):
        policy.register("other", "plugin:example:jobs:run", "Wrong owner", ["admin"])
    policy.remove_owner("example")
    assert "plugin:example:jobs:run" not in policy.resolve("user")
    standalone = FastAPI()

    @standalone.get("/unknown")
    async def no_policy():
        pass

    configure_access_schema(standalone, policy)
    assert (
        standalone.openapi()["paths"]["/unknown"]["get"]["x-bsm-access"][
            "classification"
        ]
        == "unknown"
    )


async def test_explicit_invalid_header_never_uses_cookie(auth_client):
    for header in ("Basic abc", "Bearer", "Bearer bad", "Bearer one two", ""):
        response = await auth_client.get(
            "/api/v1/account", headers={"Authorization": header}
        )
        assert response.status_code == 401


async def test_bearer_wins_over_cookie(
    auth_client, app_context, test_admin_user, test_user
):
    token = await create_access_token(app_context, {"sub": test_admin_user.username})
    response = await auth_client.get(
        "/api/v1/account", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    assert response.json()["username"] == test_admin_user.username
    account = await auth_client.get("/api/v1/account")
    assert account.json()["username"] == test_user.username
    assert account.json()["permissions"] == sorted(AccessPolicy().resolve("user"))


async def test_swagger_transport_and_ingress(unauth_client):
    response = await unauth_client.get("/docs")
    assert response.status_code == 200
    assert "credentials: 'omit'" in response.text
    assert 'request.credentials = "omit"' in response.text
    assert '"persistAuthorization": false' in response.text
    assert "plugins: [SwaggerAccessPlugin]" in response.text
    assert "Raw access metadata" in response.text
    assert "bsm-doc-access" in response.text
    assert 'integrity="sha384-' in response.text
    assert 'crossorigin="anonymous"' in response.text


# Expected static role metadata, including the deliberate addon read expansion.
# Contextual plugin settings advertise the union of their scope-specific roles;
# runtime scope/resource restrictions are tested separately.
ROLE_BASELINE = {
    "reauthenticate": ["user", "moderator", "admin"],
    "logout": ["user", "moderator", "admin"],
    "list_application_events": ["admin"],
    "upload_plugin": ["admin"],
    "delete_plugin": ["admin"],
    "upload_theme": ["admin"],
    "delete_theme": ["admin"],
    "get_event_activity": ["admin"],
    "get_account": ["user", "moderator", "admin"],
    "update_account_theme": ["user", "moderator", "admin"],
    "update_account_profile": ["user", "moderator", "admin"],
    "change_password": ["user", "moderator", "admin"],
    "get_web_runtime": ["admin"],
    "get_task_status": ["user", "moderator", "admin"],
    "list_tasks": ["user", "moderator", "admin"],
    "get_application_metrics": ["user", "moderator", "admin"],
    "get_application_storage": ["admin"],
    "maintain_database_storage": ["admin"],
    "prune_storage_logs": ["admin"],
    "purge_plugin_data": ["admin"],
    "get_server_storage": ["user", "moderator", "admin"],
    "generate_registration_token": ["admin"],
    "list_audit_logs": ["admin"],
    "list_schedules": ["admin"],
    "save_schedule": ["admin"],
    "delete_schedule": ["admin"],
    "control_schedule": ["admin"],
    "list_schedule_groups": ["admin"],
    "get_execution_group": ["admin"],
    "retry_execution_group": ["admin"],
    "control_execution_group": ["admin"],
    "list_scheduler_targets": ["admin"],
    "get_settings": ["admin"],
    "set_setting": ["admin"],
    "reload_settings": ["admin"],
    "list_available_worlds": ["moderator", "admin"],
    "install_world": ["admin"],
    "export_world": ["admin"],
    "reset_world": ["admin"],
    "scan_players": ["moderator", "admin"],
    "list_players": ["moderator", "admin"],
    "get_player": ["moderator", "admin"],
    "get_player_history": ["moderator", "admin"],
    "get_my_player_profile": ["user", "moderator", "admin"],
    "prune_player_moderation_events": ["admin"],
    "get_player_leaderboard": ["moderator", "admin"],
    "get_player_activity": ["moderator", "admin"],
    "get_player_access": ["moderator", "admin"],
    "update_player_access": ["moderator", "admin"],
    "list_player_groups": ["moderator", "admin"],
    "create_player_group": ["moderator", "admin"],
    "update_player_group": ["moderator", "admin"],
    "delete_player_group": ["moderator", "admin"],
    "set_player_group_members": ["moderator", "admin"],
    "apply_player_group": ["moderator", "admin"],
    "get_player_moderation": ["admin"],
    "add_player_warning": ["admin"],
    "update_player_moderation_event": ["admin"],
    "add_players": ["moderator", "admin"],
    "update_player": ["moderator", "admin"],
    "merge_players": ["moderator", "admin"],
    "link_player_user": ["admin"],
    "remove_players": ["moderator", "admin"],
    "get_player_custom_value": ["moderator", "admin"],
    "set_player_custom_value": ["moderator", "admin"],
    "delete_player_custom_value": ["moderator", "admin"],
    "add_allowlist_players": ["moderator", "admin"],
    "get_allowlist": ["moderator", "admin"],
    "remove_allowlist_players": ["moderator", "admin"],
    "list_available_addons": ["moderator", "admin"],
    "list_server_addons": ["moderator", "admin"],
    "enable_addon": ["admin"],
    "disable_addon": ["admin"],
    "update_addon_subpack": ["admin"],
    "uninstall_addon": ["admin"],
    "reorder_addons": ["admin"],
    "install_addon": ["admin"],
    "set_permissions": ["moderator", "admin"],
    "remove_permissions": ["moderator", "admin"],
    "get_permissions": ["moderator", "admin"],
    "get_log_history": ["moderator", "admin"],
    "list_log_files": ["moderator", "admin"],
    "get_log_file_entries": ["moderator", "admin"],
    "get_log_file_content": ["moderator", "admin"],
    "search_log_file": ["moderator", "admin"],
    "download_log_file": ["moderator", "admin"],
    "get_logging_config": ["admin"],
    "update_logging_config": ["admin"],
    "get_server_summary": ["moderator", "admin"],
    "get_server_process": ["moderator", "admin"],
    "start_server": ["moderator", "admin"],
    "stop_server": ["moderator", "admin"],
    "restart_server": ["moderator", "admin"],
    "send_command": ["moderator", "admin"],
    "update_server": ["admin"],
    "delete_server": ["admin"],
    "get_server_status": ["user", "moderator", "admin"],
    "validate_server": ["user", "moderator", "admin"],
    "get_server_process_info": ["user", "moderator", "admin"],
    "list_servers": ["user", "moderator", "admin"],
    "get_application_diagnostics": ["admin"],
    "get_diagnostic_activity": ["admin"],
    "get_diagnostic_history": ["admin"],
    "get_diagnostic_report": ["admin"],
    "get_diagnostic_runs": ["admin"],
    "get_diagnostic_trace": ["admin"],
    "compare_diagnostic_snapshots": ["admin"],
    "get_subsystem_diagnostics": ["admin"],
    "list_users": ["moderator", "admin"],
    "delete_user": ["admin"],
    "disable_user": ["admin"],
    "enable_user": ["admin"],
    "update_user_role": ["admin"],
    "get_server_bans": ["admin"],
    "add_server_ban": ["admin"],
    "remove_server_ban": ["admin"],
    "get_global_bans": ["admin"],
    "add_global_ban": ["admin"],
    "remove_global_ban": ["admin"],
    "kick_server_players": ["admin"],
    "message_server_players": ["moderator", "admin"],
    "transfer_server_players": ["moderator", "admin"],
    "list_downloads": ["moderator", "admin"],
    "upload_custom_zip": ["admin"],
    "delete_custom_zip": ["admin"],
    "prune_downloads": ["admin"],
    "install_server": ["admin"],
    "get_server_settings": ["user", "moderator", "admin"],
    "set_server_setting": ["admin"],
    "get_plugin_pages": ["user", "moderator", "admin"],
    "list_plugins": ["admin"],
    "trigger_plugin_event": ["admin"],
    "set_plugin_status": ["admin"],
    "reload_plugin": ["admin"],
    "reload_plugins": ["admin"],
    "get_plugin_settings": ["user", "moderator", "admin"],
    "update_plugin_settings": ["admin"],
    "list_host_credentials": ["admin"],
    "rotate_host_credential": ["admin"],
    "download_credential_backup_emergency_kit": ["admin"],
    "list_plugin_credentials": ["admin"],
    "get_plugin_credentials": ["admin"],
    "update_plugin_credentials": ["admin"],
    "delete_plugin_credentials": ["admin"],
    "generate_plugin_credentials": ["admin"],
    "list_server_identity_credentials": ["admin"],
    "get_server_identity_credential": ["admin"],
    "generate_server_identity_credential": ["admin"],
    "save_server_identity_credential": ["admin"],
    "import_server_identity_credential": ["admin"],
    "delete_server_identity_credential": ["admin"],
    "export_server_identity_credential": ["admin"],
    "set_properties": ["moderator", "admin"],
    "get_properties": ["moderator", "admin"],
    "get_raw_properties": ["moderator", "admin"],
    "get_packet_limit_config": ["moderator", "admin"],
    "set_packet_limit_config": ["moderator", "admin"],
    "reload_packet_limit_config": ["moderator", "admin"],
    "prune_backups": ["moderator", "admin"],
    "list_server_snapshots": ["moderator", "admin"],
    "create_server_snapshot": ["moderator", "admin"],
    "delete_server_snapshot": ["moderator", "admin"],
    "inspect_server_snapshot": ["moderator", "admin"],
    "plan_snapshot_restore": ["moderator", "admin"],
    "restore_server_snapshot": ["moderator", "admin"],
    "download_server_snapshot": ["moderator", "admin"],
    "import_server_snapshot": ["moderator", "admin"],
    "export_decrypted_snapshot": ["admin"],
    "get_restore_recovery": ["moderator", "admin"],
    "recover_server_backup": ["moderator", "admin"],
    "get_backup_health": ["moderator", "admin"],
    "manage_server_snapshot": ["moderator", "admin"],
    "prepare_backup_copy": ["admin"],
    "dry_run_server_restore": ["moderator", "admin"],
    "cleanup_backup_destination": ["admin"],
    "download_backup_recovery_report": ["moderator", "admin"],
    "begin_passkey_registration": ["user", "moderator", "admin"],
    "begin_passkey_step_up": ["user", "moderator", "admin"],
    "complete_passkey_registration": ["user", "moderator", "admin"],
    "confirm_account_mfa": ["user", "moderator", "admin"],
    "create_integration_token": ["user", "moderator", "admin"],
    "disable_account_mfa": ["user", "moderator", "admin"],
    "enroll_account_mfa": ["user", "moderator", "admin"],
    "get_access_policy": ["user", "moderator", "admin"],
    "get_account_security": ["user", "moderator", "admin"],
    "get_account_server_access": ["admin"],
    "get_application_health": ["user", "moderator", "admin"],
    "get_server_addon_icon": ["moderator", "admin"],
    "get_world_icon": ["user", "moderator", "admin"],
    "list_access_servers": ["user", "moderator", "admin"],
    "list_account_integration_tokens": ["admin"],
    "list_account_login_sessions": ["admin"],
    "list_account_passkeys": ["admin"],
    "list_integration_tokens": ["user", "moderator", "admin"],
    "list_login_sessions": ["user", "moderator", "admin"],
    "list_passkeys": ["user", "moderator", "admin"],
    "list_security_activity": ["user", "moderator", "admin"],
    "list_trusted_devices": ["user", "moderator", "admin"],
    "preview_account_server_access": ["admin"],
    "preview_integration_token": ["user", "moderator", "admin"],
    "rename_login_session": ["user", "moderator", "admin"],
    "rename_passkey": ["user", "moderator", "admin"],
    "reset_account_mfa": ["admin"],
    "revoke_account_integration_token": ["admin"],
    "revoke_account_login_session": ["admin"],
    "revoke_account_login_sessions": ["admin"],
    "revoke_all_integration_tokens": ["user", "moderator", "admin"],
    "revoke_integration_token": ["user", "moderator", "admin"],
    "revoke_login_session": ["user", "moderator", "admin"],
    "revoke_login_sessions": ["user", "moderator", "admin"],
    "revoke_passkey": ["user", "moderator", "admin"],
    "revoke_trusted_device": ["user", "moderator", "admin"],
    "revoke_trusted_devices": ["user", "moderator", "admin"],
    "rotate_account_recovery_codes": ["user", "moderator", "admin"],
    "rotate_integration_token": ["user", "moderator", "admin"],
    "get_account_permissions": ["admin"],
    "preview_account_permissions": ["admin"],
    "set_account_permissions": ["admin"],
    "set_account_server_access": ["admin"],
    "shutdown_web_runtime": ["admin"],
    "restart_web_runtime": ["admin"],
    "verify_account_security": ["user", "moderator", "admin"],
    "verify_account_security_passkey": ["user", "moderator", "admin"],
    "upload_content_file": ["admin"],
    "download_content_file": ["moderator", "admin"],
    "delete_content_file": ["admin"],
    "list_marketplace_sources": ["admin"],
    "create_marketplace_source": ["admin"],
    "sync_all_marketplace_sources": ["admin"],
    "update_marketplace_source": ["admin"],
    "delete_marketplace_source": ["admin"],
    "sync_marketplace_source": ["admin"],
    "get_marketplace_catalog": ["admin"],
    "install_marketplace_item": ["admin"],
    "upgrade_marketplace_item": ["admin"],
}


def test_migration_preserves_existing_role_grants(core_openapi_schema):
    schema = core_openapi_schema
    operations = {
        operation["operationId"]: operation
        for item in schema["paths"].values()
        for operation in item.values()
    }
    authenticated = {
        identifier
        for identifier, operation in operations.items()
        if operation["x-bsm-access"]["authentication"] == "required"
    }
    assert authenticated == set(ROLE_BASELINE.keys())
    for identifier, roles in ROLE_BASELINE.items():
        assert (
            operations[identifier]["x-bsm-access"]["allowed_roles"] == roles
        ), identifier


async def test_plugin_permission_lifecycle(app_context, test_app, plugin_factory):
    test_app.openapi_schema = {"sentinel": True}
    plugin = await plugin_factory(
        "permission_example",
        """
from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase
class Plugin(PluginBase):
    version = "1.0.0"
    http_permissions = [
        ("plugin:permission_example:jobs:run", "Run jobs", ["moderator"]),
    ]
""",
    )
    policy = app_context.plugin_manager.access_policy
    assert "plugin:permission_example:jobs:run" in policy.resolve("moderator")
    assert test_app.openapi_schema is None
    assert await app_context.plugin_manager.unload_plugin_by_name("permission_example")
    assert "plugin:permission_example:jobs:run" not in policy.descriptions
    with pytest.raises(AttributeError):
        _ = plugin.api.runtime.register_http_permission


@pytest.mark.parametrize("assigned", [False, True])
async def test_server_probes_never_run_for_anonymous_or_unprivileged_tokens(
    test_app, unauth_client, admin_auth_client, app_context, monkeypatch, assigned
):
    from bedrock_server_manager.db.models import Server
    from bedrock_server_manager.utils import server as server_utils
    from bedrock_server_manager.web.security.authorization import SERVER_PERMISSIONS

    await app_context.server_service.register_or_update_server(
        "allowed", status="STOPPED"
    )
    async with app_context.storage.transaction() as session:
        allowed = await session.scalar(
            select(Server.access_id).where(Server.server_name == "allowed")
        )
    payload = {
        "name": "No private server access",
        "permissions": sorted(SERVER_PERMISSIONS) if assigned else ["account:read"],
    }
    if assigned:
        payload["server_ids"] = [allowed]
    issued = await admin_auth_client.post("/api/v1/account/tokens", json=payload)
    assert issued.status_code == 201
    token = issued.json()["token"]
    # Register a real identity so the same denial must hold for known and absent names.
    await app_context.server_service.register_or_update_server(
        "private", status="STOPPED"
    )
    probe = AsyncMock(
        side_effect=AssertionError("Resource probed before authorization")
    )
    monkeypatch.setattr(server_utils, "validate_server", probe)
    monkeypatch.setattr(
        app_context,
        "get_server",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Registered server probed")
        ),
    )
    routes = [
        route
        for route in api_routes(test_app)
        if any(
            node.call in {validate_server_exists, validate_server_registered}
            for node in dependency_tree(route.dependant)
        )
    ]
    assert routes
    for route in routes:
        for name in ("private", "missing"):
            path = re.sub(r"\{[^}]+\}", "1", route.path.replace("{server_name}", name))
            method = next(iter(route.methods - {"HEAD", "OPTIONS"}))
            anonymous = await unauth_client.request(method, path, json={})
            assert anonymous.status_code == 401, (method, path, anonymous.text)
            restricted = await unauth_client.request(
                method, path, json={}, headers={"Authorization": f"Bearer {token}"}
            )
            assert restricted.status_code == 403, (method, path, restricted.text)
    probe.assert_not_awaited()


async def test_preview_is_not_a_mutation_step_up_exception(
    admin_auth_client, test_user, app_context
):
    from sqlalchemy import update

    from bedrock_server_manager.db.models import LoginSession

    account = (await admin_auth_client.get("/api/v1/account")).json()
    async with app_context.storage.transaction() as db:
        await db.execute(
            update(LoginSession)
            .where(LoginSession.id == account["session_id"])
            .values(verified_at=0)
        )
    path = f"/api/v1/access/users/{test_user.id}/servers"
    payload = {"mode": "assigned", "grants": []}
    assert (
        await admin_auth_client.post(path + "/preview", json=payload)
    ).status_code == 200
    assert (await admin_auth_client.put(path, json=payload)).status_code == 403


def test_contextual_access_metadata(core_openapi_schema):
    schema = core_openapi_schema
    assert (
        "recent-interactive-verification"
        in schema["paths"]["/api/v1/account/tokens"]["post"]["x-bsm-access"][
            "additional_checks"
        ]
    )
    assert schema["paths"]["/api/v1/plugins/{plugin_name}/settings"]["get"][
        "x-bsm-access"
    ]["credential_alternatives"]


def test_conditional_access_contract_has_actual_capabilities(core_openapi_schema):
    document = core_openapi_schema
    for path, method, permission, local in (
        ("/api/v1/health", "get", "health:read", "LocalReadiness"),
        ("/api/v1/runtime/shutdown", "post", "runtime:shutdown", "APIKeyHeader"),
        ("/api/v1/runtime/restart", "post", "runtime:restart", "LocalRestart"),
    ):
        operation = document["paths"][path][method]
        alternatives = operation["x-bsm-access"]["credential_alternatives"]
        assert any(item["permissions"] == [permission] for item in alternatives)
        assert {"OAuth2PasswordBearer": [permission]} in operation["security"]
        assert {local: []} in operation["security"]
    operation = document["paths"]["/api/v1/logs/history"]["get"]
    assert {"OAuth2PasswordBearer": ["application:logs"]} in operation["security"]
    assert {"OAuth2PasswordBearer": ["servers:logs"]} in operation["security"]
