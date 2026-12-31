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

BSM is organized as a vendorizable modular monolith with enforced one-way dependencies:

1. **Pure leaf primitives**: `foundation/` (`errors`, `logging`, `concurrency`, `io`, `progress`, `revision`, `serialization`, `timezones`), `error.py`, `permissions.py`, `filesystem/operations.py`, `credentials/storage.py`, `credentials/generators.py`, `state/primitives.py`, `services/lifecycle.py`, `logs/reader.py`, `processes/spec.py`, `plugins/sdk/generic.py`, and subsystem `protocols.py` modules. These modules have zero or leaf-only internal imports and must never import `AppContext`, `api/`, `web/`, `services/`, `db/`, or domain models.
2. **Core foundations & engines**: Subsystem core modules (`events/`, `state/`, `db/`, `processes/`, `marketplace/`, `scheduler/`, `diagnostics/`, `plugins/sdk/`, `plugins/host/generic_host.py`, `backups/kernel/`) depend only on leaf primitives, lower foundations, and small `protocols.py` host interfaces.
3. **BSM domain & application composition**: Minecraft Bedrock domain (`bedrock/`), BSM adapters (`events/builtin/`, `backups/server/`, `plugins/host/`, `plugins/bridge/`, `services/auth/`, `services/tasks/`, `services/marketplace_handlers.py`, `web/security/`, `web/hosting/`, `web/realtime/`, `web/themes.py`), ORM repositories, route handlers, and `AppContext` compose reusable subsystems into BSM.

Run `python scripts/check_architecture.py` to verify declared layer boundaries locally and in CI, and `pytest tests/subsystems/isolation --confcutdir=tests/subsystems/isolation -v` to run the drag-and-drop subsystem extraction suite. See [subsystems.md](subsystems.md) for runnable standalone usage recipes.

### Reusable Subsystems & Minimal Dependencies

| Subsystem | Entry Point | Internal Dependencies | Minimal Third-Party Packages |
|---|---|---|---|
| Foundation | `foundation/` | None | `pydantic`, `tzdata` |
| Filesystem | `filesystem/` | `foundation/`, `error.py` | `pydantic` |
| Credentials primitives | `credentials/{storage,generators}.py` | `foundation/errors.py`, `error.py` | `cryptography`, `pydantic`, `pywin32` (Windows) |
| Processes | `processes/{spec,process,manager}.py` | `foundation/`, `error.py` | `aiofiles`, `psutil` |
| Log reader | `logs/reader.py` | None | `aiofiles` |
| Lifecycle | `services/lifecycle.py` | None | Stdlib only |
| State primitives | `state/primitives.py` | `foundation/revision.py` | `pydantic` |
| Events & operations | `events/{bus,operations,registry,models,protocols}.py` | `foundation/errors.py`, `error.py` | `pydantic` |
| Database engine | `db/{database,protocols}.py` | `foundation/errors.py`, `error.py` | `sqlalchemy[asyncio]`, `aiosqlite`, `alembic`, `pydantic` |
| Diagnostics | `diagnostics/{service,health,models,protocols}.py` | `foundation/`, `events/`, `db/protocols.py`, `error.py` | `pydantic` |
| Background tasks | `services/tasks/{task_service,protocols}.py` | `foundation/`, `events/`, `models/{common,tasks}.py` | `pydantic` |
| Scheduler | `scheduler/{service,runner,engine,tasks,protocols}.py` | `foundation/`, `events/`, `backups/kernel/{contents,protocols}.py`, `error.py` | `pydantic`, `tzdata` |
| Marketplace | `marketplace/{service,catalog,models,protocols,security}.py` | `foundation/`, `filesystem/`, `credentials/storage.py`, `processes/`, `error.py` | `aiohttp`, `aiofiles`, `packaging`, `pydantic` |
| Plugin SDK & generic host | `plugins/sdk/generic.py`, `plugins/host/generic_host.py` | None | `pydantic` |
| Backup archive kernel | `backups/kernel/` | `foundation/`, `credentials/`, `error.py` | `securetar`, `cryptography`, `pydantic`, `pywin32` (Windows) |

## Maintain documentation

Use native Sphinx/reStructuredText docstrings. Write a short purpose sentence and add `:param name:`, `:returns:`, `:yields:`, `:raises Error:` or `:ivar name:` only where they explain a meaningful contract. Keep annotated types in signatures; document units, ownership, side effects and failure semantics when relevant.

Keep tutorials and extended examples in these guides. Update generated plugin API/event references when registered contracts change, and verify HTTP examples against exported OpenAPI. Documentation for the development branch can differ from released packages.

See the repository's `CONTRIBUTING.md` for formatting, hooks and test isolation requirements. Build the Sphinx documentation after editing directives, links or docstrings; passing Python tests alone does not validate rendered documentation.
