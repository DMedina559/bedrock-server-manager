"""Transitional 4.2.x ASGI compatibility layer mapping unversioned requests to HTTP API v1.

This module is intentionally isolated so the transitional compatibility layer
can be removed cleanly in a future release without touching core routers,
OpenAPI generation, or security middleware.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote

from starlette.responses import JSONResponse

from ...models.common import APIErrorResponse, ErrorEnvelope
from ..versions import ApiVersionSpec, get_api_versions
from .ingress import route_path

LEGACY_TARGET_VERSION: str = "v1"
LEGACY_API_DEPRECATION_HEADER: str = "@1767225600"
LEGACY_API_SUNSET: str | None = None

_UNVERSIONED_EXEMPT_PATHS = frozenset({"/api/versions", "/api/health"})
_EXPLICIT_VERSION_RE = re.compile(r"^/api/(v\d+)(?:/(.*))?$")
_HISTORICAL_PREFIXES: tuple[str, ...] = ("/auth", "/audit-log")


@dataclass(frozen=True)
class LegacyRewriteResult:
    """Outcome of classifying an incoming application path for legacy compatibility."""

    action: Literal["pass", "rewrite", "unsupported_version"]
    rewritten_path: str | None = None
    old_prefix: str | None = None
    new_prefix: str | None = None
    requested_version: str | None = None


def resolve_legacy_rewrite(
    app_path: str,
    *,
    versions: Mapping[str, ApiVersionSpec],
    legacy_plugin_aliases: Mapping[str, str] | None = None,
) -> LegacyRewriteResult:
    """Classify ``app_path`` as pass-through, implicit-v1 rewrite, or unsupported version.

    Unspecified API versions always default to ``v1`` (never ``latest``).
    Explicitly specified unsupported versions (such as ``/api/v2/...`` when only
    ``v1`` is mounted) never fall back to ``v1``.
    """
    explicit = _EXPLICIT_VERSION_RE.match(app_path)
    if explicit is not None:
        version = explicit.group(1)
        if version in versions:
            return LegacyRewriteResult(action="pass")
        return LegacyRewriteResult(
            action="unsupported_version", requested_version=version
        )

    if LEGACY_TARGET_VERSION not in versions:
        return LegacyRewriteResult(action="pass")

    if app_path in _UNVERSIONED_EXEMPT_PATHS:
        return LegacyRewriteResult(action="pass")

    # 1. Check registered legacy plugin router aliases (longest prefix first)
    #    before generic /api/* -> /api/v1/* rewriting.
    if legacy_plugin_aliases:
        for legacy_prefix in sorted(
            legacy_plugin_aliases.keys(), key=len, reverse=True
        ):
            clean_old = legacy_prefix.rstrip("/")
            if not clean_old:
                continue
            if app_path == clean_old or app_path.startswith(clean_old + "/"):
                target_prefix = legacy_plugin_aliases[legacy_prefix].rstrip("/")
                remainder = app_path[len(clean_old) :]  # noqa: E203
                return LegacyRewriteResult(
                    action="rewrite",
                    rewritten_path=f"{target_prefix}{remainder}",
                    old_prefix=clean_old,
                    new_prefix=target_prefix,
                )

    # 2. Legacy /api/* paths (including /api/openapi.json -> /api/v1/openapi.json).
    if app_path.startswith("/api/"):
        remainder = app_path[len("/api/") :]  # noqa: E203
        return LegacyRewriteResult(
            action="rewrite",
            rewritten_path=f"/api/{LEGACY_TARGET_VERSION}/{remainder}",
            old_prefix="/api/",
            new_prefix=f"/api/{LEGACY_TARGET_VERSION}/",
        )

    # 3. Historical /ws WebSocket endpoint.
    if app_path == "/ws" or app_path == "/ws/":
        return LegacyRewriteResult(
            action="rewrite",
            rewritten_path=f"/api/{LEGACY_TARGET_VERSION}/ws",
            old_prefix=app_path,
            new_prefix=f"/api/{LEGACY_TARGET_VERSION}/ws",
        )

    # 4. Historical non-/api/ prefixes (/auth/* and /audit-log/*).
    for prefix in _HISTORICAL_PREFIXES:
        if app_path == prefix or app_path.startswith(prefix + "/"):
            remainder = app_path[len(prefix) :]  # noqa: E203
            target = f"/api/{LEGACY_TARGET_VERSION}{prefix}"
            return LegacyRewriteResult(
                action="rewrite",
                rewritten_path=f"{target}{remainder}",
                old_prefix=prefix,
                new_prefix=target,
            )

    return LegacyRewriteResult(action="pass")


def _rewrite_scope(
    scope: dict[str, Any],
    result: LegacyRewriteResult,
) -> tuple[dict[str, Any], str]:
    """Return a copied ASGI scope with ``path``/``raw_path`` rewritten to canonical v1."""
    assert result.rewritten_path is not None
    assert result.old_prefix is not None
    assert result.new_prefix is not None

    root_path = scope.get("root_path", "").rstrip("/")
    new_scope = dict(scope)
    new_scope["path"] = f"{root_path}{result.rewritten_path}"
    new_scope["bsm.legacy_api_alias"] = True
    new_scope["bsm.legacy_original_path"] = route_path(scope)

    raw_path = scope.get("raw_path")
    if isinstance(raw_path, bytes):
        encoded_root = (
            quote(root_path, safe="/-._~!$&'()*+,;=:@").encode("ascii")
            if root_path
            else b""
        )
        raw_app = (
            raw_path[len(encoded_root) :]  # noqa: E203
            if encoded_root and raw_path.startswith(encoded_root)
            else raw_path
        )
        old_bytes = result.old_prefix.encode("ascii")
        new_bytes = result.new_prefix.encode("ascii")
        if raw_app.startswith(old_bytes):
            new_raw_app = new_bytes + raw_app[len(old_bytes) :]  # noqa: E203
            new_scope["raw_path"] = (
                (encoded_root + new_raw_app)
                if encoded_root and raw_path.startswith(encoded_root)
                else new_raw_app
            )
        else:
            new_scope["raw_path"] = quote(
                new_scope["path"], safe="/-._~!$&'()*+,;=:@"
            ).encode("ascii")

    successor_url = quote(
        f"{root_path}{result.rewritten_path}", safe="/-._~!$&'()*+,;=:@"
    )
    return new_scope, successor_url


class LegacyApiCompatMiddleware:
    """ASGI middleware normalizing legacy unversioned HTTP/WebSocket paths to v1.

    Must be registered inside ``IngressMiddleware`` and ``CORSMiddleware`` and
    outside ``ApiVersionHeadersMiddleware``, body/upload limits, authentication,
    and routing so legacy and versioned traffic share identical security checks.
    """

    def __init__(
        self,
        app: Any,
        *,
        versions: Mapping[str, ApiVersionSpec] | None = None,
        legacy_alias_resolver: Callable[[], Mapping[str, str]] | None = None,
    ) -> None:
        self.app = app
        self.versions = versions
        self.legacy_alias_resolver = legacy_alias_resolver

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        registry = self.versions if self.versions is not None else get_api_versions()
        plugin_aliases = (
            self.legacy_alias_resolver() if self.legacy_alias_resolver else None
        )
        app_path = route_path(scope)
        result = resolve_legacy_rewrite(
            app_path,
            versions=registry,
            legacy_plugin_aliases=plugin_aliases,
        )

        if result.action == "pass":
            await self.app(scope, receive, send)
            return

        if result.action == "unsupported_version":
            if scope_type == "http":
                supported = ", ".join(registry.keys())
                envelope = ErrorEnvelope(
                    error=APIErrorResponse(
                        code="not_found",
                        message=(
                            f"API version '{result.requested_version}' is not supported. "
                            f"Supported versions: {supported}. See /api/versions."
                        ),
                        details={
                            "reason": "unsupported_api_version",
                            "requested_version": result.requested_version,
                            "supported_versions": list(registry.keys()),
                        },
                    )
                )
                response = JSONResponse(
                    envelope.model_dump(mode="json"), status_code=404
                )
                await response(scope, receive, send)
                return
            # For unsupported WebSocket versions (e.g. /api/v2/ws), pass through
            # untouched so Starlette rejects the upgrade with a standard 404.
            await self.app(scope, receive, send)
            return

        rewritten_scope, successor_url = _rewrite_scope(scope, result)
        if scope_type == "websocket":
            await self.app(rewritten_scope, receive, send)
            return

        legacy_headers: list[tuple[bytes, bytes]] = [
            (b"x-bsm-api-version", LEGACY_TARGET_VERSION.encode("latin-1")),
            (b"deprecation", LEGACY_API_DEPRECATION_HEADER.encode("latin-1")),
            (
                b"link",
                f'<{successor_url}>; rel="successor-version"'.encode("latin-1"),
            ),
        ]
        if LEGACY_API_SUNSET:
            legacy_headers.append((b"sunset", LEGACY_API_SUNSET.encode("latin-1")))

        async def send_with_legacy_headers(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                for name, value in legacy_headers:
                    if name not in existing:
                        headers.append((name, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(rewritten_scope, receive, send_with_legacy_headers)


__all__ = [
    "LEGACY_API_DEPRECATION_HEADER",
    "LEGACY_API_SUNSET",
    "LEGACY_TARGET_VERSION",
    "LegacyApiCompatMiddleware",
    "LegacyRewriteResult",
    "resolve_legacy_rewrite",
]
