# Adding an API contract

Choose the domain owner before exposing an operation. Core receives narrow dependencies; Python API modules adapt application context into those dependencies. HTTP routers handle authentication and transport conversion, while the plugin bridge injects caller identity.

## Requests, results and errors

Declare strict Pydantic request/response models in `models`, using shared contracts in `models.common` where appropriate. Document meaningful units, side effects and failure semantics instead of repeating every model field in docstrings. Apply the established `api_method` registration and `validate_contract` validation patterns, and export plugin request models from `models` when needed.

Requests must fail before events or side effects. Response validation failures are internal errors, not invalid client input. Return declared models; preserve partial/skipped outcomes. When a committed mutation has a failed follow-up, retain its validated partial result and committed identity rather than claiming rollback.

Domain exceptions propagate to the boundary. The shared classifier chooses safe error codes, messages and HTTP status; logs retain traceback ownership. Do not catch every exception and return success-shaped data. Cancellation remains cancellation.

## HTTP versioning and compatibility policy

Core HTTP and WebSocket endpoints live under `/api/v1` (`/api/v1/*`, `/api/v1/ws`, `/api/v1/openapi.json`, and plugin routes at `/api/v1/ext/{plugin_id}/*`). Only discovery (`GET /api/versions`), the readiness probe alias (`GET /api/health`), `/docs`, and embedded SPA/static routes remain unversioned.

The HTTP version registry (`web/versions.py`) defines `ApiVersionSpec` entries with thin versioned routers (`build_version_router`), per-version OpenAPI generation, and HTTP-owned plugin extension mount bases (`get_plugin_ext_prefixes`). Adding a future `v2` mounts shared unchanged routers under `/api/v2` without duplicating handler code while isolating version-specific changes and per-version OpenAPI schemas.

### Breaking vs. additive changes

- **Additive (safe within `/api/v1`):** new endpoints, new optional request fields with defaults, new response fields, new enum values documented as extensible, and new optional WebSocket topics/fields.
- **Breaking (requires `/api/v2` once `v1` is released as stable):** removing or renaming endpoints or `operation_id`s, adding required request fields, narrowing request types/constraints, removing or renaming response fields, changing HTTP status codes or error envelope structure, tightening required permissions on existing routes without a migration window, or breaking WebSocket frame schemas.
- **Deprecation lifecycle:** deprecated HTTP versions set `status="deprecated"` with a required RFC 9745 `Deprecation: @<unix-timestamp>` header, an RFC 8594 `Sunset` HTTP-date header, and a `Link: </api/vN/openapi.json>; rel="successor-version"` header across all versioned responses (including outer middleware rejections).
- **4.2.x transitional compatibility (`web/middleware/legacy_compat.py`):** During the `4.2.x` cycle, unversioned `/api/*`, `/api/openapi.json`, `/auth/*`, `/audit-log/*`, and `/ws` requests are rewritten in a single isolated ASGI middleware to `v1` (always pinned to `v1`, never `latest`) with RFC 9745 `Deprecation` and `Link` headers, while explicitly unsupported `/api/vN/*` versions return `404` (`not_found` with `details.reason="unsupported_api_version"`). Legacy routes are never registered in OpenAPI so the entire layer can be removed cleanly in `4.3.0+`.
- **Plugin SDK versioning (`PLUGIN_API_VERSION`):** decoupled from the HTTP major version and from BSM's application release version. Minor bumps (`1.0` → `1.1`) are strictly additive; breaking changes to `PluginBase`, `PluginContext`, `self.api` domains, event payload contracts, or extension decorators require a major bump (`2.0`). Internal subpackages outside the top-level `bedrock_server_manager` exports are not part of the versioned Plugin SDK guarantee.

## HTTP and consumer changes

Give each route a unique, stable `operation_id` (scoped per API version so shared routers can be remounted across `v1`/`v2`), typed inputs and response models, and explicit access dependencies. Check the running per-version OpenAPI schema (`/api/v1/openapi.json`) against request names, nullable fields and transport responses. Acceptance of a task does not prove its final operation succeeded.

Run `python scripts/generate_plugin_api.py` after changing the plugin registry and `python scripts/generate_plugin_docs.py` after changing contracts or descriptions. Check both generated outputs with `--check`. Use `python scripts/export_openapi.py --version v1` (`--help` for all options) to export versioned OpenAPI schemas and `python scripts/check_api_callers.py` to catch invalid internal callers.

Regenerate affected frontend, Python API/CLI, Minecraft and Home Assistant consumer contracts against the selected backend revision. Coordinate package releases so dependency requirements point to published compatible versions. Keep client repository scripts and generated files in their own repositories.

Test request rejection before side effects, declared outputs, partial failures and route permissions. See [model reference](reference/contracts/index.rst), [API reference](api/api.rst) and [plugin contract guide](plugins/contracts.md).
