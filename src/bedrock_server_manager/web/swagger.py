"""An explicit bearer-only Swagger session, isolated from browser cookies."""

import json
from collections.abc import Mapping
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse

from .versions import ApiVersionSpec, get_api_versions, resolve_latest_api_version

_ASSETS = Path(__file__).with_name("assets")
_SWAGGER_PRESENTATION = (
    "<style>"
    + (_ASSETS / "swagger-access.css").read_text(encoding="utf-8")
    + "</style><script>"
    + (_ASSETS / "swagger-access.js").read_text(encoding="utf-8")
    + "</script>"
)


_SWAGGER_JS_URL = (
    "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14/swagger-ui-bundle.js"
)
_SWAGGER_JS_SRI = (
    "sha384-wmyclcVGX/WhUkdkATwhaK1X1JtiNrr2EoYJ+diV3vj4v6OC5yCeSu+yW13SYJep"
)
_SWAGGER_CSS_URL = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14/swagger-ui.css"
_SWAGGER_CSS_SRI = (
    "sha384-wxLW6kwyHktdDGr6Pv1zgm/VGJh99lfUbzSn6HNHBENZlCN7W602k9VkGdxuFvPn"
)


def configure_swagger(
    app: FastAPI,
    *,
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> None:
    presentation = _SWAGGER_PRESENTATION

    @app.get("/docs", include_in_schema=False)
    async def swagger(request: Request) -> HTMLResponse:
        prefix = request.scope.get("root_path", "").rstrip("/")
        registry = (
            versions
            if versions is not None
            else (getattr(app.state, "api_versions", None) or get_api_versions())
        )
        latest_version = resolve_latest_api_version(registry)
        latest_spec = registry[latest_version]
        version_options = [
            {
                "version": spec.version,
                "status": spec.status,
                "url": f"{prefix}{spec.openapi_url}",
                "sunset": spec.sunset,
            }
            for spec in registry.values()
        ]
        response = get_swagger_ui_html(
            openapi_url=f"{prefix}{latest_spec.openapi_url}",
            title=f"{app.title} - Swagger UI",
            swagger_js_url=_SWAGGER_JS_URL,
            swagger_css_url=_SWAGGER_CSS_URL,
            swagger_ui_parameters={
                **(app.swagger_ui_parameters or {}),
                "persistAuthorization": False,
                "withCredentials": False,
                "showExtensions": True,
            },
        )
        # FastAPI serializes parameters as JSON. Inject an actual JS function,
        # and wrap fetch before Swagger loads so token and operation requests
        # have the same verified browser transport policy.
        versions_json = json.dumps(version_options).replace("<", "\\u003c")
        latest_json = json.dumps(latest_spec.version).replace("<", "\\u003c")
        transport = f"""<script>
window.__BSM_API_VERSIONS__ = {versions_json};
window.__BSM_LATEST_API_VERSION__ = {latest_json};
const swaggerFetch = window.fetch.bind(window);
window.fetch = (input, init = {{}}) => swaggerFetch(input, {{...init, credentials: 'omit'}});
</script>"""
        body = bytes(response.body).decode()
        body = body.replace(
            f'href="{_SWAGGER_CSS_URL}"',
            f'href="{_SWAGGER_CSS_URL}" integrity="{_SWAGGER_CSS_SRI}" crossorigin="anonymous"',
            1,
        )
        body = body.replace(
            f'src="{_SWAGGER_JS_URL}"',
            f'src="{_SWAGGER_JS_URL}" integrity="{_SWAGGER_JS_SRI}" crossorigin="anonymous"',
            1,
        )
        body = body.replace(
            "<script src=", presentation + transport + "\n<script src=", 1
        )
        body = body.replace(
            "const ui = SwaggerUIBundle({",
            'const ui = SwaggerUIBundle({\nplugins: [SwaggerAccessPlugin],\nrequestInterceptor: request => { request.credentials = "omit";\nif (new URL(request.url).pathname.endsWith("/auth/token")) {\n  request.headers = {...request.headers, "X-BSM-Auth-Mode": "bearer"};\n  const code = ui.getSystem().fn.consumeAuthenticatorCode?.();\n  if (code) { const form = new URLSearchParams(request.body); form.set("otp", code); request.body = form.toString(); }\n}\nreturn request; },',
        )
        # Resolve relative OAuth token URLs against the trusted ingress prefix,
        # rather than /docs or a deep page URL.
        base = json.dumps(f"{prefix}/").replace("<", "\\u003c")
        body = body.replace(
            "requestInterceptor: request => {",
            f"requestInterceptor: request => {{ request.url = new URL(request.url, window.location.origin + {base}).href;",
        )
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})
