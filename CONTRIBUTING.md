<div style="text-align: center;">
    <img src="https://raw.githubusercontent.com/DMedina559/bsm-frontend/main/frontend/public/image/icon/web-app-manifest-512x512.png" alt="ICON" width="200" height="200">
</div>

# Bedrock Server Manager - Contributing

First off, thank you for considering contributing to Bedrock Server Manager! We value your time and effort. These guidelines are designed to make the contribution process as clear and straightforward as possible.

We welcome all contributions, including bug reports, feature requests, documentation improvements, and code enhancements.

## Table of Contents

1.  [Code of Conduct](#code-of-conduct)
2.  [Getting Started](#getting-started)
    *   [Forking the Repository](#forking-the-repository)
    *   [Setting Up Your Environment](#setting-up-your-environment)
3.  [Development Workflow](#development-workflow)
    *   [Branching Strategy](#branching-strategy)
    *   [Making Changes](#making-changes)
    *   [Keeping Your Fork Synced](#keeping-your-fork-synced)
4.  [Coding Standards](#coding-standards)
    *   [Code Formatting, Linting & Type Checking](#code-formatting-linting--type-checking)
    *   [Docstrings (Native Sphinx Format)](#docstrings-native-sphinx-format)
    *   [Edge Cases & Reliability](#edge-cases--reliability)
    *   [Understanding Existing Code](#understanding-existing-code)
    *   [Explaining Your Code](#explaining-your-code)
5.  [Project Architecture (UI > API > Subsystems)](#project-architecture-ui--api--subsystems)
6.  [CLI and Web UI/API Compatibility](#cli-and-web-uiapi-compatibility)
7.  [Testing & Validation](#testing--validation)
    *   [Test Cost and Isolation](#test-cost-and-isolation)
    *   [Contract & Documentation Validation](#contract--documentation-validation)
8.  [AI-Assisted Contributions](#ai-assisted-contributions)
9.  [Submitting Your Contribution (Pull Requests)](#submitting-your-contribution-pull-requests)
    *   [Preparing Your Pull Request](#preparing-your-pull-request)
    *   [The Review Process](#the-review-process)
10. [Reporting Bugs or Requesting Features](#reporting-bugs-or-requesting-features)
11. [Questions?](#questions)

## Code of Conduct

This project and everyone participating in it are governed by our [Code of Conduct](CODE_OF_CONDUCT.md). By participating, you are expected to uphold this code.

## Getting Started

### Forking the Repository

1.  **Fork the repository:** Click the "Fork" button on the top right of [Bedrock Server Manager](https://github.com/DMedina559/bedrock-server-manager). This creates a copy of the repository in your personal GitHub account.
2.  **Clone your fork:**
    ```bash
    git clone https://github.com/<your-username>/bedrock-server-manager.git
    cd bedrock-server-manager
    ```
3.  **Add the upstream remote:** This allows you to fetch changes from the original repository.
    ```bash
    git remote add upstream https://github.com/DMedina559/bedrock-server-manager.git
    ```

### Setting Up Your Environment

We recommend using a virtual environment for development.

1.  **Create and activate a virtual environment:**
    ```bash
    python -m venv .venv
    source .venv/bin/activate  # On Windows PowerShell: .venv\Scripts\Activate.ps1
    ```
2.  **Install dependencies:**
    ```bash
    python -m pip install -e '.[dev,docs,cli]'
    ```
    See [contributor setup and validation](docs/source/developer/development.md) for focused checks, documentation builds, and generated contract maintenance.

3.  **Install Pre-commit Hooks:**
    To ensure code quality and prevent failing commits, install the pre-commit hooks. This automatically runs formatting, linting, and type checks before every commit.
    ```bash
    pre-commit install
    ```

## Development Workflow

### Branching Strategy

All contributions should be made via Pull Requests from a feature branch in your fork.

1.  **Ensure your `dev` branch is up-to-date with upstream:**
    ```bash
    git checkout dev
    git pull upstream dev
    ```
2.  **Create a new feature branch:** Base your new branch off the `dev` branch. Choose a descriptive branch name (e.g., `feature/add-user-authentication`, `fix/login-bug-123`).
    ```bash
    git checkout -b feature/your-descriptive-branch-name dev
    ```
    Or, if it's a bug fix:
    ```bash
    git checkout -b fix/issue-description-or-number dev
    ```

### Making Changes

1.  Make your code changes, write tests covering happy paths and edge cases, and update documentation as needed.
2.  Commit your changes using [Conventional Commits](https://www.conventionalcommits.org/):
    - Format: `<type>(<optional-scope>)<!>: <lowercase concise summary>`
    - Common types: `feat`, `fix`, `docs`, `refactor`, `style`, `perf`, `test`, `build`, `ci`, `chore`
    - Include `!` before `:` for breaking changes (e.g., `feat(api)!: ...`).
    - Keep commit messages strictly about what the code changes do and why.
    ```bash
    git add .
    git commit -m "feat(access): add selectable account and invitation permissions"
    ```
    Or for a fix:
    ```bash
    git commit -m "fix(backups): handle missing manifest during restore"
    ```

### Keeping Your Fork Synced

Periodically, and especially before submitting a Pull Request, ensure your feature branch is up-to-date with the upstream `dev` branch to avoid merge conflicts.

1.  Fetch the latest changes from upstream:
    ```bash
    git fetch upstream
    ```
2.  Rebase your feature branch onto the upstream `dev` branch:
    ```bash
    git checkout feature/your-descriptive-branch-name
    git rebase upstream/dev
    ```
    This helps keep the commit history clean. Resolve any conflicts that arise during the rebase.

## Coding Standards

### Code Formatting, Linting & Type Checking

We enforce consistent Python formatting, linting, and static typing via pre-commit hooks (`.pre-commit-config.yaml`):

- **Black** for code formatting
- **isort** for import sorting
- **flake8** for linting
- **mypy** for static type checking

Run all hooks locally before committing or opening a PR:

```bash
pre-commit run --all-files
```

### Docstrings (Native Sphinx Format)

Keep docstrings short and written in native Sphinx/reStructuredText. Public modules, classes, functions, and methods should explain their purpose in one summary sentence. Add a short paragraph only for behavior a caller cannot infer from the signature: units, ownership, side effects, cancellation, atomicity, or failure semantics.

Use native `:param name:`, `:returns:`, `:yields:`, and `:raises Error:` fields when they clarify a contract. Use `:ivar name:` for public attributes. Do not repeat annotated types, model field lists, defaults, implementation steps, or the same validation boilerplate on every API method. Use double backticks for literals and Sphinx roles such as `:class:` and `:meth:` for references. Keep destructive effects and important error conditions explicit. Put extended examples and architectural explanations in the developer or plugin guides.

Typed plugin data APIs use `@api_method(...)`, request/response models, and `@validate_contract`; generated references describe those contracts directly. Update generated API/event references when their descriptions change.

```python
async def import_world(archive: Path) -> str:
    """Replace the active world from a validated archive and return its name.

    Extraction failure preserves the existing world.
    """
```

### Edge Cases & Reliability

- Think through edge cases before implementing: invalid or boundary inputs, missing files or state, rollback/atomicity on destructive operations, concurrency and cancellation, database migrations, and Linux/Windows cross-platform differences.
- Do not weaken dependency constraints to make a local installation succeed; verify the required package version is published.
- Never place real credentials, tokens, or secrets in code, tests, documentation, or examples.

### Understanding Existing Code

If you are modifying existing Python classes or modules, please take the time to:

*   Understand their purpose and responsibility within the project.
*   Observe how they interact with other components.
*   Familiarize yourself with existing patterns and conventions used in those classes.

This helps maintain consistency and reduces the chances of introducing unintended side effects.

### Explaining Your Code

Be prepared to explain any piece of code you've written or modified during the Pull Request review process. Clear, well-documented code is preferred, and reviewers may ask for clarification on complex logic or design choices.

## Project Architecture (UI > API > Subsystems)

Our project follows a layered architecture to promote separation of concerns and maintainability:

*   **UI / Clients (User Interface):** Responsible for presentation and user interaction. This includes the Web UI (`bsm-frontend`), mobile app (`bsm-app`), CLI (`bsm-cli`), and Home Assistant cards. Clients interact with the system through the API layer.
*   **API (Application Programming Interface):** Provides a well-defined, typed boundary (`api/`, `web/`) for clients, plugins, and external services. It handles request validation, authentication/authorization, data transformation, and orchestrates calls to dedicated subsystems.
*   **Dedicated Subsystems:** Domain-specific packages (`services/`, `backups/`, `scheduler/`, `events/`, `diagnostics/`, `plugins/`, `state/`, `db/`, `bedrock/`, `processes/`, `filesystem/`, `credentials/`, `marketplace/`, `logs/`, `foundation/`) own business logic, data models, storage, and runtime/process operations. Each subsystem should stay focused on its own domain and independent of HTTP routes and UI presentation.

When making contributions:

*   **Respect the layers:** UI changes go through the API. API handlers delegate work to the owning subsystem rather than embedding business logic in routes. Avoid direct calls from UI to backend subsystems.
*   **Encapsulate logic:** Place new business logic in the dedicated subsystem that owns that domain.
*   **API design:** When adding or modifying API endpoints, follow RESTful principles and clear, consistent naming.

## CLI and Web UI/API Compatibility

A key requirement is that contributions affecting shared logic must work consistently across both the Command Line Interface (CLI) and the Web UI/API.

*   **Test on both interfaces:** If your changes affect core functionality or the API, verify the impact on both the CLI and the Web UI.
*   **Shared logic:** New features or modifications to the Core or API layers should be designed with both interfaces in mind.
*   **Consider exposure:** If you add a new Core feature, think about how it will be exposed via the API and consumed by both the UI and CLI.

## Testing & Validation

`pytest` is used as the testing framework for Bedrock Server Manager, with both integration tests and unit tests. Tests are automatically run on every commit and pull request via GitHub Actions.

```bash
pytest
```

**Prefer integration tests where possible** — exercise real storage, processes, and transports rather than over-mocked tests, and supplement them with focused unit tests for pure logic, error conditions, edge cases, and concurrency. Reuse helpers from `bsm-test-utils` (shared `pytest` fixtures, the dummy Bedrock server, mock HTTP/Bedrock API routes, and world/addon/corrupt-archive builders) instead of creating ad-hoc mocks or test archives.

### Test Cost and Isolation

Test distinct behavior rather than adding a separate application startup for each input value. Pure contract tables can scan all models without runtime fixtures; integration tests should exercise real storage, processes, and transports. Consolidate repeated setup when one lifecycle can verify the same assertions.

The database fixture migrates an empty template once, then gives each test an independent file, engine, and event-loop resources. Migration tests create their own databases and exercise upgrade/reopen paths directly. Never share mutable application state or live SQLAlchemy sessions between tests.

Inspect `pytest --durations=25` before changing deadlines or removing tests. Retain distinct failure and concurrency coverage. CI tests the minimum and maximum supported Python versions only, on Linux and Windows.

### Contract & Documentation Validation

Check generated contracts, API callers, and documentation before submitting:

```bash
python scripts/generate_plugin_api.py --check
python scripts/generate_plugin_docs.py --check
python scripts/check_architecture.py
python scripts/check_api_callers.py
python -m sphinx -W --keep-going -b html docs/source /tmp/bsm-docs
```

Regenerate references with `python scripts/generate_plugin_api.py` and `python scripts/generate_plugin_docs.py` rather than hand-editing generated files. The Sphinx changelog extension fetches release history; set `GITHUB_TOKEN` or `SPHINX_GITHUB_CHANGELOG_TOKEN` when building the complete documentation. Offline checks should exclude the network-backed changelog in a temporary validation copy; keep the published changelog integration enabled.

Runnable community and example plugins live in `bsm-market`; fault injection and recursive-operation diagnostics belong in `tests/`.

## AI-Assisted Contributions

AI tools (such as coding assistants and LLMs) are allowed when contributing to Bedrock Server Manager, provided the following boundaries are respected:

- **Full contributor ownership:** You are responsible for every line of code, test, and documentation you submit, regardless of how it was drafted.
- **Read and understand everything:** Review all AI-generated code line by line and be prepared to explain how it works and why design choices were made during PR review.
- **Verify locally:** Run the project's linters, type checks, tests, and real runtime behavior locally yourself before submitting — never open a PR based solely on unverified AI output.
- **Keep changes focused:** Avoid submitting bloated, speculative, or unreviewed changes outside the scope of your task.
- **Disclosure & clean history:** Note substantial AI assistance in your PR description when helpful for reviewers, and never include chat transcripts, prompt-specific language, or meta-commentary in commits, code comments, docstrings, or docs.
- **Licensing & security:** Ensure contributed code respects the repository's license and never include real credentials, tokens, or private data in prompts or submitted files.

## Submitting Your Contribution (Pull Requests)

### Preparing Your Pull Request

1.  Ensure all pre-commit checks (`black`, `isort`, `flake8`, `mypy`) pass.
2.  Ensure your code includes appropriate docstrings and tests for edge cases.
3.  Ensure all tests, contract checks, and documentation checks pass.
4.  Ensure your branch is rebased on the latest `upstream/dev` and split into smaller, focused, logical commits rather than one monolithic commit bundling everything at once.
5.  Push your feature branch to your fork:
    ```bash
    git push origin feature/your-descriptive-branch-name
    ```
6.  Open a Pull Request on [Bedrock Server Manager](https://github.com/DMedina559/bedrock-server-manager):
    *   **Target Branch:** Set the base branch to `dev`.
    *   **Title:** Use Conventional Commits (`<type>(<optional-scope>)<!>: <lowercase concise summary>`) so `Auto Labeler` and `.github/release.yml` categorize the PR automatically (e.g., `feat(access): add selectable account permissions` or `fix(backups): handle missing manifest during restore`).
    *   **Description:** Use clear, self-contained Markdown sections describing what changed and why:
        *   `## Summary`: concise bullet list of user-facing and technical changes (and link any closed issue, e.g., `Closes #123`).
        *   `## Breaking Changes` *(when applicable)*: explicit callout of breaking API, schema, or behavior changes.
        *   `## Verification`: exact test, lint, typecheck, and contract/doc check commands run, plus confirmation of CLI and Web UI/API compatibility where applicable.

### The Review Process

1.  Once your Pull Request is submitted, project maintainers will review it.
2.  Reviewers may ask questions, request changes, or provide feedback. Please respond to comments and make necessary updates.
3.  To update your PR, make changes locally, commit them, and push to your feature branch on your fork. The PR updates automatically.
4.  Once the PR is approved and all checks pass, a maintainer will merge it into the `dev` branch.

## Reporting Bugs or Requesting Features

To ensure Bedrock Server Manager is maintained effectively, we have an issue reporting policy.

**Important:** Any issue or feature request that does not use the provided templates will be closed without review.

### 1. Use the Correct Template

*   **Bug Report:** Use this for issues with the server manager itself.
*   **Feature Request:** Use this for proposing new ideas or enhancements.
*   **Unsure?** Open a [Discussion](https://github.com/DMedina559/bedrock-server-manager/discussions) instead.

### 2. Fill Out All Required Fields

*   **Environment Details & Logs:** We cannot debug issues without your Environment Details (OS, BSM Version) and Logs.
*   **Do Not Delete Sections:** Do not delete sections from the template. If a section isn't relevant, mark it as "N/A" rather than removing it.

### 3. Check Before Posting

*   **CLI Issues:** If your issue is related to the CLI, please post it in the [bsm-cli repository](https://github.com/DMedina559/bsm-cli/issues).
*   **Search First:** Always search existing issues and read the [Troubleshooting Docs](https://bedrock-server-manager.readthedocs.io/en/latest/general/troubleshooting.html) before posting.

## Questions?

If you have any questions about the contribution process, feel free to open a [discussions thread](https://github.com/DMedina559/bedrock-server-manager/discussions).

Thank you for contributing to Bedrock Server Manager!
