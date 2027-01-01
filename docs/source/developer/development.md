# Contributor setup and validation

Start a feature branch from `dev` in your fork. Use the same Python environment for BSM, tests and documentation.

```sh
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e '.[dev,docs,cli]'
pre-commit install
```

Use the backend's dependency constraints. Development packages can require beta consumer releases; verify the exact required version is published rather than weakening constraints to make installation succeed.

## Checks

```sh
pre-commit run --all-files
python scripts/generate_plugin_api.py --check
python scripts/generate_plugin_docs.py --check
python scripts/check_architecture.py
python scripts/check_api_callers.py
pytest tests/subsystems --confcutdir=tests/subsystems
pytest tests/bsm/web/test_runtime.py
python -m sphinx -W --keep-going -b html docs/source docs/_build/html
```

Run focused tests during development and the appropriate full checks before submitting. **Prefer integration tests where possible** (exercising real storage, processes, and transports), supplemented by focused unit tests for pure logic and edge cases, and reuse `bsm-test-utils` helpers (shared `pytest` fixtures, dummy Bedrock server, mock HTTP/Bedrock API routes, and world/addon archive builders) rather than duplicating ad-hoc mocks or test archives. Use `pytest --durations=25` to identify setup costs. CI covers supported minimum and maximum Python versions on Linux and Windows.

## Pull Requests & Contribution Policy

- Branch from `dev` and target `dev`.
- Format commit messages and PR titles using Conventional Commits (`<type>(<optional-scope>)<!>: <lowercase concise summary>`, with `!` for breaking changes), and structure PR descriptions with `## Summary`, `## Breaking Changes` (when applicable), and `## Verification`.
- See the repository's `CONTRIBUTING.md` for full `UI > API > Subsystems` layering, CLI/Web parity, test isolation, and AI-assisted contribution boundaries (AI tools are allowed, provided you read and understand all code, verify it locally yourself, and keep commits and docs strictly about what changed and why).

## Documentation Builds

The Sphinx build retains `sphinx_github_changelog`; its release lookup uses `SPHINX_GITHUB_CHANGELOG_TOKEN` or `GITHUB_TOKEN` when available. Keep credentials in environment configuration, never in documentation or generated output.

The docs generator runs without starting BSM. Its bundled `api_docs_generator` plugin also exports a `plugin-reference` directory inside its private plugin data directory (`<config_dir>/plugins/api_docs_generator/plugin-reference/`), with an API index, domain pages, shared models, and events. Generated pages should be regenerated rather than hand-edited. See [contract development](plugins/contracts.md).
