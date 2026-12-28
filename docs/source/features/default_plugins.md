# Bundled plugins

BSM ships built-in plugins for common server lifecycle and maintenance automation. Check the plugin management view for enabled state and settings; optional policies should match your installation's needs.

| Plugin | Default | Behavior |
|---|---|---|
| Autostart (`autostart_plugin`) | Enabled | Starts servers configured for autostart during application startup |
| Backup on start (`backup_on_start`) | Disabled | Defaults to world-only protection before starting; contents and encryption are configurable, and its failure policy can cancel startup |
| Update before start (`update_before_start`) | Enabled | Checks updates for servers configured for autoupdate |
| Server lifecycle notifications (`server_lifecycle_notifications`) | Enabled | Warns connected players before stop, update, or delete operations and waits configured settle delays |
| World operation notifications (`world_operation_notifications`) | Enabled | Warns connected players before world export, import, or reset operations |
| Auto reload configuration (`auto_reload_config`) | Enabled | Sends supported Bedrock reload commands after access-file changes |

Content upload and download are built-in core endpoints (`/api/v1/content/...`), not plugins.

## Review automation before maintenance

Backup-on-start and update-before-start run as hooks. Inspect their settings and logs to understand what happens before a start operation. A successful start does not by itself prove every optional backup succeeded.

Notification delays are part of the operation's timeline, not the game process's termination policy. Configure lifecycle and service deadlines to allow intentional delays and cleanup.

See [plugin management](../plugins/introduction.md) for installation/reload and [plugin development](../developer/plugins/introduction.md) for hook contracts.

## Backup reuse within an operation

Update-before-start runs before backup-on-start. If an update creates a complete
backup, backup-on-start can reuse it within that same operation sequence rather
than create another copy. Only finished backups for the same server covering the
plugin's requested contents qualify. World-only captures cannot satisfy a
full-directory request; full-directory captures can cover a world-only request.
Failed, partial, skipped, active, incomplete-scope, or unrelated backups do not
suppress required work.

The backup-on-start setting `reuse_sequence_backup` defaults to `true`. A reused
pre-update backup preserves the installation before updating. Set it to `false`
if you also want a separate snapshot after updating and before launch. Independent
later starts require their own backup. `require_complete_backup` continues to
control cancellation when a required pre-start backup cannot complete.

Starting an already-running server skips pre-start automation. Restarts triggered inside an update, a backup with `stop_start_server: true`, or a backup restore skip redundant automatic update checks and pre-start backups. Logs explain when a qualifying backup is reused.

See [the backup and restore guide](backups.md#back-up-before-starting-minecraft)
for content modes, encryption overrides and pre-start timing.

## Bundled plugin settings reference

Configure these plugins under **Plugins → Plugin Settings** in the Web UI.

### `server_lifecycle_notifications`

Broadcasts in-game `say` warnings when players are connected before stopping (`before_server_stop`), updating (`before_server_update`), or deleting (`before_delete_server_data`) a running server, and applies configurable settle delays around stops and starts:

| Setting | Default | Range | Description |
|---|---|---|---|
| `stop_warning_delay` | `3` | `0`–`300` | Seconds to warn connected players before stopping a server (skipped when no players are online) |
| `post_stop_settle_delay` | `1` | `0`–`60` | Seconds to wait after a server stops (`after_server_stop`) for resources to settle |
| `post_start_settle_delay` | `1` | `0`–`60` | Seconds to wait after a server starts (`after_server_start`) for initialization |

### `world_operation_notifications`

Broadcasts in-game `say` warnings to connected players before world export, import, or reset operations (skipped when no players are online):

| Setting | Default | Range | Description |
|---|---|---|---|
| `notify_export` | `true` | `bool` | Warn connected players before exporting a world (`before_world_export`) |
| `notify_import` | `true` | `bool` | Warn connected players before importing a world (`before_world_import`) |
| `notify_reset` | `true` | `bool` | Warn connected players before resetting a world (`before_world_reset`) |

### `autostart_plugin`, `update_before_start`, and `auto_reload_config`

`autostart_plugin` and `update_before_start` do not use plugin-wide settings tables; instead, they read each server's per-server **Autostart** (`settings.autostart`) and **Autoupdate** (`settings.autoupdate`) toggles configured on the server's settings page. Similarly, `auto_reload_config` automatically triggers console reloads on allowlist and permission updates whenever the plugin is enabled and requires no plugin settings.
