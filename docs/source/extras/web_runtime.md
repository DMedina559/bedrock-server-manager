# Web runtime, graceful shutdown, and restart

The web host owns consecutive Uvicorn server generations under a single
`WebHostController` and per-generation `WebRuntime` controller. Core
application cleanup remains in AppContext's FastAPI lifespan: drain requests,
quiesce producers, drain managed operations, snapshot running Bedrock servers
for restoration on restart, stop Bedrock servers and drain process workers,
unload plugins, flush player identities, drain events, close WebSockets, flush
state, close diagnostics, and close the database. CLI hosting calls the web
subsystem directly; hosting configuration and runtime responses use typed
Pydantic models.

## HTTP control

Clients with `runtime:read` (administrators by default) can inspect
`GET /api/v1/runtime` (`get_web_runtime`), which reports `instance_id`, `pid`,
`phase`, `hosting_mode` (`direct`, `detached`, `windows_service`, or
`external_asgi`), `debug`, `reload_enabled`, `restart_supported`,
`shutdown_requested`, `shutdown_reason`, `restart_requested`, and
`restart_reason`.

Clients with `runtime:shutdown` can submit an empty JSON object (`{}`) to
`POST /api/v1/runtime/shutdown` (`shutdown_web_runtime`), and clients with
`runtime:restart` (including scoped integration tokens) can submit `{}` to
`POST /api/v1/runtime/restart` (`restart_web_runtime`). Both responses return HTTP
**202** with the current `instance_id`, `pid`, `stopping` phase, and reason.
Acceptance confirms the transition has been queued, not that cleanup or the
successor generation has completed.

- **Duplicate requests**: Duplicate shutdown or duplicate restart requests are
  idempotent (HTTP 202), preserving the original reason without queuing a second
  transition.
- **Competing requests**: A restart request while shutdown is already in
  progress returns HTTP **409**. Conversely, an explicit shutdown or external
  stop (`SIGTERM`, `SIGINT`, local `web stop`, or Windows SCM `SvcStop`) cancels
  any pending restart and exits cleanly.
- **Mutation admission**: New API mutations (`POST`, `PUT`, `PATCH`, `DELETE`
  under `/api/v1/`) receive HTTP **503** while the runtime is stopping or
  restarting (except `/api/v1/runtime/shutdown` and `/api/v1/runtime/restart`).
- **Restart-loop protection**: Rapid repeated restarts are bounded by a sliding
  window (5 restarts per 60 seconds by default); excess requests receive HTTP
  **429** with a `Retry-After` header. Startup failures in a successor
  generation clean up runtime records and exit non-zero rather than retrying in
  a loop.
- **Running server restoration**: Before stopping managed Bedrock servers during
  a restart, BSM snapshots currently running managed servers and restores them
  asynchronously once the new runtime generation reaches `ready`. Per-server
  restoration failures are logged and recorded in diagnostic history without
  failing the web runtime.

```sh
curl -H "Authorization: Bearer bsm_it_your_token" http://127.0.0.1:11325/api/v1/runtime
curl -X POST http://127.0.0.1:11325/api/v1/runtime/restart \
  -H "Authorization: Bearer bsm_it_your_token" \
  -H "Content-Type: application/json" -d '{}'
curl -X POST http://127.0.0.1:11325/api/v1/runtime/shutdown \
  -H "Authorization: Bearer bsm_it_your_token" \
  -H "Content-Type: application/json" -d '{}'
```

An ASGI app hosted without BSM's runtime controller (including zero-argument
`uvicorn bedrock_server_manager.web.app:create_app --factory`) returns HTTP 503
for runtime control. External ASGI embedders can opt in by passing an explicit
`WebRuntime(hosting_mode="external_asgi", ...)` to `create_app()` and attaching
an exit callback (and optional `request_restart` callback) via
`runtime.attach(request_exit, request_restart=...)`. Run one application worker
per configuration directory.

## Local CLI control

```sh
bedrock-server-manager web start --mode direct --host 127.0.0.1 --port 11325
bedrock-server-manager web start --mode detached
bedrock-server-manager web health
bedrock-server-manager web restart --timeout 180
bedrock-server-manager web stop --timeout 180
```

Detached startup waits up to 30 seconds for `web_server.control.json` and HTTP `200` from `/api/v1/info` (distinct from `web health`, which probes `/api/health`) and reports failure if its child exits.
The hosting process owns `runtime/web_server.pid`, `runtime/web_server.control.json` and an OS-held
lock (`runtime/web_server.lock`) under `<config_dir>`. During an in-process
restart, the host retains `web_server.lock` across generations, clears the stale
`web_server.control.json` during handoff, and atomically publishes a new
`instance_id` and rotated credentials once the successor generation is ready.
Runtime records are removed after final cleanup, including startup failures. A
second host using the same configuration is rejected.

The control record contains separate random per-instance shutdown, restart, and
readiness credentials. POSIX records have owner-only permissions; Windows
records inherit the configuration directory's ACL. Protect that directory as you
would other application credentials.
The shutdown credential (`X-BSM-Shutdown-Token`) authorizes only the shutdown
route. The restart credential (`X-BSM-Restart-Token`) authorizes only the
restart route. The readiness credential (`X-BSM-Readiness-Token`) authorizes
only the health route described below. None of these credentials are returned by
an HTTP endpoint; all three rotate on every runtime generation.

`web restart` uses the local restart credential, validates the 202 receipt, and
waits for a new `instance_id` to publish and report `ready` on `/api/health`.
`web stop` uses the shutdown credential, waits for the owner's control record to disappear,
and retains records if graceful stop fails. `--force` permits verified process
termination as a fallback, including legacy PID-only installations. Normal stops
work on Windows without calling TerminateProcess. Force can interrupt cleanup.

`--debug` enables Uvicorn debug logging without leaking HTTP tracebacks and
does not start an automatic reload supervisor. Trusted forwarding sources are
configured by `web.forwarded_allow_ips` (default `127.0.0.1`); configure your
reverse proxy's address if needed.

## Development reload mode

For local Python development in foreground (`--mode direct`), pass `--reload`
to run Uvicorn's source-reload supervisor backed by the importable
`bedrock_server_manager.web.app:create_app` factory:

```sh
bedrock-server-manager web start --reload --debug
bedrock-server-manager web start --reload --reload-dir ./src --reload-delay 0.5
```

- **Decoupled from `--debug`**: `--reload` is disabled by default and is
  independent of `--debug` (which only increases log verbosity).
- **Watch safeguards**: `--reload-dir` defaults to the installed
  `bedrock_server_manager` package directory (never the current working
  directory). Passing BSM's configuration or data directory directly is
  rejected, and runtime/data paths plus volatile artifacts (`*.db*`, `*.log`,
  `*.pid`, `*.lock`, `*.control.json`, archives, and server/world/backup
  directories) are excluded automatically. Additional patterns can be provided
  with `--reload-include`, `--reload-exclude`, and `--reload-delay`.
- **Single-instance & lifecycle coordination**: The reload supervisor retains
  the exclusive `runtime/web_server.lock` across worker reloads while each
  worker publishes its active control record (`web_server.control.json`). In
  reload mode, `GET /api/v1/runtime` reports `reload_enabled: true` and
  `restart_supported: false` (`POST /api/v1/runtime/restart` returns HTTP 503),
  while `POST /api/v1/runtime/shutdown` and `web stop` coordinate clean shutdown
  of both the worker and supervisor.
- **Managed Bedrock servers**: File-save reloads skip tearing down running
  managed Bedrock servers by default so active test servers stay up across code
  edits; explicit shutdowns still perform full server cleanup.
- **Foreground only**: `--reload` is rejected with `--mode detached`.

## Service supervision

Service definitions preserve the selected configuration/data directories; database
configuration belongs in that configuration directory.

Generated systemd units use `Restart=on-failure`, normal SIGTERM handling, and a
180-second stop allowance. Because `POST /api/v1/runtime/restart` transitions to a
fresh `AppContext` and Uvicorn server inside the same hosting process, restarts
under systemd, Docker, Home Assistant add-on, and BSM Supervisor keep the
process alive without relying on failure-exit restart hacks or triggering
container/service restarts. A clean HTTP shutdown exits successfully and stays
stopped without disabling autostart. Increase the service deadline if you
configure longer application stage deadlines.

Windows SCM services coordinate generations through `WebHostController`: the
service stays `SERVICE_RUNNING` during in-process restarts, updates its active
runtime handle to each successor generation, and `SvcStop` cancels any pending
restart and stops the active generation cleanly. Intentional HTTP shutdown also
returns through the service host normally. Runtime failures are reported as
service failures; a stop requested during startup is retained.

BSM does not change external supervisor policies. Docker `restart: always` or
`unless-stopped` can restart a process after an HTTP shutdown: stop the container
through Docker when you want it to remain stopped. Other external process managers
must likewise distinguish intentional clean exits from failure restarts.

## Forced-stop identity

New control records include the resolved configuration directory and process
creation time. Forced stops verify those values and the BSM host command before
termination. If process introspection is unavailable or an older control record
lacks generation information, graceful shutdown still works but forced
termination is refused. Legacy PID-only processes require an explicit matching
configuration argument; a PID alone is insufficient.

## Local supervisor readiness

`web health` reads `runtime/web_server.control.json`, probes the loopback
`/api/health` endpoint with `X-BSM-Readiness-Token` (disabling proxies and
redirects), and exits `0` only when HTTP status is `200`, `ready` is `true`,
`lifecycle` is `"ready"`, `health` is `"healthy"`, and `instance_id`/`pid` match
the control record. Pass `--json` for structured output, `--quiet` for exit-code
only probes (used by the Docker `HEALTHCHECK`), or `--timeout` to adjust the probe
deadline.

A local supervisor can also read `readiness_token` directly from the private
`web_server.control.json` record and send it as `X-BSM-Readiness-Token` to
`GET /api/health` (`get_application_health`). No user account or
user bearer token is required, so this works before first-user setup.

The same typed health response is used for local and user (`health:read`) authentication. It
includes `status`, `pid`, `instance_id` (null for an unmanaged ASGI host), `version`,
`ready`, `lifecycle`, `health`, `checked_at`, and dependency `checks`. HTTP 200 reports observations; callers must inspect readiness, lifecycle,
each check, the version, and runtime identity before accepting a startup.

```sh
curl -H "X-BSM-Readiness-Token: <readiness_token_from_control_json>" \
  http://127.0.0.1:11325/api/health
```

Both the immediate socket peer and the effective client must be loopback
addresses. Forwarded headers cannot turn a remote peer into a local one. Use the
loopback address in the control record directly, without a proxy. The credential
does not authorize shutdown, runtime administration, or other application APIs. Existing user bearer/cookie
authentication on `/api/health` remains available, including for remote clients.
If a readiness header is supplied, it must be valid even when a user is logged in.

Supervisors should verify control-record ownership, PID/process generation and
configuration identity before using its credentials, refuse redirects, and reread
identity after a health request.
