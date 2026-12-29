# Real-time WebSockets and log streaming

BSM exposes a single multiplexed WebSocket endpoint at `/api/v1/ws` for live server telemetry, application metrics, health/diagnostics snapshots, log streaming, background task progress, and event notifications.

## Connecting and authenticating

1. Open a WebSocket connection to `ws://<host>:<port>/api/v1/ws` (or `wss://<host>/api/v1/ws` behind TLS). Clients can discover the active WebSocket URL via `GET /api/versions`. *(During the 4.2.x release cycle, the historical `/ws` path remains accepted as a deprecated compatibility alias to `/api/v1/ws`.)*
2. Authenticate on the **first message** within **5 seconds** of connecting (otherwise the connection is closed with code `1008`):
   - **Bearer / integration token (`bsm_it_...`):**
     ```json
     {"action": "authenticate", "token": "<jwt_or_bsm_it_token>"}
     ```
   - **Bearer header:** send `Authorization: Bearer bsm_it_...` (or a session bearer) with the WebSocket upgrade, then send `{"action": "authenticate"}`. Do not also send a frame token. Invalid explicit headers never fall back to cookies. Integration tokens must always be passed via frame `token` or the `Authorization` header.
   - **Same-origin browser session (HttpOnly cookie):**
     ```json
     {"action": "authenticate"}
     ```
3. Upon successful authentication, the server replies with `{"status": "success", "message": "Authenticated successfully"}`. Accounts required to enroll MFA (`mfa_enrollment_required`) are closed with code `1008`.
4. Subscribe or unsubscribe to topics at any time:
   ```json
   {"action": "subscribe", "topic": "resource-monitor:survival"}
   {"action": "unsubscribe", "topic": "resource-monitor:survival"}
   ```

## Available topics

| Topic pattern | Required permission | Payload `type` | Description |
|---|---|---|---|
| `event:<event_name>` | Authenticated (restricted principals limited to server lifecycle/player events filtered by `servers:read`) | `event` | Real-time notifications for public application and server lifecycle events with top-level `EventEnvelope` fields (see [Event catalog](../plugins/plugin_events.md)) |
| `ws_event:<event_name>` | Unrestricted authenticated user | `ws_event` | Custom broadcast events (`{"type": "ws_event", "event": "<event_name>", "topic": "ws_event:<event_name>", "data": ...}`) |
| `resource-monitor:<server_name>` | `servers:read` on `<server_name>` | `resource_update` | Per-server process CPU, memory, PID, and uptime samples (direct subscribe required) |
| `application-metrics` | `runtime:metrics` (unrestricted) | `resource_update` | Host and BSM process CPU, memory, disk I/O, network rates, and event-loop delay (`MetricsSample`, direct subscribe required) |
| `health` / `application-health` | `health:read` | `health_update` | Live application readiness and health snapshot (replayed on subscribe; direct subscribe required) |
| `diagnostics` | `diagnostics:read` (unrestricted) | `diagnostic_update` | Full `DiagnosticSnapshot` pushes (replayed on subscribe; direct subscribe required) |
| `diagnostics:summary` | `diagnostics:read` (unrestricted) | `diagnostic_summary` | Compact `DiagnosticSummary` pushes (replayed on subscribe; direct subscribe required) |
| `access-policy` | `account:read` | `policy_changed` / access updates | Access policy change notifications |
| `server_log:<server_name>` | `servers:logs` on `<server_name>` | `log_update` | Live stdout/console log chunks for `<server_name>` (initial snapshot + incremental byte-range chunks) |
| `app_log` (or `app_logs`) | `application:logs` | `log_update` | Live BSM application log chunks (initial snapshot + incremental byte-range chunks) |
| `task:<task_id>` | Task owner (`tasks:read` + matching user/token/server scope) | `task_update` | Background task status, message, result, error, `epoch`, and `revision` updates |
| `*` (wildcard) | Unrestricted authenticated user only | Varies | Receives general broadcast topics authorized for the user (excludes high-frequency telemetry/health/diagnostics topics and is denied to integration tokens and server-restricted accounts) |

### Restricted principals and wildcard rules

- **Integration tokens (`bsm_it_...`) and server-restricted accounts** are denied wildcard `*`, `ws_event:*`, and non-server `event:*` topics (`"Topic access denied"`). For `event:*`, they may subscribe only to the eight server events (`after_server_status_change`, `after_server_start`, `after_server_stop`, `before_server_stop`, `after_delete_server_data`, `after_server_update`, `after_server_install`, `after_server_players_change`), filtered per message by `servers:read` on `server_name`.
- **Direct-subscribe telemetry topics:** `application-metrics`, `resource-monitor:<server_name>`, `health`, `application-health`, `diagnostics`, and `diagnostics:summary` do not deliver to `*` subscribers; clients must subscribe directly to receive them.

### Telemetry deduplication and initial snapshots

To avoid unnecessary traffic over idle connections:

- **Initial snapshot on subscribe:** Subscribing directly to `application-metrics`, `resource-monitor:<server_name>`, `health`/`application-health`, `diagnostics`, or `diagnostics:summary` immediately sends the latest sample/snapshot to that subscriber.
- **Unchanged-broadcast suppression:** Subsequent broadcasts are emitted only when the normalized payload changes (excluding volatile fields such as `timestamp`, `epoch`, `revision`, `uptime_seconds`, `loop_lag_ms`, and observation ages; per-server `cpu_percent` and `memory_mb` are rounded to 1 decimal place), or on a health transition. Periodic no-op heartbeat broadcasts are suppressed.

### Log history over HTTP (`GET /api/v1/logs/history`)

Before or alongside subscribing to `server_log:<server_name>` or `app_log`, clients can paginate backward through the active log file using `GET /api/v1/logs/history`:

- **Query parameters:**
  - `topic` (**required**): `server_log:<server_name>` (requires `servers:logs` on `<server_name>`) or `app_log` / `app_logs` (requires `application:logs`).
  - `before` (optional non-negative integer): Byte offset to read backward from (up to 64 KiB UTF-8 page per request).
  - `file_id` (optional string): Active file identity returned by the previous page. If the underlying log file rotates while paginating, BSM returns HTTP **409 Conflict** (`"Log file changed; reload the viewer."`) so the client can reload from the current file.
- **Response (`LogHistoryPage`):** `{"data": "...", "start": 0, "end": 4096, "file_id": "...", "has_more": false}`.

```sh
curl -H "Authorization: Bearer bsm_it_your_token" \
  "http://127.0.0.1:11325/api/v1/logs/history?topic=server_log:survival"
```

### Control frames and connection lifecycle

When an account's permissions, credentials, or session validity change while connected:

- **`{"type": "access_changed"}`:** Sent when account permissions or per-server grants change; deliveries on newly unauthorized topics are suppressed and inbound requests to them return `"Topic access denied"`. Also sent right before closing with code `1008` when a session, token, role, or account is revoked or disabled.
- **`{"type": "policy_changed", "policy_revision": "<rev>"}`:** Emitted on outbound delivery when the global access policy revision changes.
- **`{"type": "credentials_changed"}` / `{"type": "security_event", ...}`:** Notifies an owner's interactive sessions (`sessions:manage`) when integration tokens or account security events change.
- **Close code `1008` (Policy Violation):** Sent when authentication fails, times out, MFA enrollment is required, or the backing session/user/token is disabled or revoked.
- **Close code `1001` (Going Away):** Sent during graceful BSM web server shutdown.
- **Outbound queue limit (`web.outbound_queue_limit`):** Outbound sends are serialized per client with a bounded queue (default `64` messages, configurable from `1` to `10000`). If a slow client falls behind, the newest excess send is dropped rather than blocking other clients.
- **Connection and subscription caps:** The WebSocket manager enforces a maximum of `1024` concurrent active connections and `128` subscribed topics per client connection to bound memory and fan-out work.

## Request / response data providers

Clients can query registered real-time data providers over `/api/v1/ws` using `action: "request"` (or `"request_data"`):

```json
{
    "action": "request",
    "topic": "my_plugin:status",
    "data": {"server_name": "survival"},
    "request_id": "req-101"
}
```

The server invokes the provider registered for `topic` and replies directly to the requesting connection:

```json
{
    "status": "success",
    "type": "response",
    "topic": "my_plugin:status",
    "request_id": "req-101",
    "data": {"connected": true}
}
```

Plugin authors register custom topic providers with `@data_provider("my_plugin:status")` on `PluginBase` and broadcast messages with `self.api.websocket.websocket_broadcast` or `websocket_send_to_user`. Because `@data_provider` registers the topic string verbatim, prefix plugin topics with `<plugin_name>:`. See [Write a plugin](../developer/plugins/introduction.md#diagnostic-and-websocket-data-providers) and the [WebSocket API reference](../plugins/api/websocket.md).

### Task Manager topics

The Task Manager automatically pushes `task_update` frames to the owning user's matching active connections as background tasks transition. Clients can also send `{"action": "subscribe", "topic": "task:<task_id>"}` to immediately replay the latest snapshot (useful when fast tasks finish before the client registers a handler). Task topics are strictly restricted to the owning user/token scope (`tasks:read`); there is no cross-user administrator bypass.

```json
{
    "type": "task_update",
    "topic": "task:{task_id}",
    "data": {
        "id": "task-id",
        "status": "running",
        "message": "Task is running.",
        "result": null,
        "error": null,
        "epoch": "7a8b9c0d-...",
        "revision": 42
    }
}
```

- `type`: Always `task_update`.
- `topic`: `task:{task_id}`.
- `data`: `TaskSnapshot` containing `id`, `status` (`queued`, `running`, `completed`, `failed`, `cancelling`, or `cancelled`), `message`, `result`, `error` (safe structured error when failed, otherwise `null`), `epoch`, and `revision`.

## State ordering across HTTP and WebSockets

Core state messages include `epoch` (a backend-process UUID) and `revision`
(a positive, monotonically increasing, JavaScript-safe integer). Compare revisions
only for the same resource and epoch. Equal revisions describe the same captured
state and may be ignored as duplicates. An epoch change requires clearing ordering
watermarks and fetching fresh snapshots; UUID epochs are not sortable. A delayed
message from a retired connection must not switch the client back to its old epoch.

Task HTTP snapshots and `task_update.data` contain the same stored revision for
that task transition. Repeated polling does not advance it. Fleet HTTP responses
and each server entry, individual server summaries and running-status responses,
process-info HTTP responses, and `resource_update.data`
also carry revisions. Plugin event envelopes carry them at the top level, covering
server lifecycle and player changes without altering plugin callback arguments.

Observation revisions are reserved before asynchronous reads; event revisions are
reserved before plugin callbacks and socket delivery. A slow earlier read or
callback therefore cannot become newer merely because its response arrives later.
These are ordering tokens, not database transaction revisions: fleet reads are
not atomic snapshots of every server. Fields are optional in model constructors
for compatibility with existing producers, but the core paths above supply them.

The sequence is process-local and does not synchronize independent web workers.
A shared persistent revision authority would be required for a multi-process
state service. Arbitrary plugin WebSocket payloads and log streams are unchanged.

## Application performance metrics

Clients with `runtime:metrics` can read `GET /api/v1/metrics` (`get_application_metrics`) or (for unrestricted accounts) subscribe directly to `application-metrics`. The core application sampler publishes `resource_update` frames with a `MetricsSample` in `data`, including its `epoch` and `revision`. HTTP returns `status`, `latest`, `history`, `interval_seconds`, `history_limit`, `epoch`, and `revision` using the same samples.

Samples are collected at `monitoring.app_metrics_interval_sec` (default `3` seconds, configurable `1`–`3600`). The application keeps the latest 180 samples in memory; history resets on restart. Application CPU is process CPU and can exceed 100% across cores. Memory is measured in MiB (displayed as MB in the UI); host memory and host I/O describe the whole machine. Network and disk rates use KiB/s. First-sample rates and inaccessible measurements are `null` rather than fabricated zeros. Event-loop delay measures how late the sampler resumes after its scheduled sleep, not request latency.
