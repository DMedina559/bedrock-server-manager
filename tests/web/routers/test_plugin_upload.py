"""Integration tests for plugin upload, built-in overrides, and user plugin deletion."""

import io
from pathlib import Path
from zipfile import ZipFile

VALID_STANDALONE_PLUGIN = '''"""Sample standalone test plugin."""

from bedrock_server_manager.plugins.plugin_base import PluginBase


class SampleStandalonePlugin(PluginBase):
    """A valid standalone plugin for upload testing."""

    version = "1.2.3"
    author = "Test Author"

    def on_load(self):
        pass
'''

VALID_PACKAGE_INIT = '''"""Sample package plugin."""

from bedrock_server_manager.plugins.plugin_base import PluginBase
from .helper import HELPER_VERSION


class SamplePackagePlugin(PluginBase):
    """A valid package plugin for upload testing."""

    version = HELPER_VERSION
    author = "Package Author"

    def on_load(self):
        pass
'''

VALID_PACKAGE_HELPER = 'HELPER_VERSION = "2.0.0"\n'


def _make_zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buf.getvalue()


async def test_standalone_and_package_plugin_upload_and_delete(
    admin_auth_client, app_context, tmp_path
):
    user_plugins_dir = Path(app_context.settings.get("paths.plugins"))
    builtin_dir = tmp_path / "builtin_plugins"
    builtin_dir.mkdir()
    (builtin_dir / "builtin_sample.py").write_text(
        VALID_STANDALONE_PLUGIN.replace("1.2.3", "0.1.0"), encoding="utf-8"
    )
    app_context.plugin_manager.plugin_dirs = [user_plugins_dir, builtin_dir]

    # Upload standalone .py plugin
    resp = await admin_auth_client.post(
        "/api/plugins/upload",
        files={
            "file": (
                "sample_standalone.py",
                VALID_STANDALONE_PLUGIN.encode("utf-8"),
                "text/x-python",
            )
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["plugin_name"] == "sample_standalone"
    assert body["plugin_type"] == "standalone"
    assert body["source"] == "user"
    assert body["overrides_builtin"] is False
    assert body["version"] == "1.2.3"
    assert body["enabled"] is False
    assert (user_plugins_dir / "sample_standalone.py").is_file()

    # Duplicate upload without overwrite returns 409
    dup = await admin_auth_client.post(
        "/api/plugins/upload",
        files={
            "file": (
                "sample_standalone.py",
                VALID_STANDALONE_PLUGIN.encode("utf-8"),
                "text/x-python",
            )
        },
    )
    assert dup.status_code == 409

    # Overwrite with updated version succeeds
    updated = VALID_STANDALONE_PLUGIN.replace("1.2.3", "1.2.4")
    ow = await admin_auth_client.post(
        "/api/plugins/upload",
        params={"overwrite": "true"},
        files={
            "file": (
                "sample_standalone.py",
                updated.encode("utf-8"),
                "text/x-python",
            )
        },
    )
    assert ow.status_code == 200
    assert ow.json()["version"] == "1.2.4"

    # Upload package .zip with top-level directory
    pkg_zip = _make_zip(
        {
            "sample_pkg/__init__.py": VALID_PACKAGE_INIT,
            "sample_pkg/helper.py": VALID_PACKAGE_HELPER,
        }
    )
    pkg_resp = await admin_auth_client.post(
        "/api/plugins/upload",
        files={"file": ("ignored_name.zip", pkg_zip, "application/zip")},
    )
    assert pkg_resp.status_code == 200
    pkg_body = pkg_resp.json()
    assert pkg_body["plugin_name"] == "sample_pkg"
    assert pkg_body["plugin_type"] == "package"
    assert pkg_body["version"] == "2.0.0"
    assert (user_plugins_dir / "sample_pkg" / "__init__.py").is_file()

    # Upload package .zip with root __init__.py (uses zip stem)
    root_zip = _make_zip(
        {
            "__init__.py": VALID_PACKAGE_INIT,
            "helper.py": VALID_PACKAGE_HELPER,
        }
    )
    root_resp = await admin_auth_client.post(
        "/api/plugins/upload",
        files={"file": ("root_pkg.zip", root_zip, "application/zip")},
    )
    assert root_resp.status_code == 200
    assert root_resp.json()["plugin_name"] == "root_pkg"
    assert root_resp.json()["plugin_type"] == "package"

    # Verify list_plugins reports origin metadata
    listed = await admin_auth_client.get("/api/plugins")
    assert listed.status_code == 200
    plugins_map = listed.json()["plugins"]
    assert plugins_map["sample_standalone"]["source"] == "user"
    assert plugins_map["sample_standalone"]["overrides_builtin"] is False
    assert plugins_map["sample_standalone"]["plugin_type"] == "standalone"
    assert plugins_map["sample_pkg"]["plugin_type"] == "package"
    assert plugins_map["builtin_sample"]["source"] == "builtin"
    assert plugins_map["builtin_sample"]["overrides_builtin"] is False

    # Delete uploaded plugins
    del_standalone = await admin_auth_client.delete("/api/plugins/sample_standalone")
    assert del_standalone.status_code == 200
    assert del_standalone.json()["reverted_to_builtin"] is False
    assert not (user_plugins_dir / "sample_standalone.py").exists()

    del_pkg = await admin_auth_client.delete("/api/plugins/sample_pkg")
    assert del_pkg.status_code == 200
    assert not (user_plugins_dir / "sample_pkg").exists()

    # Built-in-only plugin cannot be deleted
    del_builtin = await admin_auth_client.delete("/api/plugins/builtin_sample")
    assert del_builtin.status_code == 400

    # Missing plugin returns 404
    del_missing = await admin_auth_client.delete("/api/plugins/does_not_exist")
    assert del_missing.status_code == 404


async def test_user_plugin_can_override_builtin_and_revert_on_delete(
    admin_auth_client, app_context, tmp_path
):
    user_plugins_dir = Path(app_context.settings.get("paths.plugins"))
    builtin_dir = tmp_path / "builtin_override_test"
    builtin_dir.mkdir()
    (builtin_dir / "autostart_plugin.py").write_text(
        VALID_STANDALONE_PLUGIN.replace("1.2.3", "1.0.0"), encoding="utf-8"
    )
    app_context.plugin_manager.plugin_dirs = [user_plugins_dir, builtin_dir]

    override_code = '''"""Custom override of built-in autostart plugin."""

from bedrock_server_manager.plugins.plugin_base import PluginBase


class CustomAutostartOverride(PluginBase):
    """Custom autostart override."""

    version = "9.9.9"
    author = "Override Author"

    def on_load(self):
        pass
'''
    upload = await admin_auth_client.post(
        "/api/plugins/upload",
        files={
            "file": (
                "autostart_plugin.py",
                override_code.encode("utf-8"),
                "text/x-python",
            )
        },
    )
    assert upload.status_code == 200
    data = upload.json()
    assert data["plugin_name"] == "autostart_plugin"
    assert data["source"] == "override"
    assert data["overrides_builtin"] is True
    assert data["version"] == "9.9.9"

    # GET /api/plugins reflects the override version and label
    listed = (await admin_auth_client.get("/api/plugins")).json()["plugins"]
    assert listed["autostart_plugin"]["version"] == "9.9.9"
    assert listed["autostart_plugin"]["source"] == "user"
    assert listed["autostart_plugin"]["overrides_builtin"] is True

    # Deleting the override reverts back to the built-in plugin
    reverted = await admin_auth_client.delete("/api/plugins/autostart_plugin")
    assert reverted.status_code == 200
    assert reverted.json()["reverted_to_builtin"] is True

    listed_after = (await admin_auth_client.get("/api/plugins")).json()["plugins"]
    assert listed_after["autostart_plugin"]["source"] == "builtin"
    assert listed_after["autostart_plugin"]["overrides_builtin"] is False
    assert listed_after["autostart_plugin"]["version"] != "9.9.9"


async def test_plugin_upload_validation_errors_and_permissions(
    admin_auth_client, auth_client, app_context
):
    # Non-admin rejected with 403
    assert (
        await auth_client.post(
            "/api/plugins/upload",
            files={
                "file": (
                    "no_access.py",
                    VALID_STANDALONE_PLUGIN.encode("utf-8"),
                    "text/x-python",
                )
            },
        )
    ).status_code == 403
    assert (
        await auth_client.delete("/api/plugins/autostart_plugin")
    ).status_code == 403

    invalid_cases = [
        ("bad_ext.txt", b"hello"),
        ("123invalid.py", VALID_STANDALONE_PLUGIN.encode("utf-8")),
        ("_private.py", VALID_STANDALONE_PLUGIN.encode("utf-8")),
        ("public.py", VALID_STANDALONE_PLUGIN.encode("utf-8")),
        ("syntax_err.py", b"def broken(:\n    pass\n"),
        ("no_subclass.py", b"x = 42\n"),
        (
            "missing_version.py",
            b"from bedrock_server_manager.plugins.plugin_base import PluginBase\n"
            b"class NoVer(PluginBase):\n    pass\n",
        ),
        (
            "bad_perm.py",
            b"from bedrock_server_manager.plugins.plugin_base import PluginBase\n"
            b"class BadPerm(PluginBase):\n"
            b"    version = '1.0.0'\n"
            b"    permissions = ['not:a:real:scope']\n",
        ),
        ("not_a_zip.zip", b"not zip bytes"),
        ("empty_zip.zip", _make_zip({})),
        ("no_init.zip", _make_zip({"bad_pkg/main.py": "x = 1\n"})),
        (
            "traversal.zip",
            _make_zip({"../escape/__init__.py": VALID_STANDALONE_PLUGIN}),
        ),
    ]
    for filename, content in invalid_cases:
        resp = await admin_auth_client.post(
            "/api/plugins/upload",
            files={"file": (filename, content, "application/octet-stream")},
        )
        assert (
            resp.status_code == 400
        ), f"Expected 400 for {filename}, got {resp.status_code}: {resp.text}"

    # Size limit returns 413
    await app_context.settings.set("web.max_plugin_upload_bytes", 64)
    too_big = await admin_auth_client.post(
        "/api/plugins/upload",
        files={
            "file": (
                "big_plugin.py",
                VALID_STANDALONE_PLUGIN.encode("utf-8"),
                "text/x-python",
            )
        },
    )
    assert too_big.status_code == 413
