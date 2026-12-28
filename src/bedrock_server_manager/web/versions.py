"""HTTP API version registry, path normalization, and deprecation metadata."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ..plugins.sdk.version import PLUGIN_API_VERSION, PLUGIN_EXT_API_PREFIX

API_ROOT_PREFIX = "/api"
LATEST_API_VERSION = "v1"

ApiVersionStatus = Literal["current", "supported", "deprecated"]

_API_VERSION_NAME_RE = re.compile(r"^v([1-9]\d*)$")
_VERSION_SEGMENT_RE = re.compile(r"^/api/(v\d+)(/.*)?$")
_RFC9745_DEPRECATION_RE = re.compile(r"^@\d+$")


class ApiVersionInfo(BaseModel):
    """Public metadata for one HTTP API version."""

    model_config = ConfigDict(extra="forbid")

    status: ApiVersionStatus
    prefix: str
    openapi: str
    websocket: str
    plugin_ext_prefix: str
    sunset: str | None = None
    deprecation_message: str | None = None


class ApiVersionsResponse(BaseModel):
    """Unversioned discovery payload describing supported HTTP and Plugin API versions."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    latest: str
    supported: list[str]
    versions: dict[str, ApiVersionInfo]
    plugin_api_version: str = PLUGIN_API_VERSION
    app_version: str


@dataclass(frozen=True)
class ApiVersionSpec:
    """Declarative specification of a mounted HTTP API version."""

    version: str
    status: ApiVersionStatus
    prefix: str
    openapi_url: str
    websocket_url: str
    plugin_ext_prefix: str
    routers: tuple[APIRouter, ...] = ()
    mount_plugin_extensions: bool = True
    deprecation_header: str | None = None
    sunset: str | None = None
    deprecation_message: str | None = None

    def __post_init__(self) -> None:
        if _API_VERSION_NAME_RE.match(self.version) is None:
            raise ValueError(
                f"Invalid API version name '{self.version}'; expected 'v1', 'v2', etc."
            )
        expected_prefix = f"{API_ROOT_PREFIX}/{self.version}"
        if self.prefix != expected_prefix:
            raise ValueError(
                f"API version '{self.version}' prefix must be '{expected_prefix}', got '{self.prefix}'."
            )
        if self.deprecation_header is not None and (
            _RFC9745_DEPRECATION_RE.match(self.deprecation_header) is None
        ):
            raise ValueError(
                f"API version '{self.version}' deprecation_header must use RFC 9745 "
                f"structured date syntax ('@<unix-timestamp>'), got '{self.deprecation_header}'."
            )
        if self.status == "deprecated" and self.deprecation_header is None:
            raise ValueError(
                f"Deprecated API version '{self.version}' must specify an RFC 9745 "
                "deprecation_header ('@<unix-timestamp>')."
            )

    def to_info(self) -> ApiVersionInfo:
        """Convert this registry entry into its public discovery representation."""
        return ApiVersionInfo(
            status=self.status,
            prefix=self.prefix,
            openapi=self.openapi_url,
            websocket=self.websocket_url,
            plugin_ext_prefix=self.plugin_ext_prefix,
            sunset=self.sunset,
            deprecation_message=self.deprecation_message,
        )


def get_api_versions() -> dict[str, ApiVersionSpec]:
    """Return the ordered mapping of supported HTTP API version specifications."""
    from . import routers

    return {
        "v1": ApiVersionSpec(
            version="v1",
            status="current",
            prefix="/api/v1",
            openapi_url="/api/v1/openapi.json",
            websocket_url="/api/v1/ws",
            plugin_ext_prefix=PLUGIN_EXT_API_PREFIX,
            routers=tuple(routers.v1_routers),
        ),
    }


def resolve_latest_api_version(
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> str:
    """Resolve the active current/latest API version name from ``versions``."""
    registry = versions if versions is not None else get_api_versions()
    if not registry:
        return LATEST_API_VERSION

    def _version_num(name: str) -> int:
        match = _API_VERSION_NAME_RE.match(name)
        return int(match.group(1)) if match else 0

    current_versions = [
        name for name, spec in registry.items() if spec.status == "current"
    ]
    if current_versions:
        return max(current_versions, key=_version_num)
    return max(registry.keys(), key=_version_num)


def get_api_version(
    version: str,
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> ApiVersionSpec:
    """Return the specification for ``version`` or raise ``ValueError``."""
    registry = versions if versions is not None else get_api_versions()
    spec = registry.get(version)
    if spec is None:
        supported = ", ".join(registry)
        raise ValueError(
            f"Unsupported API version '{version}'. Supported versions: {supported}"
        )
    return spec


def get_plugin_ext_prefixes(
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> tuple[str, ...]:
    """Return the ordered HTTP mount bases for plugin extensions across active API versions."""
    registry = versions if versions is not None else get_api_versions()
    prefixes: list[str] = []
    for spec in registry.values():
        if not spec.mount_plugin_extensions:
            continue
        cleaned = spec.plugin_ext_prefix.rstrip("/")
        if cleaned and cleaned not in prefixes:
            prefixes.append(cleaned)
    return tuple(prefixes) if prefixes else (PLUGIN_EXT_API_PREFIX,)


def get_primary_plugin_ext_prefix(
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> str:
    """Return the primary (latest version) HTTP mount base for plugin extensions."""
    registry = versions if versions is not None else get_api_versions()
    latest = registry.get(resolve_latest_api_version(registry))
    if latest is not None and latest.mount_plugin_extensions:
        return latest.plugin_ext_prefix.rstrip("/")
    prefixes = get_plugin_ext_prefixes(registry)
    return prefixes[-1]


def build_version_router(spec: ApiVersionSpec) -> APIRouter:
    """Compose a thin versioned router mounting all routers belonging to ``spec``."""
    version_router = APIRouter(prefix=spec.prefix)
    for child in spec.routers:
        version_router.include_router(child)
    return version_router


def extract_api_version(path: str) -> str | None:
    """Extract the leading API version segment (e.g. ``"v1"``) from ``path``."""
    match = _VERSION_SEGMENT_RE.match(path)
    if match is None:
        return None
    return match.group(1)


def strip_api_version(path: str) -> str:
    """Normalize a versioned ``/api/vN/...`` path to its version-agnostic ``/api/...`` form.

    Non-versioned paths are returned unchanged. This allows security, upload-limit,
    and lifecycle middleware to apply consistent rules across ``v1`` and future
    API versions.
    """
    match = _VERSION_SEGMENT_RE.match(path)
    if match is None:
        return path
    remainder = match.group(2) or ""
    return f"/api{remainder}"


def api_version_headers(
    path: str,
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> dict[str, str]:
    """Build version and RFC 9745/8594 deprecation headers for ``path``."""
    version = extract_api_version(path)
    if version is None:
        return {}
    registry = versions if versions is not None else get_api_versions()
    spec = registry.get(version)
    if spec is None:
        return {}
    headers: dict[str, str] = {"X-BSM-API-Version": spec.version}
    if spec.status == "deprecated" or spec.deprecation_header is not None:
        if spec.deprecation_header is not None:
            headers["Deprecation"] = spec.deprecation_header
        if spec.sunset:
            headers["Sunset"] = spec.sunset
        latest = registry.get(resolve_latest_api_version(registry))
        if latest is not None and latest.version != spec.version:
            headers["Link"] = f'<{latest.openapi_url}>; rel="successor-version"'
    return headers


__all__ = [
    "API_ROOT_PREFIX",
    "ApiVersionInfo",
    "ApiVersionSpec",
    "ApiVersionStatus",
    "ApiVersionsResponse",
    "LATEST_API_VERSION",
    "api_version_headers",
    "build_version_router",
    "extract_api_version",
    "get_api_version",
    "get_api_versions",
    "get_plugin_ext_prefixes",
    "get_primary_plugin_ext_prefix",
    "resolve_latest_api_version",
    "strip_api_version",
]
