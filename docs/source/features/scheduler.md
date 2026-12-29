# Schedule automated tasks

BSM includes a persistent, timezone-aware, multi-target scheduler for recurring server backups, archive verification, retention pruning, server lifecycle operations, updates, console commands, world maintenance, global system maintenance, and plugin-provided tasks.

Configure schedules on the **Scheduler** page in the web interface or with `bsm-cli scheduler` commands. Administrator access (`scheduler:read` / `scheduler:manage` / `scheduler:delete`) is required to inspect, create, modify, or trigger schedules.

Treat `scheduler:manage` as privileged automation authority. Application-owned jobs run with application authority rather than the creator's other token scopes. Revoking a token does not delete schedules it created; pause or remove unwanted schedules explicitly. Server-restricted principals cannot manage this installation-wide scheduler.

## Create and manage schedules

1. Open **Scheduler** as an administrator and select **Add schedule**.
2. Enter a **Schedule ID** using letters, digits, underscores, dots, or hyphens (`1–100` characters, no spaces), such as `nightly-backups` or `sync-marketplace`.
3. Choose a **Task** from the unified task registry.
4. Select explicit **Targets** when required by the task (targetless system tasks hide the target selector).
5. Configure any task-specific options (rendered automatically from the task's schema).
6. Choose the daily **Time** (`HH:MM` in 24-hour format), **Timezone** (IANA region), active **Weekdays**, **Catch up missed run**, and the **Execution Policy** (`mode`, `delay_seconds`, optional `max_concurrency`, `continue_on_failure`, and `overlap_policy`).
7. Save the schedule. In the Web UI, newly created schedules start **paused** (`enabled: false`) unless explicitly enabled so you can review settings or test with **Run now** before activating recurring runs.

Schedules, execution groups, and per-target attempt states persist in the database across BSM restarts.

### CLI schedule management

```console
bsm-cli scheduler list
bsm-cli scheduler list --server-name survival
bsm-cli scheduler save nightly-backup --task backup:create --server survival --server creative --mode staggered --delay 300 --time 03:00 --timezone America/Los_Angeles --enabled
bsm-cli scheduler control nightly-backup run-now --yes
bsm-cli scheduler groups nightly-backup
bsm-cli scheduler group <group_id>
bsm-cli scheduler control-group <group_id> pause
bsm-cli scheduler control-group <group_id> resume
bsm-cli scheduler control-group <group_id> cancel --yes
bsm-cli scheduler retry-group <group_id>
bsm-cli scheduler remove nightly-backup
```

## Built-in scheduled tasks

All built-in tasks use a `<domain>:<action>` identifier.

| Task | Target Model | Options | Server Lock | Behavior |
|---|---|---|---|---|
| `backup:create` | `servers` | `encrypted`, `mode`, `components`, `stop_start_server` | Yes | Create a `.bsmbackup` snapshot archive for each selected server. |
| `backup:verify` | `servers` | `minimum_age_hours` (`0–8760`, default `168`) | Yes | Verify unverified or stale snapshot archives per selected server. |
| `backup:prune` | `servers` | None | Yes | Prune old backups per selected server according to retention policies. |
| `server:start` | `servers` | None | Yes | Start each selected Bedrock server. |
| `server:stop` | `servers` | None | Yes | Gracefully stop each selected Bedrock server. |
| `server:restart` | `servers` | None | Yes | Restart each selected Bedrock server. |
| `server:update` | `servers` | None | Yes | Check for and install Bedrock server updates per selected server. |
| `server:send_command` | `servers` | `command` (`str`, required) | No | Send a console command to each selected running server. |
| `world:export` | `servers` | None | Yes | Export the active server world to a `.mcworld` archive per selected server. |
| `world:reset` | `servers` | None | Yes | Reset the active server world directory per selected server. |
| `player:scan` | None (Global) | None | No | Scan server logs to discover and update known player records in the database. |
| `system:prune_downloads` | None (Global) | `directory` (`"stable" \| "preview" \| null`), `keep_count` | No | Prune older downloaded Bedrock installer archives in the global download cache. |
| `system:sync_marketplace_sources` | None (Global) | `force` (`bool`, default `false`) | No | Sync all enabled BSM Marketplace catalog sources. |

### Plugin-provided tasks and custom target adapters

Plugins can register scheduled tasks (`@scheduled_task`) and custom resource adapters (`@target_adapter`) under their plugin namespace. If a plugin is disabled or unloaded, existing schedules remain stored and appear as **Unavailable** until the plugin is re-enabled. See [Scheduled tasks in plugins](../developer/plugins/scheduled_tasks.md).

## Execution strategies, failure handling, and overlaps

Each schedule configures an `execution` policy:

- **`mode`:**
  - `parallel` (default): Launch all targets concurrently up to `max_concurrency` and the global concurrency cap.
  - `sequential`: Execute one target at a time in order, waiting `delay_seconds` after each target completes before starting the next.
  - `staggered`: Launch targets at fixed `delay_seconds` intervals (`t + i * delay_seconds`) up to `max_concurrency` and the global cap.
- **`delay_seconds` (`0–86400`):** Post-completion delay (`sequential`) or launch interval (`staggered`), persisted via `not_before` timestamps so timing survives BSM restarts.
- **`max_concurrency`:** Optional per-schedule concurrency cap (always bounded by `scheduler.max_concurrent_servers`).
- **`continue_on_failure` (`bool`, default `true`):** When `false`, a terminal target failure marks unstarted pending targets `skipped` while allowing already in-flight targets to finish safely.
- **`overlap_policy`:** Evaluated at the schedule level to control how multiple execution groups for the same schedule interact when a new occurrence becomes due while an earlier group is still active:
  - `skip` (default): Record a skipped group and skip the overlapping occurrence.
  - `queue`: Queue at most one pending next group to start after the active group finishes.
  - `allow`: Run the new execution group concurrently alongside the active group (per-server operation locks still serialize conflicting work on the same server).

> **Upgrading from 4.1.x:** The legacy `stagger_minutes` schedule option was removed in 4.2.0 and is dropped during database migration. To stagger multi-target launches, set `execution.mode` to `"staggered"` and configure `execution.delay_seconds`.

## Timezones and daylight saving time

Set the default application timezone in **Global Settings → General** (`general.timezone`, default `UTC`) using an IANA timezone name such as `America/Los_Angeles` or `Europe/London`.

- **Repeated hours (fall back):** Runs once on the first occurrence (`fold=0`).
- **Skipped hours (spring forward):** Shifts forward across the gap rather than dropping the occurrence.
- **Host independence:** UTC execution instants are computed directly from each schedule's saved IANA timezone.

## Execution groups, crash recovery, and Retry Failed

Each scheduled or manual trigger creates an **Execution Group** with one child **Target Execution** per expanded target unit:

- **Per-target retries:** Failed scheduled targets retry up to 3 times with exponential backoff (2m, 4m) within 24 hours without affecting sibling targets.
- **Startup crash recovery:** On restart, `completed` targets remain untouched, `pending` targets resume automatically (honoring persisted `not_before` timestamps), and `running` targets are reconciled (if the task provides a `reconcile_handler`) or marked `interrupted` for automatic retry.
- **Execution group controls:** Active or paused execution groups can be paused, resumed, or cancelled (`POST /api/v1/scheduler/groups/{group_id}/action`, Web UI group actions, or `bsm-cli scheduler control-group`) independently of pausing the parent schedule. Pausing a group stops further targets from dispatching while letting in-flight targets finish; cancelling a group stops in-flight targets and marks remaining pending targets `cancelled`.
- **Manual Retry Failed:** Retrying a partial, failed, or cancelled group (`POST /api/v1/scheduler/groups/{group_id}/retry`, UI **Retry Failed**, or `bsm-cli scheduler retry-group`) resumes the same execution group in-place using its immutable task and options snapshot: `failed`, `interrupted`, `cancelled`, and fail-stop `skipped` targets reset to `pending` with an incremented `retry_count`, while `completed` targets are never re-run.

### Concurrency and polling settings

| Setting | Default | Range | Purpose |
|---|---|---|---|
| `scheduler.max_concurrent_servers` | `4` | `1–32` | Maximum number of target executions running concurrently across the scheduler |
| `scheduler.poll_interval_seconds` | `60` | `1–60` | Maximum interval between scheduler loop evaluations |
| `scheduler.max_fan_out` | `250` | `1–5000` | Maximum number of expanded target units allowed per schedule execution |
