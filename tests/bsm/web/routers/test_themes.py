"""Integration tests for /api/themes endpoints (list, upload, delete)."""

from pathlib import Path

VALID_THEME_CSS = """/* Custom midnight ocean theme */
:root[data-theme="ocean_custom"] {
  --bsm-bg: #0b132b;
  --bsm-fg: #e0fbfc;
}
"""


async def test_theme_upload_list_serve_and_delete_lifecycle(
    admin_auth_client, auth_client, request_client, app_context
):
    themes_dir = Path(app_context.settings.get("paths.themes"))

    # Upload a valid custom CSS theme
    upload = await admin_auth_client.post(
        "/api/v1/themes/upload",
        files={
            "file": ("ocean_custom.css", VALID_THEME_CSS.encode("utf-8"), "text/css")
        },
    )
    assert upload.status_code == 200
    payload = upload.json()
    assert payload["status"] == "success"
    assert payload["theme_name"] == "ocean_custom"
    assert payload["filename"] == "ocean_custom.css"
    assert payload["url"] == "/themes/ocean_custom.css"
    assert payload["size_bytes"] == len(VALID_THEME_CSS.encode("utf-8"))
    assert (themes_dir / "ocean_custom.css").is_file()

    # Listed publicly via GET /api/themes and served at /themes/ocean_custom.css
    async with request_client() as unauth:
        listing = await unauth.get("/api/v1/themes")
        assert listing.status_code == 200
        assert listing.json()["themes"][0] == "default"
        assert "ocean_custom" in listing.json()["themes"]

        served = await unauth.get("/themes/ocean_custom.css")
        assert served.status_code == 200
        assert "--bsm-bg: #0b132b" in served.text

    # Conflict on duplicate without overwrite=true
    dup = await admin_auth_client.post(
        "/api/v1/themes/upload",
        files={
            "file": ("ocean_custom.css", VALID_THEME_CSS.encode("utf-8"), "text/css")
        },
    )
    assert dup.status_code == 409

    # Overwrite succeeds when overwrite=true
    updated_css = ':root[data-theme="ocean_custom"] { --bsm-bg: #112233; }\n'
    overwrite_resp = await admin_auth_client.post(
        "/api/v1/themes/upload",
        params={"overwrite": "true"},
        files={"file": ("ocean_custom.css", updated_css.encode("utf-8"), "text/css")},
    )
    assert overwrite_resp.status_code == 200
    assert (themes_dir / "ocean_custom.css").read_text(encoding="utf-8") == updated_css

    # User selects the custom theme; deleting it resets the user back to default
    select_resp = await auth_client.post(
        "/api/v1/account/theme", json={"theme": "ocean_custom"}
    )
    assert select_resp.status_code == 200
    assert (await auth_client.get("/api/v1/account")).json()["theme"] == "ocean_custom"

    delete_resp = await admin_auth_client.delete("/api/v1/themes/ocean_custom")
    assert delete_resp.status_code == 200
    assert not (themes_dir / "ocean_custom.css").exists()
    assert (await auth_client.get("/api/v1/account")).json()["theme"] == "default"

    # Deleting a missing theme returns 404
    missing_resp = await admin_auth_client.delete("/api/v1/themes/ocean_custom")
    assert missing_resp.status_code == 404


async def test_theme_upload_and_delete_validation_and_permissions(
    admin_auth_client, auth_client, app_context
):
    # Non-admin cannot upload or delete themes
    assert (
        await auth_client.post(
            "/api/v1/themes/upload",
            files={"file": ("nope.css", VALID_THEME_CSS.encode("utf-8"), "text/css")},
        )
    ).status_code == 403
    assert (await auth_client.delete("/api/v1/themes/nope")).status_code == 403

    # Reject non-CSS extension
    bad_ext = await admin_auth_client.post(
        "/api/v1/themes/upload",
        files={"file": ("theme.txt", VALID_THEME_CSS.encode("utf-8"), "text/plain")},
    )
    assert bad_ext.status_code == 400

    # Reject shadowing built-in theme
    builtin_collision = await admin_auth_client.post(
        "/api/v1/themes/upload",
        files={"file": ("default.css", VALID_THEME_CSS.encode("utf-8"), "text/css")},
    )
    assert builtin_collision.status_code == 400
    assert "built-in" in builtin_collision.json()["error"]["message"].lower()

    # Reject deleting built-in theme
    del_builtin = await admin_auth_client.delete("/api/v1/themes/light")
    assert del_builtin.status_code == 400

    # Reject HTML/script payload, unbalanced braces, and empty CSS
    for filename, content in (
        ("xss.css", b"<script>alert(1)</script> body { color: red; }"),
        ("broken.css", b"body { color: red;"),
        ("empty.css", b"   \n  "),
        ("no_rules.css", b"/* just a comment */"),
        ("binary.css", b"\x00\x01\x02body { color: red; }"),
    ):
        resp = await admin_auth_client.post(
            "/api/v1/themes/upload",
            files={"file": (filename, content, "text/css")},
        )
        assert (
            resp.status_code == 400
        ), f"Expected 400 for {filename}, got {resp.status_code}"

    # Size limit returns 413
    await app_context.settings.set("web.max_theme_upload_bytes", 128)
    oversized = b":root { --a: " + (b"x" * 300) + b"; }"
    too_big = await admin_auth_client.post(
        "/api/v1/themes/upload",
        files={"file": ("huge.css", oversized, "text/css")},
    )
    assert too_big.status_code == 413
