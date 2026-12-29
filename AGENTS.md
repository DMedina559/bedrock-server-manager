# Bedrock Server Manager — Agent & Contributor Guide

Follow [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/source/developer/development.md](docs/source/developer/development.md) when modifying this repository.

## Architecture & Separation of Responsibilities

- Respect the **`UI > API > Subsystems`** layering:
  - **UI / Clients** (`bsm-frontend`, `bsm-app`, `bsm-cli`, Home Assistant cards): Interact through the API layer; never call backend subsystems directly from UI code.
  - **API / Web** (`src/bedrock_server_manager/api/`, `src/bedrock_server_manager/web/`): Typed operation boundary, request validation, auth/permissions, serialization, and orchestrating dedicated subsystems.
  - **Dedicated Subsystems** (`services/`, `backups/`, `scheduler/`, `events/`, `diagnostics/`, `plugins/`, `state/`, `db/`, `bedrock/`, `processes/`, `filesystem/`, `credentials/`, `marketplace/`, `logs/`, `foundation/`): Domain business logic, models, storage, and process/runtime control. Keep each subsystem focused on its own domain and independent of HTTP routes and UI presentation.
- Keep shared logic compatible across both Web UI/API and CLI (`bsm-cli`).
- Typed plugin data APIs use `@api_method(...)`, request/response models, and `@validate_contract`.
- Fault injection and recursive-operation diagnostics belong in `tests/`.

## Code Quality, Edge Cases & Standards

- Inspect existing modules, callers, and patterns before editing.
- Account for edge cases: invalid inputs, missing files/state, rollback/atomicity on destructive operations (worlds, backups, updates), concurrency/cancellation, database migrations, and Linux/Windows cross-platform behavior.
- Format and typecheck Python with `black`, `isort`, `flake8`, and `mypy` (configured in `.pre-commit-config.yaml`).
- Write concise native Sphinx/reStructuredText docstrings: one summary sentence, optional short paragraph for non-obvious semantics (units, ownership, side effects, cancellation, atomicity, failure behavior), and `:param:`, `:returns:`, `:yields:`, `:raises:`, `:ivar:` only when they clarify behavior (do not repeat type annotations).
- Never hand-edit generated plugin API or docs references; update the source contracts/generators and regenerate.
- Never weaken dependency constraints to paper over unpublished packages, and never commit real credentials, tokens, or secrets.

## Testing & Verification

- **Prefer integration tests where possible** (exercising real storage, processes, and transports), supplemented by focused unit tests for pure logic, error paths, edge cases, and concurrency.
- Reuse `bsm-test-utils` fixtures, the dummy Bedrock server, mock HTTP/Bedrock API helpers, and world/addon/corrupt-archive builders instead of duplicating ad-hoc mocks or test archives.
- Follow test cost and isolation rules: consolidate setup when one lifecycle verifies the same assertions, never share mutable state or live SQLAlchemy sessions across tests, and inspect `pytest --durations=25` before changing deadlines or removing tests.
- Run before submitting:

```sh
pre-commit run --all-files
python scripts/generate_plugin_api.py --check
python scripts/generate_plugin_docs.py --check
python scripts/check_architecture.py
python scripts/check_api_callers.py
pytest
python -m sphinx -W --keep-going -b html docs/source docs/_build/html
```

## Git, Commits & Pull Requests

- Branch from `dev` (`feature/...`, `fix/...`) and target `dev`.
- Prefer smaller, focused, logical commits over a single monolithic commit that bundles everything at once; each commit should represent one coherent unit of change.
- Use Conventional Commits for commit messages and PR titles (`<type>(<optional-scope>)<!>: <lowercase concise summary>`), with `!` for breaking changes.
- Format PR descriptions with `## Summary`, `## Breaking Changes` (when applicable), and `## Verification` (exact commands run).
- Keep commits, PRs, code comments, docstrings, and docs strictly about what the code changes do and why — never include chat-specific language or internal tracking references.
