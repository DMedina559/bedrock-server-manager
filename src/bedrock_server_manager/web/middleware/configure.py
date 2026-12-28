"""Compose HTTP middleware in a stable execution order."""

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from ...state.settings import DEFAULT_CORS_ORIGINS
from ..versions import ApiVersionSpec, api_version_headers, strip_api_version
from .auth import add_user_to_request
from .auth_body import AuthBodyLimit
from .ingress import IngressMiddleware, route_path
from .legacy_compat import LegacyApiCompatMiddleware
from .lifecycle import reject_new_mutations
from .setup import setup_check_middleware
from .upload_limit import MultipartUploadLimit

logger = logging.getLogger(__name__)
DEFAULT_ORIGINS = list(DEFAULT_CORS_ORIGINS)


async def registration_privacy(request: Request, call_next):
    """Keep invitation URLs and secret-bearing responses out of caches/referrers."""
    response = await call_next(request)
    if strip_api_version(route_path(request.scope)).startswith(
        ("/api/register/", "/app/register/")
    ):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


class ApiVersionHeadersMiddleware:
    """Attach API version and RFC 9745/8594 deprecation headers on all versioned HTTP responses."""

    def __init__(
        self,
        app: Any,
        *,
        versions: Mapping[str, ApiVersionSpec] | None = None,
    ) -> None:
        self.app = app
        self.versions = versions

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        extra_headers = api_version_headers(route_path(scope), versions=self.versions)
        if not extra_headers:
            await self.app(scope, receive, send)
            return
        encoded = [
            (name.lower().encode("latin-1"), value.encode("latin-1"))
            for name, value in extra_headers.items()
        ]

        async def send_with_version_headers(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                for name, value in encoded:
                    if name not in existing:
                        headers.append((name, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_version_headers)


async def security_headers(request: Request, call_next):
    """Compatible defaults; deployment-specific CSP starts in report-only mode."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if strip_api_version(route_path(request.scope)).startswith(
        ("/api/auth/", "/api/setup/")
    ):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    settings = request.app.state.app_context.settings
    frames = settings.get("web.frame_ancestors")
    report = settings.get("web.csp_report_only")
    if frames:
        response.headers.setdefault(
            "Content-Security-Policy", f"frame-ancestors {frames}"
        )
    if report:
        response.headers.setdefault("Content-Security-Policy-Report-Only", report)
    return response


def normalize_cors_origins(origins: Any) -> list[str]:
    """Normalize configured CORS origins into a list of strings."""
    if isinstance(origins, str):
        return [origins]
    if isinstance(origins, (list, tuple, set, frozenset)):
        return [o for o in origins if isinstance(o, str)]
    return []


def configure_middleware(
    app: FastAPI,
    origins: Any,
    trusted_proxies: str = "127.0.0.1",
    *,
    api_versions: Mapping[str, ApiVersionSpec] | None = None,
) -> None:
    """Register ingress, CORS, identity, setup, and shutdown admission layers."""
    app.middleware("http")(reject_new_mutations)
    allowed_origins = normalize_cors_origins(origins)

    # Wildcard CORS ("*") must never be combined with allow_credentials=True,
    # otherwise any cross-origin page can read credentialed responses and CSRF tokens.
    allow_all_origins = "*" in allowed_origins
    if allow_all_origins:
        logger.warning(
            "Wildcard CORS origin '*' configured; disabling allow_credentials for safety."
        )
    else:
        allowed_origins = [o for o in allowed_origins if o.lower() != "null"]

    logger.debug("CORS Allowed Origins: %s", allowed_origins)

    app.middleware("http")(setup_check_middleware)
    app.middleware("http")(add_user_to_request)

    app.middleware("http")(registration_privacy)
    app.middleware("http")(security_headers)

    app.add_middleware(MultipartUploadLimit)
    app.add_middleware(AuthBodyLimit)
    # Wrap outer body/upload limits so 413/400 responses still carry API version headers,
    # while staying inside CORS (expose_headers) and Ingress (root_path stripping).
    app.add_middleware(ApiVersionHeadersMiddleware, versions=api_versions)
    # Transitional 4.2.x compatibility layer: normalizes unversioned HTTP/WebSocket
    # paths to v1 before version headers, body/upload limits, auth, and routing.
    app.add_middleware(
        LegacyApiCompatMiddleware,
        versions=api_versions,
        legacy_alias_resolver=lambda: getattr(
            app.state, "legacy_plugin_router_aliases", {}
        ),
    )

    # Add CORS Middleware
    cors_kwargs: dict[str, Any] = {
        "allow_credentials": not allow_all_origins,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
        "expose_headers": [
            "X-BSM-Policy-Revision",
            "X-BSM-CSRF-Token",
            "X-BSM-Session-Invalid",
            "X-BSM-Recent-Auth",
            "X-BSM-MFA",
            "X-BSM-MFA-Enrollment",
            "X-BSM-API-Version",
            "Deprecation",
            "Sunset",
            "Link",
        ],
    }

    if allow_all_origins:
        cors_kwargs["allow_origins"] = ["*"]
    else:
        cors_kwargs["allow_origins"] = allowed_origins

    app.add_middleware(CORSMiddleware, **cors_kwargs)

    # Add ASGI middleware for Ingress support (executes first)
    app.add_middleware(IngressMiddleware, trusted_proxies=trusted_proxies)
