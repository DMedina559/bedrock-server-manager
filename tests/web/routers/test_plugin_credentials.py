"""Integration tests for centralized /api/credentials/* endpoints (host & plugins)."""

import os
import stat
from pathlib import Path

import pytest

CREDENTIAL_PLUGIN_CODE = '''"""Plugin declaring a credentials_model with manual and generatable fields."""

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from bedrock_server_manager.plugins import PluginBase, generated_secret


class DemoCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_token: SecretStr = Field(
        min_length=4, description="Primary bearer token for external API."
    )
    webhook_secret: SecretStr | None = generated_secret(
        kind="urlsafe",
        nbytes=24,
        prefix="whsec_",
        auto_init=False,
        reveal_once=True,
        description="Optional HMAC signing secret.",
    )
    plain_key: str | None = Field(
        default="leaked-default-should-be-stripped",
        description="Optional plain string secret.",
    )


class DemoCredentialsPlugin(PluginBase):
    """Plugin with declarative credentials."""

    version = "1.0.0"
    credentials_model = DemoCredentials
'''

NO_CREDENTIAL_PLUGIN_CODE = '''"""Plugin without credentials_model."""

from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase


class PlainPlugin(PluginBase):
    version = "1.0.0"
'''

INVALID_CREDENTIAL_MODEL_CODE = '''"""Plugin with an invalid credentials_model."""

from bedrock_server_manager.plugins.sdk.plugin_base import PluginBase


class BrokenCredsPlugin(PluginBase):
    version = "1.0.0"
    credentials_model = "not-a-model"
'''


async def test_declarative_credentials_lifecycle_and_write_only_contract(
    admin_auth_client, auth_client, unauth_client, app_context, plugin_factory
):
    plugin = await plugin_factory("cred_demo", CREDENTIAL_PLUGIN_CODE)
    plain = await plugin_factory("plain_demo", NO_CREDENTIAL_PLUGIN_CODE)

    # 1. GET /api/plugins reports has_credentials accurately
    listed = (await admin_auth_client.get("/api/v1/plugins")).json()["plugins"]
    assert listed["cred_demo"]["has_credentials"] is True
    assert listed["plain_demo"]["has_credentials"] is False

    # 2. Auth enforcement on /api/credentials/plugins/*
    assert (
        await unauth_client.get("/api/v1/credentials/plugins/cred_demo")
    ).status_code == 401
    assert (
        await auth_client.put(
            "/api/v1/credentials/plugins/cred_demo",
            json={"credentials": {"api_token": "secret-1234"}},
        )
    ).status_code == 403
    assert (
        await auth_client.delete("/api/v1/credentials/plugins/cred_demo")
    ).status_code == 403

    # 2b. GET /api/credentials/plugins lists only plugins with credentials_model
    all_plugins_resp = await admin_auth_client.get("/api/v1/credentials/plugins")
    assert all_plugins_resp.status_code == 200
    listed_ids = [item["plugin_id"] for item in all_plugins_resp.json()["plugins"]]
    assert "cred_demo" in listed_ids
    assert "plain_demo" not in listed_ids

    # 3. Initial GET returns unset status and sanitized write-only schema
    initial_resp = await admin_auth_client.get("/api/v1/credentials/plugins/cred_demo")
    assert initial_resp.status_code == 200
    initial = initial_resp.json()
    assert initial["readiness"] == "unconfigured"
    assert initial["configured"] is False
    assert initial["updated_at"] is None
    assert initial["fields"]["api_token"]["configured"] is False
    assert initial["fields"]["api_token"]["required"] is True
    assert initial["fields"]["api_token"]["generatable"] is False
    assert initial["fields"]["webhook_secret"]["generatable"] is True
    assert initial["fields"]["webhook_secret"]["generator_kind"] == "urlsafe"
    assert initial["fields"]["webhook_secret"]["reveal_once"] is True

    schema_props = initial["credentials_schema"]["properties"]
    assert schema_props["api_token"]["writeOnly"] is True
    assert schema_props["api_token"]["format"] == "password"
    assert schema_props["plain_key"]["writeOnly"] is True
    assert "default" not in schema_props["plain_key"]
    assert "leaked-default-should-be-stripped" not in initial_resp.text
    assert schema_props["webhook_secret"]["x-bsm-generate"]["prefix"] == "whsec_"
    assert await plugin.has_plugin_credentials() is False
    assert await plugin.get_plugin_credentials() is None

    # 4. Validation errors report field paths without echoing submitted values
    bad_val = await admin_auth_client.put(
        "/api/v1/credentials/plugins/cred_demo",
        json={"credentials": {"api_token": "ab"}},
    )
    assert bad_val.status_code == 400
    assert "api_token" in bad_val.text
    assert '"ab"' not in bad_val.text

    unknown_field = await admin_auth_client.put(
        "/api/v1/credentials/plugins/cred_demo",
        json={"credentials": {"rogue": "super-secret-rogue-val"}},
    )
    assert unknown_field.status_code == 400
    assert "rogue" in unknown_field.text
    assert "super-secret-rogue-val" not in unknown_field.text

    # 5. PUT writes credentials to secured storage without returning secret values
    put_resp = await admin_auth_client.put(
        "/api/v1/credentials/plugins/cred_demo",
        json={
            "credentials": {
                "api_token": "tok-alpha-9999",
                "webhook_secret": "whsec-initial-1111",
            }
        },
    )
    assert put_resp.status_code == 200
    assert "tok-alpha-9999" not in put_resp.text
    assert "whsec-initial-1111" not in put_resp.text
    put_data = put_resp.json()
    assert put_data["readiness"] == "configured"
    assert put_data["configured"] is True
    assert put_data["updated_at"] is not None
    assert put_data["fields"]["api_token"]["configured"] is True
    assert put_data["fields"]["webhook_secret"]["configured"] is True
    assert put_data["fields"]["plain_key"]["configured"] is False

    # Stored in <config_dir>/credentials/plugins/cred_demo/credentials.json with 0600 mode
    cred_file = (
        Path(app_context.config_dir)
        / "credentials"
        / "plugins"
        / "cred_demo"
        / "credentials.json"
    )
    assert cred_file.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(cred_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(cred_file.parent.stat().st_mode) == 0o700

    # Plugin reads typed SecretStr instance via PluginBase helper
    assert await plugin.has_plugin_credentials() is True
    loaded = await plugin.get_plugin_credentials()
    assert loaded is not None
    assert loaded.api_token.get_secret_value() == "tok-alpha-9999"
    assert loaded.webhook_secret.get_secret_value() == "whsec-initial-1111"

    # 5b. POST /api/credentials/plugins/cred_demo/generate
    # Rejects non-generatable field
    bad_gen = await admin_auth_client.post(
        "/api/v1/credentials/plugins/cred_demo/generate",
        json={"fields": ["api_token"], "force": True},
    )
    assert bad_gen.status_code == 400

    # force=False skips already-configured webhook_secret
    noop_gen = await admin_auth_client.post(
        "/api/v1/credentials/plugins/cred_demo/generate",
        json={"fields": ["webhook_secret"], "force": False},
    )
    assert noop_gen.status_code == 200
    assert noop_gen.json()["generated_fields"] == []
    assert noop_gen.json()["revealed"] == {}

    # force=True rotates webhook_secret and returns reveal_once plaintext with no-store
    rot_gen = await admin_auth_client.post(
        "/api/v1/credentials/plugins/cred_demo/generate",
        json={"fields": ["webhook_secret"], "force": True},
    )
    assert rot_gen.status_code == 200
    assert rot_gen.headers.get("cache-control") == "no-store"
    rot_data = rot_gen.json()
    assert rot_data["generated_fields"] == ["webhook_secret"]
    revealed_secret = rot_data["revealed"]["webhook_secret"]
    assert revealed_secret.startswith("whsec_")
    assert revealed_secret != "whsec-initial-1111"
    loaded_after_gen = await plugin.get_plugin_credentials()
    assert loaded_after_gen.webhook_secret.get_secret_value() == revealed_secret

    # GET still never leaks secrets
    status_resp = await admin_auth_client.get("/api/v1/credentials/plugins/cred_demo")
    assert status_resp.status_code == 200
    assert "tok-alpha-9999" not in status_resp.text
    assert revealed_secret not in status_resp.text
    assert status_resp.json()["configured"] is True

    # Settings & diagnostics never expose credentials
    settings_resp = await admin_auth_client.get("/api/v1/plugins/cred_demo/settings")
    assert "tok-alpha-9999" not in settings_resp.text
    diag_report = await app_context.diagnostics.report()
    assert "tok-alpha-9999" not in diag_report.model_dump_json()

    # 6. Merge update (replace=False) rotates one field while keeping others
    rotate_resp = await admin_auth_client.put(
        "/api/v1/credentials/plugins/cred_demo",
        json={"credentials": {"webhook_secret": "whsec-rotated-2222"}},
    )
    assert rotate_resp.status_code == 200
    assert "whsec-rotated-2222" not in rotate_resp.text
    loaded = await plugin.get_plugin_credentials()
    assert loaded.api_token.get_secret_value() == "tok-alpha-9999"
    assert loaded.webhook_secret.get_secret_value() == "whsec-rotated-2222"

    # 7. Full replace (replace=True) drops omitted optional fields
    replace_resp = await admin_auth_client.put(
        "/api/v1/credentials/plugins/cred_demo",
        json={
            "credentials": {"api_token": "tok-replaced-3333"},
            "replace": True,
        },
    )
    assert replace_resp.status_code == 200
    assert replace_resp.json()["fields"]["api_token"]["configured"] is True
    assert replace_resp.json()["fields"]["webhook_secret"]["configured"] is False
    loaded = await plugin.get_plugin_credentials()
    assert loaded.api_token.get_secret_value() == "tok-replaced-3333"
    assert loaded.webhook_secret is None

    # 8. Delete individual field and delete all credentials
    del_bad_field = await admin_auth_client.delete(
        "/api/v1/credentials/plugins/cred_demo", params={"field": "nonexistent"}
    )
    assert del_bad_field.status_code == 400

    del_req_field = await admin_auth_client.delete(
        "/api/v1/credentials/plugins/cred_demo", params={"field": "api_token"}
    )
    assert del_req_field.status_code == 200
    assert del_req_field.json()["deleted"] is True
    assert del_req_field.json()["configured"] is False
    assert del_req_field.json()["readiness"] == "unconfigured"
    assert del_req_field.json()["fields"]["api_token"]["configured"] is False
    assert await plugin.get_plugin_credentials() is None

    # Re-write and delete all
    await admin_auth_client.put(
        "/api/v1/credentials/plugins/cred_demo",
        json={"credentials": {"api_token": "tok-final-4444"}},
    )
    del_all = await admin_auth_client.delete("/api/v1/credentials/plugins/cred_demo")
    assert del_all.status_code == 200
    assert del_all.json()["deleted"] is True
    assert del_all.json()["configured"] is False
    assert del_all.json()["updated_at"] is None
    assert not cred_file.exists()

    # Repeating delete all is idempotent
    del_again = await admin_auth_client.delete("/api/v1/credentials/plugins/cred_demo")
    assert del_again.status_code == 200
    assert del_again.json()["deleted"] is False

    # 9. Plugins without credentials_model and unknown plugins return 400
    assert (
        await admin_auth_client.get("/api/v1/credentials/plugins/plain_demo")
    ).status_code == 400
    assert (
        await admin_auth_client.get("/api/v1/credentials/plugins/unknown_plugin")
    ).status_code == 400
    assert await plain.has_plugin_credentials() is False

    # 10. Internal credentials management APIs are NOT exposed to plugins
    for method in (
        "list_host_credentials",
        "rotate_host_credential",
        "list_plugin_credentials",
        "get_plugin_credentials",
        "update_plugin_credentials",
        "delete_plugin_credentials",
        "generate_plugin_credentials",
    ):
        with pytest.raises(AttributeError, match="is not exposed to plugins"):
            getattr(plain.api.credentials, method)

    # 11. Upload validation rejects invalid credentials_model declarations
    bad_upload = await admin_auth_client.post(
        "/api/v1/plugins/upload",
        files={
            "file": (
                "broken_creds_plugin.py",
                INVALID_CREDENTIAL_MODEL_CODE.encode("utf-8"),
                "text/x-python",
            )
        },
    )
    assert bad_upload.status_code == 400
    assert "credentials_model" in bad_upload.text


async def test_host_credentials_endpoints_and_backup_emergency_kit(
    admin_auth_client, auth_client, unauth_client
):
    assert (await unauth_client.get("/api/v1/credentials/host")).status_code == 401
    assert (await auth_client.get("/api/v1/credentials/host")).status_code == 403

    overview_resp = await admin_auth_client.get("/api/v1/credentials/host")
    assert overview_resp.status_code == 200
    overview = overview_resp.json()
    assert "jwt" in overview
    assert "mfa" in overview
    assert "backup" in overview

    # Rotate backup key via centralized route
    rot_backup = await admin_auth_client.post("/api/v1/credentials/host/backup/rotate")
    assert rot_backup.status_code == 200
    rot_data = rot_backup.json()
    assert rot_data["kind"] == "backup"
    assert rot_data["active_key_id"]
    assert rot_data["key_count"] >= 1

    # Export emergency kit via centralized route
    kit_resp = await admin_auth_client.get(
        f"/api/v1/credentials/host/backup/{rot_data['active_key_id']}/emergency-kit"
    )
    assert kit_resp.status_code == 200
    assert kit_resp.headers.get("cache-control") == "no-store"
    assert "Recovery key:" in kit_resp.text
