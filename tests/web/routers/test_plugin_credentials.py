"""Integration tests for declarative plugin credentials_model and write-only credentials API."""

import os
import stat
from pathlib import Path

import pytest

CREDENTIAL_PLUGIN_CODE = '''"""Plugin declaring a credentials_model."""

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from bedrock_server_manager.plugins.plugin_base import PluginBase


class DemoCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_token: SecretStr = Field(
        min_length=4, description="Primary bearer token for external API."
    )
    webhook_secret: SecretStr | None = Field(
        default=None, description="Optional HMAC signing secret."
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

from bedrock_server_manager.plugins.plugin_base import PluginBase


class PlainPlugin(PluginBase):
    version = "1.0.0"
'''

INVALID_CREDENTIAL_MODEL_CODE = '''"""Plugin with an invalid credentials_model."""

from bedrock_server_manager.plugins.plugin_base import PluginBase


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
    listed = (await admin_auth_client.get("/api/plugins")).json()["plugins"]
    assert listed["cred_demo"]["has_credentials"] is True
    assert listed["plain_demo"]["has_credentials"] is False

    # 2. Auth enforcement
    assert (
        await unauth_client.get("/api/plugins/cred_demo/credentials")
    ).status_code == 401
    assert (
        await auth_client.put(
            "/api/plugins/cred_demo/credentials",
            json={"credentials": {"api_token": "secret-1234"}},
        )
    ).status_code == 403
    assert (
        await auth_client.delete("/api/plugins/cred_demo/credentials")
    ).status_code == 403

    # 3. Initial GET returns unset status and sanitized write-only schema
    initial_resp = await admin_auth_client.get("/api/plugins/cred_demo/credentials")
    assert initial_resp.status_code == 200
    initial = initial_resp.json()
    assert initial["configured"] is False
    assert initial["updated_at"] is None
    assert initial["fields"] == {
        "api_token": {"configured": False, "required": True},
        "webhook_secret": {"configured": False, "required": False},
        "plain_key": {"configured": False, "required": False},
    }
    schema_props = initial["credentials_schema"]["properties"]
    assert schema_props["api_token"]["writeOnly"] is True
    assert schema_props["api_token"]["format"] == "password"
    assert schema_props["plain_key"]["writeOnly"] is True
    assert "default" not in schema_props["plain_key"]
    assert "leaked-default-should-be-stripped" not in initial_resp.text
    assert await plugin.has_plugin_credentials() is False
    assert await plugin.get_plugin_credentials() is None

    # 4. Validation errors report field paths without echoing submitted values
    bad_val = await admin_auth_client.put(
        "/api/plugins/cred_demo/credentials",
        json={"credentials": {"api_token": "ab"}},
    )
    assert bad_val.status_code == 400
    assert "api_token" in bad_val.text
    assert '"ab"' not in bad_val.text

    unknown_field = await admin_auth_client.put(
        "/api/plugins/cred_demo/credentials",
        json={"credentials": {"rogue": "super-secret-rogue-val"}},
    )
    assert unknown_field.status_code == 400
    assert "rogue" in unknown_field.text
    assert "super-secret-rogue-val" not in unknown_field.text

    # 5. PUT writes credentials to secured storage without returning secret values
    put_resp = await admin_auth_client.put(
        "/api/plugins/cred_demo/credentials",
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

    # GET still never leaks secrets
    status_resp = await admin_auth_client.get("/api/plugins/cred_demo/credentials")
    assert status_resp.status_code == 200
    assert "tok-alpha-9999" not in status_resp.text
    assert "whsec-initial-1111" not in status_resp.text
    assert status_resp.json()["configured"] is True

    # Settings & diagnostics never expose credentials
    settings_resp = await admin_auth_client.get("/api/plugins/cred_demo/settings")
    assert "tok-alpha-9999" not in settings_resp.text
    diag_report = await app_context.diagnostics.report()
    assert "tok-alpha-9999" not in diag_report.model_dump_json()

    # 6. Merge update (replace=False) rotates one field while keeping others
    rotate_resp = await admin_auth_client.put(
        "/api/plugins/cred_demo/credentials",
        json={"credentials": {"webhook_secret": "whsec-rotated-2222"}},
    )
    assert rotate_resp.status_code == 200
    assert "whsec-rotated-2222" not in rotate_resp.text
    loaded = await plugin.get_plugin_credentials()
    assert loaded.api_token.get_secret_value() == "tok-alpha-9999"
    assert loaded.webhook_secret.get_secret_value() == "whsec-rotated-2222"

    # 7. Full replace (replace=True) drops omitted optional fields
    replace_resp = await admin_auth_client.put(
        "/api/plugins/cred_demo/credentials",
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
        "/api/plugins/cred_demo/credentials", params={"field": "nonexistent"}
    )
    assert del_bad_field.status_code == 400

    del_req_field = await admin_auth_client.delete(
        "/api/plugins/cred_demo/credentials", params={"field": "api_token"}
    )
    assert del_req_field.status_code == 200
    assert del_req_field.json()["deleted"] is True
    assert del_req_field.json()["configured"] is False
    assert del_req_field.json()["fields"]["api_token"]["configured"] is False
    assert await plugin.get_plugin_credentials() is None

    # Re-write and delete all
    await admin_auth_client.put(
        "/api/plugins/cred_demo/credentials",
        json={"credentials": {"api_token": "tok-final-4444"}},
    )
    del_all = await admin_auth_client.delete("/api/plugins/cred_demo/credentials")
    assert del_all.status_code == 200
    assert del_all.json()["deleted"] is True
    assert del_all.json()["configured"] is False
    assert del_all.json()["updated_at"] is None
    assert not cred_file.exists()

    # Repeating delete all is idempotent
    del_again = await admin_auth_client.delete("/api/plugins/cred_demo/credentials")
    assert del_again.status_code == 200
    assert del_again.json()["deleted"] is False

    # 9. Plugins without credentials_model and unknown plugins return 400
    assert (
        await admin_auth_client.get("/api/plugins/plain_demo/credentials")
    ).status_code == 400
    assert (
        await admin_auth_client.get("/api/plugins/unknown_plugin/credentials")
    ).status_code == 400
    assert await plain.has_plugin_credentials() is False

    # 10. Internal credentials management APIs are NOT exposed to plugins
    for method in (
        "get_plugin_credentials",
        "update_plugin_credentials",
        "delete_plugin_credentials",
    ):
        with pytest.raises(AttributeError, match="is not exposed to plugins"):
            getattr(plain.api.plugins, method)

    # 11. Upload validation rejects invalid credentials_model declarations
    bad_upload = await admin_auth_client.post(
        "/api/plugins/upload",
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
