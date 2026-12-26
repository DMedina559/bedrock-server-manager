# Backend architecture and documentation

The application context composes storage, server management, plugins, events and web resources. API modules form the operation boundary and validate typed request/response contracts. Core components should receive the capabilities they need rather than the whole application context.

## Choose a boundary

| Work | Entry point |
|---|---|
| HTTP integration | Running OpenAPI schema and HTTP routes |
| Plugin integration | `PluginBase`, typed `self.api` and owned event capabilities |
| Backend contribution | Internal Python API/class/core references |
| Event transport | Standalone event subsystem with transport observers |
| Web process control | Web runtime and FastAPI lifespan |

Core publishes through the event subsystem without importing HTTP API machinery. Before-operation hooks can affect operation execution; notification observers report delivery failures without cancelling mutations. Runtime cleanup drains work and releases plugin/transport ownership before disposing storage.

## Subsystem layering and dependency boundaries

BSM is organized as a modular monolith with enforced one-way dependencies:

1. **Pure leaf primitives**: `error.py`, `permissions.py`, `utils/threads.py`, `utils/io.py`, `utils/progress.py`, `utils/timezones.py`, `core/files.py`, `credentials/storage.py`, `credentials/generators.py`, `state/revision.py`, `state/primitives.py`, and subsystem `protocols.py` modules. These modules have zero or leaf-only internal imports and must never import `AppContext`, `api/`, `web/`, `services/`, `db/`, or domain models.
2. **Core foundations & engines**: Subsystem core modules (`events/`, `state/`, `db/`, `marketplace/`, `scheduler/`, `diagnostics/`, `plugins/sdk/`, `backups/kernel/`) depend only on leaf primitives, lower foundations, and small `protocols.py` host interfaces.
3. **BSM adapters & application composition**: Domain subpackages (`events/builtin/`, `backups/server/`, `plugins/host/`, `plugins/bridge/`, `services/auth/`, `services/tasks/`, `web/security/`, `web/hosting/`, `web/realtime/`), ORM repositories, route handlers, and `AppContext` wire concrete adapters into subsystem cores.

Run `python scripts/check_architecture.py` to verify declared layer boundaries locally and in CI.

## Maintain documentation

Use native Sphinx/reStructuredText docstrings. Write a short purpose sentence and add `:param name:`, `:returns:`, `:yields:`, `:raises Error:` or `:ivar name:` only where they explain a meaningful contract. Keep annotated types in signatures; document units, ownership, side effects and failure semantics when relevant.

Keep tutorials and extended examples in these guides. Update generated plugin API/event references when registered contracts change, and verify HTTP examples against exported OpenAPI. Documentation for the development branch can differ from released packages.

See the repository's `CONTRIBUTING.md` for formatting, hooks and test isolation requirements. Build the Sphinx documentation after editing directives, links or docstrings; passing Python tests alone does not validate rendered documentation.
