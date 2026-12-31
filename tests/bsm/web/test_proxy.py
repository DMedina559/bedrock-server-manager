"""Proxy ingress and HTTPS integration coverage using the real application."""

from html.parser import HTMLParser
from urllib.parse import urlsplit

import bsm_frontend
import pytest
from httpx2 import ASGITransport, AsyncClient
from pydantic import ValidationError

from bedrock_server_manager.web.app import create_web_app


class AssetParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.bases = []
        self.assets = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "base":
            self.bases.append(attributes)
        if tag in ("script", "link"):
            url = attributes.get("src") or attributes.get("href")
            if url and url.startswith("./"):
                self.assets.append(url)


@pytest.mark.parametrize("header_name", ["X-Forwarded-Prefix", "X-Ingress-Path"])
async def test_frontend_assets_through_proxy(app_context, header_name):
    app = create_web_app(app_context)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://bsm.test"
    ) as client:
        for prefix in (
            "",
            "/api/hassio_ingress/token",
            "/app",
            "/proxy/app/token",
            "/proxy/%C3%A9",
        ):
            headers = {header_name: prefix, "X-Forwarded-Proto": "https"}
            response = await client.get("/app/settings/account", headers=headers)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            parser = AssetParser()
            parser.feed(response.text)
            assert len(parser.bases) == 1
            assert parser.bases[0]["href"] == prefix + "/app/"
            assert parser.bases[0]["data-api-base"] == prefix
            assert parser.assets
            for asset in parser.assets:
                # Emulate the gateway removing its external prefix.
                result = await client.get(
                    "/app/" + asset.removeprefix("./"), headers=headers
                )
                assert result.status_code == 200, asset
                assert "text/html" not in result.headers.get("content-type", "")
            redirect = await client.get("/", headers=headers, follow_redirects=False)
            location = urlsplit(redirect.headers["location"])
            assert location.scheme == "https"
            assert location.path == prefix + "/app"


async def test_forwarded_prefix_and_legacy_ingress_precedence(app_context):
    app = create_web_app(app_context)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://bsm.test"
    ) as client:
        # HA 2026.12+ sends both headers with the same value; apply prefix once.
        both_same = await client.get(
            "/",
            headers={
                "X-Forwarded-Prefix": "/api/hassio_ingress/token",
                "X-Ingress-Path": "/api/hassio_ingress/token",
                "X-Forwarded-Proto": "https",
            },
            follow_redirects=False,
        )
        assert (
            both_same.headers["location"]
            == "https://bsm.test/api/hassio_ingress/token/app"
        )

        # Standard X-Forwarded-Prefix takes precedence over legacy X-Ingress-Path.
        prefer_standard = await client.get(
            "/",
            headers={
                "X-Forwarded-Prefix": "/standard",
                "X-Ingress-Path": "/legacy",
                "X-Forwarded-Proto": "https",
            },
            follow_redirects=False,
        )
        assert prefer_standard.headers["location"] == "https://bsm.test/standard/app"

        # Empty X-Forwarded-Prefix falls back to legacy X-Ingress-Path.
        empty_standard = await client.get(
            "/",
            headers={
                "X-Forwarded-Prefix": "",
                "X-Ingress-Path": "/legacy",
                "X-Forwarded-Proto": "https",
            },
            follow_redirects=False,
        )
        assert empty_standard.headers["location"] == "https://bsm.test/legacy/app"


async def test_static_cache_policy(app_context, tmp_path, monkeypatch):
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "index-Ab123456.js").write_text("export default 1;")
    (assets / "mutable.css").write_text("body {}")
    themes = tmp_path / "themes"
    themes.mkdir()
    (themes / "custom-Ab123456.css").write_text("body {}")
    await app_context.settings.set("paths.themes", str(themes))
    monkeypatch.setattr(bsm_frontend, "get_static_dir", lambda: str(tmp_path))
    async with AsyncClient(
        transport=ASGITransport(app=create_web_app(app_context)),
        base_url="http://bsm.test",
    ) as client:
        bundle = await client.get("/app/assets/index-Ab123456.js")
        assert bundle.status_code == 200
        assert bundle.headers["cache-control"] == "public, max-age=31536000, immutable"
        mutable = await client.get("/app/assets/mutable.css")
        assert mutable.headers["cache-control"] == "no-cache"
        theme = await client.get("/themes/custom-Ab123456.css")
        assert theme.headers["cache-control"] == "no-cache"
        cached = await client.get(
            "/app/assets/index-Ab123456.js",
            headers={"If-None-Match": bundle.headers["etag"]},
        )
        assert cached.status_code == 304
        assert cached.headers["cache-control"] == bundle.headers["cache-control"]


@pytest.mark.parametrize("header_name", ["X-Forwarded-Prefix", "X-Ingress-Path"])
async def test_reject_invalid_trusted_ingress(app_context, header_name):
    async with AsyncClient(
        transport=ASGITransport(app=create_web_app(app_context)),
        base_url="http://bsm.test",
    ) as client:
        for prefix in (
            "//evil.test",
            "https://evil.test",
            "/../escape",
            "/%2e%2e/escape",
            "/prefix?x=1",
            "/prefix%5cescape",
        ):
            response = await client.get("/app/", headers={header_name: prefix})
            assert response.status_code == 400


@pytest.mark.parametrize("header_name", ["X-Forwarded-Prefix", "X-Ingress-Path"])
async def test_untrusted_headers_do_not_change_urls(app_context, header_name):
    transport = ASGITransport(
        app=create_web_app(app_context), client=("192.0.2.5", 1234)
    )
    async with AsyncClient(transport=transport, base_url="http://bsm.test") as client:
        response = await client.get(
            "/",
            headers={header_name: "/evil", "X-Forwarded-Proto": "https"},
            follow_redirects=False,
        )
        assert response.headers["location"] == "http://bsm.test/app"


@pytest.mark.parametrize("trusted", [True, False])
async def test_setup_https_cookie_policy(app_context, trusted):
    peer = "127.0.0.1" if trusted else "192.0.2.5"
    transport = ASGITransport(app=create_web_app(app_context), client=(peer, 1234))
    async with AsyncClient(transport=transport, base_url="http://bsm.test") as client:
        response = await client.post(
            "/api/v1/setup/create-first-user",
            json={"username": "admin", "password": "secure setup passphrase"},
            headers={
                "X-Ingress-Path": "/ingress/token",
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "203.0.113.5",
                "X-BSM-Auth-Mode": "cookie",
            },
        )
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert ("Secure" in cookie) == trusted
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert ("Path=/ingress/token" if trusted else "Path=/;") in cookie


@pytest.mark.parametrize("header_name", ["X-Forwarded-Prefix", "X-Ingress-Path"])
async def test_login_refresh_logout_proxy_cookie_policy(
    app_context, test_user, header_name
):
    transport = ASGITransport(app=create_web_app(app_context))
    headers = {
        header_name: "/ingress/token",
        "X-Forwarded-Proto": "https",
        "X-BSM-Auth-Mode": "cookie",
    }
    async with AsyncClient(transport=transport, base_url="http://bsm.test") as client:
        login = await client.post(
            "/api/v1/auth/token",
            data={"username": "testuser", "password": "testpassword"},
            headers=headers,
        )
        assert login.status_code == 200
        # Preserve secure ingress cookie path in this direct ASGI test, where the gateway normally strips the prefix.

        token = login.cookies.get("access_token_cookie")
        client.cookies.clear()
        client.cookies.set("access_token_cookie", token)
        headers["X-CSRF-Token"] = login.headers["X-BSM-CSRF-Token"]
        refresh = await client.post("/api/v1/auth/reauth", headers=headers)
        logout = await client.post("/api/v1/auth/logout", headers=headers)
        for response in (login, refresh, logout):
            assert response.status_code == 200
            cookie = response.headers["set-cookie"]
            assert "Secure" in cookie and "Path=/ingress/token" in cookie
            assert response.headers["cache-control"] == "no-store"
        assert "Max-Age=0" in logout.headers["set-cookie"]


@pytest.mark.parametrize("header_name", ["X-Forwarded-Prefix", "X-Ingress-Path"])
async def test_websocket_authentication_behind_ingress(
    websocket_client, app_context, test_user, header_name
):
    import json

    from bedrock_server_manager.web.security.auth import create_access_token

    token = await create_access_token(app_context, {"sub": test_user.username})
    async with websocket_client(
        additional_headers={header_name: "/app", "X-Forwarded-Proto": "https"}
    ) as socket:
        await socket.send(json.dumps({"action": "authenticate", "token": token}))
        result = json.loads(await socket.recv())
        assert result["status"] == "success"
        await socket.send(
            json.dumps({"action": "subscribe", "topic": "server_updates"})
        )
        assert json.loads(await socket.recv())["status"] == "success"


async def test_configured_proxy_network(app_context):
    await app_context.settings.set("web.forwarded_allow_ips", "192.0.2.0/24")
    transport = ASGITransport(
        app=create_web_app(app_context), client=("192.0.2.7", 1234)
    )
    async with AsyncClient(transport=transport, base_url="http://bsm.test") as client:
        response = await client.get(
            "/",
            headers={
                "X-Ingress-Path": "/prefix/",
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "203.0.113.5",
                "X-BSM-Auth-Mode": "cookie",
            },
            follow_redirects=False,
        )
        assert response.headers["location"] == "https://bsm.test/prefix/app"


async def test_registration_links_use_external_https_prefix(
    app_context, test_admin_user
):
    from bedrock_server_manager.web.security.auth import create_access_token

    token = await create_access_token(app_context, {"sub": test_admin_user.username})
    headers = {
        "X-Ingress-Path": "/ingress/token",
        "X-Forwarded-Proto": "https",
        "Authorization": "Bearer " + token,
    }
    async with AsyncClient(
        transport=ASGITransport(app=create_web_app(app_context)),
        base_url="http://bsm.test",
    ) as client:
        response = await client.post(
            "/api/v1/register/generate-token", json={"role": "user"}, headers=headers
        )
        assert response.status_code == 200
        assert response.json()["registration_url"].startswith(
            "https://bsm.test/ingress/token/app/register/"
        )


async def test_cors_policy_comes_from_database(app_context):
    app_context.pre_app_config["web"] = {"cors_origins": ["https://bootstrap.example"]}
    for origins, allowed in (
        (["https://dashboard.example"], "https://dashboard.example"),
        (["*"], "https://any.example"),
        ([], None),
    ):
        await app_context.settings.set("web.cors_origins", origins)
        async with AsyncClient(
            transport=ASGITransport(app=create_web_app(app_context)),
            base_url="http://bsm.test",
        ) as client:
            origin = allowed or "http://localhost:5173"
            response = await client.options(
                "/api/v1/setup/status",
                headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
            )
            assert response.status_code == (200 if allowed else 400)
            expected_acao = "*" if "*" in origins else allowed
            assert response.headers.get("access-control-allow-origin") == expected_acao
            if "*" not in origins:
                legacy = await client.options(
                    "/api/v1/setup/status",
                    headers={
                        "Origin": "https://bootstrap.example",
                        "Access-Control-Request-Method": "GET",
                    },
                )
                assert legacy.status_code == 400


async def test_cors_setting_available_through_admin_api(admin_auth_client):
    response = await admin_auth_client.post(
        "/api/v1/settings/set",
        json={"key": "web.cors_origins", "value": ["https://dashboard.example"]},
    )
    assert response.status_code == 200
    settings = await admin_auth_client.get("/api/v1/settings/get")
    assert settings.json()["settings"]["web"]["cors_origins"] == [
        "https://dashboard.example"
    ]


async def test_security_headers_allow_ingress_and_optional_report_policy(
    unauth_client, app_context
):
    response = await unauth_client.get("/docs")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "Content-Security-Policy" not in response.headers
    assert "X-Frame-Options" not in response.headers
    assert (
        response.headers["Permissions-Policy"]
        == "camera=(), microphone=(), geolocation=()"
    )
    assert "clipboard" not in response.headers["Permissions-Policy"]
    await app_context.settings.set("web.frame_ancestors", "'self' https://home.example")
    await app_context.settings.set(
        "web.csp_report_only", "default-src 'self'; connect-src 'self' wss: https:"
    )
    response = await unauth_client.get(
        "/app/login", headers={"X-Ingress-Path": "/api/v1/hassio_ingress/test"}
    )
    assert response.status_code == 200
    assert (
        response.headers["Content-Security-Policy"]
        == "frame-ancestors 'self' https://home.example"
    )
    assert response.headers["Content-Security-Policy-Report-Only"].startswith(
        "default-src"
    )

    for field in ("web.frame_ancestors", "web.csp_report_only"):
        with pytest.raises(ValidationError):
            await app_context.settings.set(field, "'self'\r\nX-Injected: yes")
