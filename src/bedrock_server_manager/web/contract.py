"""Export and compare the core HTTP contract without starting application services.

Clients use this module from the backend checkout they are targeting. Contract
exports omit installed plugins and normalize only release metadata and Python's
standard HTTP 422 reason phrase. Runtime OpenAPI retains the installed version.
"""

from __future__ import annotations

import argparse
import copy
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from ..context import AppContext
from .app import create_web_app
from .versions import LATEST_API_VERSION, get_api_version, get_api_versions

HTTP_METHODS = frozenset(
    {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
)


def normalize_contract(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a stable copy while preserving all API structure and custom text."""
    result = copy.deepcopy(schema)
    result.setdefault("info", {})["version"] = "contract"
    for item in result.get("paths", {}).values():
        for method, operation in item.items():
            if method not in HTTP_METHODS:
                continue
            response = operation.get("responses", {}).get("422", {})
            if response.get("description") in {
                "Unprocessable Entity",
                "Unprocessable Content",
            }:
                response["description"] = "Unprocessable Entity"
    return result


_CONTRACT_CACHE: dict[str, tuple[tuple[object, ...], dict[str, Any]]] = {}


def export_contract(version: str = LATEST_API_VERSION) -> dict[str, Any]:
    """Build registered core routers for ``version`` with no database, plugins, or lifespan."""
    from . import routers

    spec = get_api_version(version)
    versions = get_api_versions()
    signature: tuple[object, ...] = (
        spec.version,
        tuple(routers.root_routers),
        tuple((name, item.prefix, item.routers) for name, item in versions.items()),
    )
    cached = _CONTRACT_CACHE.get(spec.version)
    if cached is not None and cached[0] == signature:
        return copy.deepcopy(cached[1])
    with tempfile.TemporaryDirectory(prefix="bsm-contract-") as directory:
        context = SimpleNamespace(
            settings={"paths.themes": directory},
            plugin_manager=SimpleNamespace(bind_web_app=lambda _app, **_kwargs: None),
        )
        app = create_web_app(cast(AppContext, context))
        schema = normalize_contract(app.state.get_version_openapi(spec.version))
    operation_ids: set[str] = set()
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            if method not in HTTP_METHODS:
                continue
            identifier = operation.get("operationId")
            if not identifier or identifier in operation_ids:
                raise ValueError(f"Missing or duplicate operationId: {method} {path}")
            operation_ids.add(identifier)
    _CONTRACT_CACHE[spec.version] = (signature, schema)
    return copy.deepcopy(schema)


def contract_changes(
    expected: dict[str, Any], actual: dict[str, Any]
) -> dict[str, list[str]]:
    """Describe drift, including response models, shared parameters and metadata."""

    def operations(schema: dict[str, Any]) -> dict[str, Any]:
        return {
            operation["operationId"]: {"path": path, "method": method, **operation}
            for path, item in schema.get("paths", {}).items()
            for method, operation in item.items()
            if method in HTTP_METHODS
        }

    old, new = operations(expected), operations(actual)
    old_models = expected.get("components", {}).get("schemas", {})
    new_models = actual.get("components", {}).get("schemas", {})
    return {
        "Added operations": sorted(new.keys() - old.keys()),
        "Removed operations": sorted(old.keys() - new.keys()),
        "Changed operations": sorted(
            key for key in old.keys() & new.keys() if old[key] != new[key]
        ),
        "Changed models": sorted(
            key
            for key in old_models.keys() | new_models.keys()
            if old_models.get(key) != new_models.get(key)
        ),
        "Changed sections": sorted(
            key
            for key in expected.keys() | actual.keys()
            if expected.get(key) != actual.get(key)
        ),
    }


def main() -> None:
    """Write canonical JSON or fail if a bundled document differs from the backend."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", type=Path)
    parser.add_argument("--version", default=LATEST_API_VERSION)
    args = parser.parse_args()
    if args.output is None and args.check is None:
        parser.error("provide --output and/or --check")
    actual = export_contract(version=args.version)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(actual, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    if args.check is not None:
        expected = json.loads(args.check.read_text(encoding="utf-8"))
        if expected != actual:
            for label, changes in contract_changes(expected, actual).items():
                print(f"{label}: {changes}")
            raise SystemExit(
                "Backend contract drift. Regenerate and review the schema and client."
            )
        print("Backend HTTP contract matches the bundled schema.")


if __name__ == "__main__":
    main()
