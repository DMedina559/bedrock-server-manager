"""Generate access descriptions and per-version OpenAPI schemas from route declarations."""

from collections.abc import Mapping
from typing import Any, cast

from fastapi import FastAPI, routing
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from ..deps.auth import (
    get_current_user,
    require_permissions,
)
from ..versions import (
    LATEST_API_VERSION,
    ApiVersionSpec,
    get_api_version,
    get_api_versions,
    resolve_latest_api_version,
)
from .access_policy import ROLE_GRANTS, AccessPolicy
from .authorization import NON_DELEGATABLE, STEP_UP_PERMISSIONS

_DISCOVERY_PATHS = frozenset({"/api/versions"})


def describe_access(
    classification: str,
    *,
    authentication: str = "required",
    additional_checks=(),
    allowed_roles=None,
    credential_alternatives=(),
):
    """Explicitly describe public or contextual policies alongside enforcement."""

    def decorate(endpoint):
        endpoint.__bsm_access__ = {
            "classification": classification,
            "authentication": authentication,
            "additional_checks": list(additional_checks),
            "credential_alternatives": [
                {
                    **item,
                    "permissions": [str(p) for p in item.get("permissions", ())],
                }
                for item in credential_alternatives
            ],
        }
        if allowed_roles is not None:
            endpoint.__bsm_access__["allowed_roles"] = list(allowed_roles)
        return endpoint

    return decorate


def dependency_tree(dependant):
    yield dependant
    for child in dependant.dependencies:
        yield from dependency_tree(child)


def api_routes(app):
    # FastAPI 0.162 retains included routers as contexts; earlier releases
    # flatten them into APIRoutes. Use effective dependencies in both cases.
    iterator = getattr(routing, "iter_route_contexts", None)
    if iterator is None:
        yield from (route for route in app.routes if isinstance(route, APIRoute))
    else:
        yield from (
            context
            for context in iterator(app.routes)
            if isinstance(context.original_route, APIRoute)
        )


def _route_belongs_to_version(route: object, version_prefix: str) -> bool:
    """Return True if ``route`` should appear in the OpenAPI schema for ``version_prefix``."""
    path_format = getattr(route, "path_format", None)
    if not isinstance(path_format, str):
        return False
    return (
        path_format == version_prefix
        or path_format.startswith(version_prefix + "/")
        or path_format in _DISCOVERY_PATHS
    )


def access_for(route: APIRoute, policy: AccessPolicy) -> dict:
    nodes = list(dependency_tree(route.dependant))
    calls = [node.call for node in nodes]
    required = sorted(
        {
            str(scope)
            for node in nodes
            if node.call is require_permissions
            for scope in (
                getattr(node, "security_scopes", None)
                or (
                    list(getattr(node, "parent_oauth_scopes", None) or [])
                    + list(getattr(node, "own_oauth_scopes", None) or [])
                )
            )
        }
    )
    classification = "unknown"
    roles = []
    authentication = "unknown"
    if require_permissions in calls:
        classification, authentication = "permission", "required"
        roles = [role for role in ROLE_GRANTS if set(required) <= policy.resolve(role)]
    elif get_current_user in calls:
        classification, authentication = "authenticated", "required"
        roles = list(ROLE_GRANTS)
    metadata: dict = {
        "version": 1,
        "classification": classification,
        "authentication": authentication,
        "required_permissions": required,
        "allowed_roles": roles,
        "additional_checks": [],
    }
    metadata.update(getattr(route.endpoint, "__bsm_access__", {}))
    metadata["additional_checks"] = list(metadata["additional_checks"])
    if (
        set(required) & STEP_UP_PERMISSIONS
        and (route.methods or set()) - {"GET", "HEAD", "OPTIONS"}
        and not getattr(route.endpoint, "__bsm_read_only_preview__", False)
    ):
        metadata["additional_checks"].append("recent-interactive-verification")
    metadata["integration_tokens"] = (
        "supported"
        if (require_permissions in calls and not (set(required) & NON_DELEGATABLE))
        or getattr(route.endpoint, "__bsm_token_policy__", False)
        or any(
            "IntegrationToken" in item.get("schemes", ())
            for item in metadata.get("credential_alternatives", ())
        )
        else "unsupported"
    )
    metadata["resource_scope"] = (
        "server"
        if "server_name" in route.param_convertors
        else (
            "collection"
            if getattr(route.endpoint, "__bsm_server_collection__", False)
            else "global"
        )
    )
    return metadata


def invalidate_openapi_schemas(app: FastAPI) -> None:
    """Clear cached OpenAPI documents across all mounted API versions."""
    app.openapi_schema = None
    app.state._openapi_latest_schema_ref = None
    schemas = getattr(app.state, "openapi_schemas", None)
    if isinstance(schemas, dict):
        schemas.clear()


def build_version_openapi(
    app: FastAPI,
    policy: AccessPolicy,
    version: str | None = LATEST_API_VERSION,
    *,
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> dict:
    """Build and cache the OpenAPI document for a specific API version (or all routes if ``version`` is ``None``)."""
    registry = (
        versions
        if versions is not None
        else (getattr(app.state, "api_versions", None) or get_api_versions())
    )
    latest_version = resolve_latest_api_version(registry)
    spec = get_api_version(version, versions=registry) if version is not None else None
    cache_key = spec.version if spec is not None else "__all__"
    cache = getattr(app.state, "openapi_schemas", None)
    if not isinstance(cache, dict):
        cache = {}
        app.state.openapi_schemas = cache
    cached = cache.get(cache_key)
    if isinstance(cached, dict):
        return cached

    version_routes = [
        route
        for route in api_routes(app)
        if spec is None or _route_belongs_to_version(route, spec.prefix)
    ]
    document = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=version_routes,
        tags=app.openapi_tags,
        servers=app.servers,
        openapi_version=app.openapi_version,
    )
    if spec is not None:
        document.setdefault("info", {})["x-bsm-api-version"] = spec.version
    for route in api_routes(app):
        if not route.include_in_schema:
            continue
        if spec is not None and not _route_belongs_to_version(route, spec.prefix):
            continue
        metadata = access_for(route, policy)
        for method in sorted(route.methods):
            operation = document["paths"][route.path_format][method.lower()]
            operation["x-bsm-access"] = metadata
            alternatives = metadata.get("credential_alternatives", [])
            if alternatives:
                operation["security"] = [
                    {
                        scheme: (
                            alternative["permissions"]
                            if scheme == "OAuth2PasswordBearer"
                            else []
                        )
                    }
                    for alternative in alternatives
                    for scheme in alternative["schemes"]
                ]
            # Cookie credentials authorize the same capabilities, but API keys
            # cannot carry OAuth scopes. Preserve all alternative schemes.
            if metadata["integration_tokens"] == "unsupported":
                operation["security"] = [
                    alternative
                    for alternative in operation.get("security", [])
                    if "IntegrationToken" not in alternative
                ]
            for alternative in operation.get("security", []):
                if "IntegrationToken" in alternative:
                    alternative["IntegrationToken"] = []
                if "APIKeyCookie" in alternative:
                    alternative["APIKeyCookie"] = []
    schemes = document.get("components", {}).get("securitySchemes", {})
    if "OAuth2PasswordBearer" in schemes:
        password_flow = schemes["OAuth2PasswordBearer"]["flows"]["password"]
        password_flow["scopes"] = policy.descriptions
        if spec is not None:
            password_flow["tokenUrl"] = f"{spec.prefix.lstrip('/')}/auth/token"
    cache[cache_key] = document
    if spec is None or spec.version == latest_version:
        app.openapi_schema = document
        app.state._openapi_latest_schema_ref = document
    return cast(dict[str, Any], document)


def configure_access_schema(
    app: FastAPI,
    policy: AccessPolicy,
    *,
    versioned: bool = False,
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> None:
    """Attach per-version OpenAPI generation and default ``app.openapi()`` to ``app``."""
    registry = (
        versions
        if versions is not None
        else (getattr(app.state, "api_versions", None) or get_api_versions())
    )
    latest_version = resolve_latest_api_version(registry)
    app.state.openapi_schemas = {}
    app.state._openapi_latest_schema_ref = None

    def schema(version: str | None = latest_version if versioned else None):
        target = version if versioned else None
        # Only clear per-version caches if app.openapi_schema was previously populated
        # and then explicitly invalidated (set back to None) by a caller.
        if (
            app.openapi_schema is None
            and getattr(app.state, "_openapi_latest_schema_ref", None) is not None
        ):
            app.state._openapi_latest_schema_ref = None
            schemas = getattr(app.state, "openapi_schemas", None)
            if isinstance(schemas, dict):
                schemas.clear()
        elif app.openapi_schema is not None and (
            target is None or target == latest_version
        ):
            return app.openapi_schema
        return build_version_openapi(app, policy, version=target, versions=registry)

    app.state.get_version_openapi = schema
    setattr(app, "openapi", lambda: schema(latest_version if versioned else None))


def validate_core_access(app: FastAPI, policy: AccessPolicy) -> None:
    """Reject unknown core scopes and missing classifications during construction."""
    from ..openapi_tags import OPENAPI_TAGS
    from ..router_validation import validate_route_contract

    validate_route_contract(app)
    tags = {item["name"] for item in OPENAPI_TAGS}
    for route in api_routes(app):
        if not route.include_in_schema:
            continue
        if not route.tags or not set(route.tags) <= tags:
            raise ValueError(
                f"Core operation has undeclared tags: {route.operation_id}"
            )
        metadata = access_for(route, policy)
        policy.validate(metadata["required_permissions"])
        for alternative in metadata.get("credential_alternatives", []):
            policy.validate(alternative["permissions"])
        if metadata["classification"] == "unknown":
            raise ValueError(
                f"Core operation lacks access policy: {route.operation_id}"
            )
