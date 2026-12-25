# Web runtime and graceful shutdown

The web host owns a single Uvicorn server and a `WebRuntime` controller. Core
application cleanup remains in AppContext's FastAPI lifespan: drain requests,
quiesce producers, drain managed operations, stop Bedrock servers and drain
process workers, unload plugins, flush player identities, drain events, close
WebSockets, flush state, close diagnostics, and close the database. CLI hosting
calls the web subsystem directly; hosting configuration and runtime responses
use typed Pydantic models.

## HTTP control

Clients with `runtime:read` (administrators by default) can inspect `GET /api/runtime` (`get_web_runtime`), and clients with `runtime:shutdown` can submit an
empty JSON object (`{}`) to `POST /api/runtime/shutdown` (`shutdown_web_runtime`). The
shutdown response is HTTP **202**, with the instance ID, PID, stopping phase and
reason. It confirms acceptance, not completed cleanup. The response is sent
before signalling Uvicorn to exit; Uvicorn then drains requests and runs lifespan
cleanup. Duplicate shutdown requests preserve the original reason. New API
mutations receive HTTP 503 once shutdown is accepted.

```sh
curl -H "Authorization: Bearer bsm_it_your_token" http://127.0.0.1:11325/api/runtime
curl -X POST http://127.0.0.1:11325/api/runtime/shutdown \
  -H "Authorization: Bearer bsm_it_your_token" \
  -H "Content-Type: application/json" -d '{}'
```

An ASGI app hosted without BSM's runtime controller returns HTTP 503 for runtime
control. Embedders can use `create_server(context, options, runtime)` or attach an
exit callback to an injected `WebRuntime`. Run one application worker per
configuration directory.

## Local CLI control

```sh
bedrock-server-manager web start --mode direct --host 127.0.0.1 --port 11325
bedrock-server-manager web start --mode detached
bedrock-server-manager web health
bedrock-server-manager web stop --timeout 180
```

Detached startup waits up to 30 seconds for `web_server.control.json` and HTTP `200` from `/api/info` (distinct from `web health`, which probes `/api/health`) and reports failure if its child exits.
The hosting process owns `runtime/web_server.pid`, `runtime/web_server.control.json` and an OS-held
lock (`runtime/web_server.lock`) under `<config_dir>`. Runtime records are written atomically and removed after cleanup, including
startup failures. A second host using the same configuration is rejected.

The control record contains separate random per-instance shutdown and readiness credentials. POSIX
records have owner-only permissions; Windows records inherit the configuration
directory's ACL. Protect that directory as you would other application credentials.
The shutdown credential authorizes only the shutdown route. The readiness
credential authorizes only the health route described below. Neither
credential is returned by an HTTP endpoint; both rotate at every runtime start.

`web stop` uses this credential, waits for the owner's control record to disappear,
and retains records if graceful stop fails. `--force` permits verified process
termination as a fallback, including legacy PID-only installations. Normal stops
work on Windows without calling TerminateProcess. Force can interrupt cleanup.

`--debug` enables Uvicorn debug logging. It does not start an automatic reload
supervisor. Trusted forwarding sources are configured by `web.forwarded_allow_ips`
(default `127.0.0.1`); configure your reverse proxy's address if needed.

## Service supervision

Service definitions preserve the selected configuration/data directories; database
configuration belongs in that configuration directory.

Generated systemd units use `Restart=on-failure`, normal SIGTERM handling, and a
180-second stop allowance. A clean HTTP shutdown exits successfully and stays
stopped without disabling autostart. Increase the service deadline if you
configure longer application stage deadlines.

Windows SCM stops signal the same runtime and wait for cleanup. Intentional HTTP
shutdown also returns through the service host normally. Runtime failures are
reported as service failures; a stop requested during startup is retained.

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
