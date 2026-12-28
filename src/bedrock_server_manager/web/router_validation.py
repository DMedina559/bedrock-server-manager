"""Validate the effective route contract before publishing plugin routes."""

import re

from fastapi import FastAPI

from .versions import extract_api_version


def validate_route_contract(app):
    """Reject duplicate HTTP bindings globally and duplicate operationIds per API version."""
    from .security.access_metadata import api_routes

    identifiers_by_scope: dict[str | None, set[str]] = {}
    bindings = set()
    for route in api_routes(app):
        for method in route.methods:
            binding = (method, re.sub(r"\(\?P<[^>]+>", "(", route.path_regex.pattern))
            if binding in bindings:
                raise ValueError(f"Duplicate HTTP route: {method} {route.path}")
            bindings.add(binding)
        if not route.include_in_schema:
            continue
        scope = extract_api_version(route.path_format)
        identifiers = identifiers_by_scope.setdefault(scope, set())
        identifier = route.operation_id or route.unique_id
        if not identifier or identifier in identifiers:
            raise ValueError(f"Missing or duplicate operationId: {identifier}")
        identifiers.add(identifier)


def validate_plugin_routes(base_routes, routers, policy=None):
    """Validate plugin routers against base routes and the active access policy."""
    from .security.access_metadata import access_for, api_routes

    candidate = FastAPI()
    candidate.router.routes[:] = list(base_routes)
    for item in routers:
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
            prefix, router = item
            candidate.include_router(router, prefix=prefix)
        else:
            candidate.include_router(item)
    validate_route_contract(candidate)
    if policy is not None:
        for route in api_routes(candidate):
            metadata = access_for(route, policy)
            policy.validate(metadata["required_permissions"])
            for alternative in metadata.get("credential_alternatives", []):
                policy.validate(alternative["permissions"])
