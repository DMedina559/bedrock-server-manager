# Troubleshooting

Identify whether the failure belongs to the manager, a Bedrock server, a plugin or a client before changing configuration. Record the failing action and its error; restart or upgrade only after preserving the information needed to diagnose it.

## Startup or connection fails

Check the command's output, the active Python environment, selected configuration directory and operating-system account. A service can use different paths or permissions from an interactive terminal. Confirm the configured web address and port, and check whether another process owns the port or the same BSM configuration.

For Minecraft connections, check the Bedrock process and its UDP game ports separately from BSM's HTTP port. Inspect server logs for startup failure before changing network settings.

## Logs and background tasks

Inspect the task result when an operation was accepted but failed later. Application logs are written under `<config_dir>/logs/` and per-server logs under `<config_dir>/logs/servers/<server_name>/`. Use `bedrock-server-manager logs --list`, `bedrock-server-manager logs --app --follow`, or `bedrock-server-manager logs --server <name> --follow` to inspect them directly from the host terminal, and use `--log-level DEBUG` when reproducing an issue. If an administrator is locked out of the Web UI, use `bedrock-server-manager reset-password <username>` or `bedrock-server-manager reset-mfa <username>` on the host. To preview or clean up orphaned data after failed operations, run `bedrock-server-manager cleanup --orphans --dry-run`.

```{figure} ../../images/web_background_task_operations.png
:alt: Operations dialog showing completed addon tasks and their result messages
:width: 600px
:align: center

Inspect completed operation results; an accepted request alone does not establish success.
```

An HTTP 503 during shutdown indicates the host is stopping. Shutdown acceptance does not mean cleanup has completed. See [runtime control](../extras/web_runtime.md) for deadlines and service restart behavior.

## Plugin problems

Record the plugin name, version and event or task that failed. Disable the suspected plugin to isolate the issue, then re-enable it after correction. A timed-out synchronous callback can remain running; reload may be blocked until the old generation drains. Repeated reload attempts do not stop Python worker threads.

## Problems after upgrading

Check the release notes and verify that the frontend, API client and external plugins support the backend contract. Recreate service definitions when the runtime guide calls for it. Back up storage before changing versions or running migrations; database upgrades are not necessarily reversible by reinstalling an older package.

Direct database upgrades require an installation already on a stable `4.0.x` or newer schema (Alembic revision `e4d63b721a90` or later). If startup or `bedrock-server-manager database upgrade` reports a pre-4.0 revision or missing `4.0` tables, install the latest `4.0.x` release first, run `bedrock-server-manager database upgrade`, verify startup, and then upgrade to the target release.

If startup reports missing Alembic revision metadata on an existing database, stop BSM and run `bedrock-server-manager database upgrade` to stamp the detected schema revision and apply pending migrations. If an upgrade fails due to an oversized passkey credential ID (>768 characters), remove and re-register that passkey before retrying the migration.

## Diagnostic snapshots

Administrators can collect a [sanitized diagnostic report](../extras/diagnostics.md) to inspect runtime stages, event failures, pending state changes, storage writes, and background operations. Retained records identify their application instance, so previous-run failures remain distinguishable after a restart. Unavailable sections and dropped records are reported explicitly.

## Report an issue

Search the [issue tracker](https://github.com/DMedina559/bedrock-server-manager/issues), then use the appropriate report template. Include BSM/Python/OS versions, installation method, the action that failed, reproduction steps and relevant error output. Remove passwords, tokens and private connection strings from logs before sharing them.

## Missing endpoints or frontend assets

Check versions in the environment actually used by the service:

```sh
python -m pip show bedrock-server-manager bsm-frontend bsm-api-client bsm-cli
```

A 404 can mean the running backend predates an endpoint or the proxy sent it to another application. Compare `/api/openapi.json` with the intended backend version; restart the service after upgrading its environment. Authentication failures normally use 401 or 403 and require a different fix.

Bundled themes are served under `/app/assets/css/themes/`; custom themes use `/themes/`. Check package contents, the requested URL and ingress/proxy routing when assets return 404. A browser refresh does not install a corrected frontend package.

If a newly published dependency is missing from pip's available-version list, verify the exact release on PyPI and retry against the intended index. Index propagation or caching can temporarily differ from the release page; do not weaken a required contract version.

Stale diagnostic sections retain prior successful data with freshness metadata. Unknown/unavailable values are not zeros. Inspect provider failures and collection age before blaming the monitored subsystem. A plugin drain failure can block reload while an old callback still runs; repeated reload requests cannot terminate its thread.
