# Available plugin events

> _Generated from registered core contracts._

---
This list contains all core application events available to plugins.
You can listen to these events using the `@app_event("event_name")` decorator.
If an event is **Cancellable**, you can access `kwargs['event']` (which is a `CancellableEvent` object) and call `event.cancel(reason)` to halt the core operation.

## `after_add_global_ban`
**Description:** Triggered after 'add_global_ban'. Adds or updates a batch of players on the global (all-server) ban list.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("after_add_global_ban")
async def some_function(self, request, players, actor_user_id, actor_username, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddGlobalBanRequest` |
| `players` | `list[bedrock_server_manager.models.ban.BanPlayerPayload]` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `result` | `AddGlobalBanResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_add_server_ban`
**Description:** Triggered after 'add_server_ban'. Adds or updates a batch of players on the server ban list.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_add_server_ban")
async def some_function(self, request, players, server_name, actor_user_id, actor_username, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddServerBanRequest` |
| `players` | `list[bedrock_server_manager.models.ban.BanPlayerPayload]` |
| `server_name` | `str` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `result` | `AddServerBanResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_addon_disable`
**Description:** Triggered after 'disable_addon'. Disables one or more active addons for a server's active world, preserving files.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_addon_disable")
async def some_function(self, request, addons, stop_start_server, restart_only_on_success, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `DisableAddonRequest` |
| `addons` | `list[bedrock_server_manager.models.addon.AddonActionItem]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `result` | `DisableAddonResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_addon_enable`
**Description:** Triggered after 'enable_addon'. Enables one or more disabled addons for a server's active world.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_addon_enable")
async def some_function(self, request, addons, stop_start_server, restart_only_on_success, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `EnableAddonRequest` |
| `addons` | `list[bedrock_server_manager.models.addon.AddonActionItem]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `result` | `EnableAddonResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_addon_import`
**Description:** Triggered after 'import_addon'. Installs one or more addons to a specified Bedrock server in a single batch.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_addon_import")
async def some_function(self, request, server_name, addon_file_paths, stop_start_server, restart_only_on_success, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ImportAddonRequest` |
| `server_name` | `str` |
| `addon_file_paths` | `list[str]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `result` | `ImportAddonResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_addon_reorder`
**Description:** Triggered after 'reorder_addons'. Reorder the active addons for a server's active world.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_addon_reorder")
async def some_function(self, request, pack_type, uuids, stop_start_server, restart_only_on_success, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ReorderAddonsRequest` |
| `pack_type` | `Literal['behavior', 'resource']` |
| `uuids` | `list[str]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `result` | `ReorderAddonsResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_addon_subpack_update`
**Description:** Triggered after 'update_subpack'. Updates the active subpack for an addon on a server's active world.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, pack_uuid`

### Listener Signature:
```python
@app_event("after_addon_subpack_update")
async def some_function(self, request, pack_uuid, pack_type, subpack_name, stop_start_server, restart_only_on_success, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UpdateSubpackRequest` |
| `pack_uuid` | `str` |
| `pack_type` | `Literal['behavior', 'resource']` |
| `subpack_name` | `str` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `result` | `UpdateSubpackResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_addon_uninstall`
**Description:** Triggered after 'uninstall_addon'. Uninstalls one or more addons for a server's active world, deleting their files.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_addon_uninstall")
async def some_function(self, request, addons, stop_start_server, restart_only_on_success, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UninstallAddonRequest` |
| `addons` | `list[bedrock_server_manager.models.addon.AddonActionItem]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `result` | `UninstallAddonResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_allowlist_change`
**Description:** Triggered after 'remove_from_allowlist'. Remove a batch of players from the server's allowlist.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_allowlist_change")
async def some_function(self, request, players, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddToAllowlistRequest | RemoveFromAllowlistRequest` |
| `players` | `list[bedrock_server_manager.models.allowlist.AllowlistPlayerPayload] | list[str]` |
| `server_name` | `str` |
| `result` | `AddToAllowlistResponse | RemoveFromAllowlistResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_backup`
**Description:** Triggered after 'create_server_backup'. Capture one coherent, optionally encrypted server archive.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_backup")
async def some_function(self, request, server_name, encrypted, stop_start_server, purpose, schedule_slot, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `CreateSnapshotRequest` |
| `server_name` | `str` |
| `encrypted` | `bool | None` |
| `stop_start_server` | `bool` |
| `purpose` | `Literal['manual', 'scheduled', 'pre_start', 'pre_update']` |
| `schedule_slot` | `str | None` |
| `result` | `CreateSnapshotResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_command_send`
**Description:** Triggered after 'send_command'. Sends a command to a running Bedrock server.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, command`

### Listener Signature:
```python
@app_event("after_command_send")
async def some_function(self, request, command, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SendCommandRequest` |
| `command` | `str` |
| `server_name` | `str` |
| `result` | `SendCommandResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_delete_server_data`
**Description:** Triggered after 'delete_server_data'. Delete all data associated with a Bedrock server.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_delete_server_data")
async def some_function(self, request, server_name, stop_if_running, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `DeleteServerDataRequest` |
| `server_name` | `str` |
| `stop_if_running` | `bool` |
| `result` | `DeleteServerDataResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_packet_limit_config_change`
**Description:** Triggered after 'set_packet_limit_config'. Validate and update ``packetlimitconfig.json`` for a server.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_packet_limit_config_change")
async def some_function(self, request, server_name, config, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPacketLimitConfigRequest` |
| `server_name` | `str` |
| `config` | `PacketLimitConfig` |
| `result` | `SetPacketLimitConfigResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_permission_change`
**Description:** Triggered after 'set_permissions'. Set permission levels for a batch of players on a given server.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_permission_change")
async def some_function(self, request, players, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPermissionsRequest` |
| `players` | `list[bedrock_server_manager.models.permissions.PlayerPermissionPayload]` |
| `server_name` | `str` |
| `result` | `SetPermissionsResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_permission_remove`
**Description:** Triggered after 'remove_permissions'. Remove permission entries for a batch of players on a given server.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_permission_remove")
async def some_function(self, request, players, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RemovePermissionsRequest` |
| `players` | `list[str]` |
| `server_name` | `str` |
| `result` | `RemovePermissionsResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_banned`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, xuid, player_name`

### Listener Signature:
```python
@app_event("after_player_banned")
async def some_function(self, action, player_name, xuid, player_id, server_name, is_global, reason, expires_at, actor_username, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `action` | `Literal['ban', 'unban', 'kick', 'warn', 'dispute', 'void', 'restore']` |
| `player_name` | `str` |
| `xuid` | `str | None` |
| `player_id` | `int | None` |
| `server_name` | `str | None` |
| `is_global` | `bool` |
| `reason` | `str | None` |
| `expires_at` | `str | None` |
| `actor_username` | `str | None` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_db_scan`
**Description:** Triggered after 'scan_and_update_player_db'. Scans all server logs to discover and save player data.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("after_player_db_scan")
async def some_function(self, request, include_allowlist, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ScanAndUpdatePlayerDbRequest` |
| `include_allowlist` | `bool` |
| `result` | `ScanAndUpdatePlayerDbResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_group_changed`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `group_id`

### Listener Signature:
```python
@app_event("after_player_group_changed")
async def some_function(self, action, group_id, group_name, member_ids, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `action` | `Literal['created', 'updated', 'deleted', 'members_changed', 'applied']` |
| `group_id` | `int` |
| `group_name` | `str` |
| `member_ids` | `list[int]` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_kicked`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, xuid, player_name`

### Listener Signature:
```python
@app_event("after_player_kicked")
async def some_function(self, action, player_name, xuid, player_id, server_name, is_global, reason, expires_at, actor_username, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `action` | `Literal['ban', 'unban', 'kick', 'warn', 'dispute', 'void', 'restore']` |
| `player_name` | `str` |
| `xuid` | `str | None` |
| `player_id` | `int | None` |
| `server_name` | `str | None` |
| `is_global` | `bool` |
| `reason` | `str | None` |
| `expires_at` | `str | None` |
| `actor_username` | `str | None` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_moderation_update`
**Description:** Triggered after 'update_player_moderation_event'. Update the resolution status (``active``, ``disputed``, ``voided``) of a player moderation event.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `player_id, event_id`

### Listener Signature:
```python
@app_event("after_player_moderation_update")
async def some_function(self, request, status, resolution_note, player_id, event_id, actor_user_id, actor_username, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UpdatePlayerModerationRequest` |
| `status` | `Literal['active', 'disputed', 'voided']` |
| `resolution_note` | `str | None` |
| `player_id` | `int` |
| `event_id` | `int` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `result` | `UpdatePlayerModerationResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_moderation_updated`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `player_id, event_id`

### Listener Signature:
```python
@app_event("after_player_moderation_updated")
async def some_function(self, event_id, player_id, player_name, xuid, action, status, resolution_note, resolved_by, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `event_id` | `int` |
| `player_id` | `int | None` |
| `player_name` | `str` |
| `xuid` | `str | None` |
| `action` | `Literal['ban', 'unban', 'kick', 'warn', 'dispute', 'void', 'restore']` |
| `status` | `Literal['active', 'disputed', 'voided']` |
| `resolution_note` | `str | None` |
| `resolved_by` | `str | None` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_renamed`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `xuid`

### Listener Signature:
```python
@app_event("after_player_renamed")
async def some_function(self, xuid, old_name, new_name, changed_at, synced_servers, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `xuid` | `str` |
| `old_name` | `str` |
| `new_name` | `str` |
| `changed_at` | `str` |
| `synced_servers` | `list[str]` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_unbanned`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, xuid, player_name`

### Listener Signature:
```python
@app_event("after_player_unbanned")
async def some_function(self, action, player_name, xuid, player_id, server_name, is_global, reason, expires_at, actor_username, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `action` | `Literal['ban', 'unban', 'kick', 'warn', 'dispute', 'void', 'restore']` |
| `player_name` | `str` |
| `xuid` | `str | None` |
| `player_id` | `int | None` |
| `server_name` | `str | None` |
| `is_global` | `bool` |
| `reason` | `str | None` |
| `expires_at` | `str | None` |
| `actor_username` | `str | None` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_update`
**Description:** Triggered after 'update_player'. Updates an existing player's gamertag, XUID, alias, and/or notes.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `player_id`

### Listener Signature:
```python
@app_event("after_player_update")
async def some_function(self, request, name, xuid, alias, notes, player_id, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UpdatePlayerRequest` |
| `name` | `str` |
| `xuid` | `str | None` |
| `alias` | `str | None` |
| `notes` | `str | None` |
| `player_id` | `int` |
| `result` | `UpdatePlayerResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_user_link`
**Description:** Triggered after 'link_player_user'. Link or unlink a BSM user account on an existing player.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `player_id`

### Listener Signature:
```python
@app_event("after_player_user_link")
async def some_function(self, request, user_id, player_id, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `LinkPlayerUserRequest` |
| `user_id` | `int | None` |
| `player_id` | `int` |
| `result` | `LinkPlayerUserResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_warned`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, xuid, player_name`

### Listener Signature:
```python
@app_event("after_player_warned")
async def some_function(self, action, player_name, xuid, player_id, server_name, is_global, reason, expires_at, actor_username, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `action` | `Literal['ban', 'unban', 'kick', 'warn', 'dispute', 'void', 'restore']` |
| `player_name` | `str` |
| `xuid` | `str | None` |
| `player_id` | `int | None` |
| `server_name` | `str | None` |
| `is_global` | `bool` |
| `reason` | `str | None` |
| `expires_at` | `str | None` |
| `actor_username` | `str | None` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_player_warning_add`
**Description:** Triggered after 'add_player_warning'. Record an administrative warning/strike against a known player.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `player_id`

### Listener Signature:
```python
@app_event("after_player_warning_add")
async def some_function(self, request, reason, server_name, player_id, actor_user_id, actor_username, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddPlayerWarningRequest` |
| `reason` | `str` |
| `server_name` | `str | None` |
| `player_id` | `int` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `result` | `AddPlayerWarningResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_players_add`
**Description:** Triggered after 'add_players_manually'. Adds or updates player data in the database.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("after_players_add")
async def some_function(self, request, players, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddPlayersManuallyRequest` |
| `players` | `list[bedrock_server_manager.models.player.PlayerPayload]` |
| `result` | `AddPlayersManuallyResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_players_kick`
**Description:** Triggered after 'kick_players'. Kick one or more online players from a running server and log moderation events.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_players_kick")
async def some_function(self, request, players, reason, server_name, actor_user_id, actor_username, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `KickPlayersRequest` |
| `players` | `list[str]` |
| `reason` | `str | None` |
| `server_name` | `str` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `result` | `KickPlayersResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_players_merge`
**Description:** Triggered after 'merge_players'. Atomically merge a duplicate source player record into a target player record.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `source_player_id, target_player_id`

### Listener Signature:
```python
@app_event("after_players_merge")
async def some_function(self, request, target_player_id, source_player_id, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `MergePlayerRequest` |
| `target_player_id` | `int` |
| `source_player_id` | `int` |
| `result` | `MergePlayerResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_players_message`
**Description:** Triggered after 'message_players'. Send a private whisper, title, or actionbar message to online players.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_players_message")
async def some_function(self, request, players, message, mode, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `MessagePlayersRequest` |
| `players` | `list[str]` |
| `message` | `str` |
| `mode` | `Literal['tell', 'title', 'actionbar']` |
| `server_name` | `str` |
| `result` | `MessagePlayersResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_players_remove`
**Description:** Triggered after 'remove_players'. Removes one or more players from the central player database by ID.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("after_players_remove")
async def some_function(self, request, player_ids, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RemovePlayersRequest` |
| `player_ids` | `list[int]` |
| `result` | `RemovePlayersResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_players_transfer`
**Description:** Triggered after 'transfer_players'. Transfer one or more online players to another Bedrock server or host:port.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_players_transfer")
async def some_function(self, request, players, host, port, target_server, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `TransferPlayersRequest` |
| `players` | `list[str]` |
| `host` | `str | None` |
| `port` | `int | None` |
| `target_server` | `str | None` |
| `server_name` | `str` |
| `result` | `TransferPlayersResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_plugin_credentials_update`
**Description:** Managed plugin credentials were updated, generated, or deleted; contains metadata only, never secret values.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `plugin_name, action`

### Listener Signature:
```python
@app_event("after_plugin_credentials_update")
async def some_function(self, plugin_name, action, fields, status, configured, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `plugin_name` | `str` |
| `action` | `Literal['updated', 'generated', 'deleted']` |
| `fields` | `list[str]` |
| `status` | `Literal['unconfigured', 'incomplete', 'invalid', 'configured', 'corrupt']` |
| `configured` | `bool` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_plugin_settings_update`
**Description:** Triggered after 'update_plugin_settings'. No description.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("after_plugin_settings_update")
async def some_function(self, *, request, key=None, value=None, result, plugin_name=None, settings=None, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPluginSettingRequest | UpdatePluginSettingsRequest` |
| `key` | `str | None` |
| `value` | `JsonValue` |
| `result` | `SetPluginSettingResponse` |
| `plugin_name` | `str` |
| `settings` | `dict[str, JsonValue]` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_properties_change`
**Description:** Triggered after 'set_properties'. Set one or multiple server properties for a given server.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_properties_change")
async def some_function(self, request, server_name, properties_to_update, restart_after_modify, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPropertiesRequest` |
| `server_name` | `str` |
| `properties_to_update` | `dict[str, str]` |
| `restart_after_modify` | `bool` |
| `result` | `SetPropertiesResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_prune_backups`
**Description:** Triggered after 'prune_old_backups'. Prunes old backups for a server based on retention settings.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_prune_backups")
async def some_function(self, request, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `PruneOldBackupsRequest` |
| `server_name` | `str` |
| `result` | `PruneOldBackupsResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_prune_download_cache`
**Description:** Triggered after 'prune_download_cache'. Prunes old downloaded server archives (.zip) in a directory.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `download_dir, keep_count`

### Listener Signature:
```python
@app_event("after_prune_download_cache")
async def some_function(self, request, download_dir, keep_count, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `PruneDownloadCacheRequest` |
| `download_dir` | `str` |
| `keep_count` | `int | None` |
| `result` | `PruneDownloadCacheResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_remove_global_ban`
**Description:** Triggered after 'remove_global_ban'. Remove a batch of players from the global ban list by XUID.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("after_remove_global_ban")
async def some_function(self, request, players, reason, actor_user_id, actor_username, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RemoveGlobalBanRequest` |
| `players` | `list[str]` |
| `reason` | `str | None` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `result` | `RemoveGlobalBanResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_remove_server_ban`
**Description:** Triggered after 'remove_server_ban'. Remove a batch of players from the server ban list by XUID.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_remove_server_ban")
async def some_function(self, request, players, reason, server_name, actor_user_id, actor_username, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RemoveServerBanRequest` |
| `players` | `list[str]` |
| `reason` | `str | None` |
| `server_name` | `str` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `result` | `RemoveServerBanResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_restore`
**Description:** Triggered after 'recover_server_backup'. Retry an interrupted restore's recovery while preserving its journal on failure.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_restore")
async def some_function(self, *, request, server_name, backup_id=None, components=None, token=None, restart=None, stop_running=None, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RestoreSnapshotRequest | ListSnapshotsRequest` |
| `server_name` | `str` |
| `backup_id` | `str` |
| `components` | `list[Literal['server_directory', 'world', 'server.properties', 'allowlist.json', 'permissions.json', 'script_config', 'bsm_settings', 'behavior_packs', 'resource_packs', 'development_behavior_packs', 'development_resource_packs']]` |
| `token` | `str` |
| `restart` | `bool` |
| `stop_running` | `bool` |
| `result` | `RestoreSnapshotResponse | RestoreRecoveryResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_install`
**Description:** Triggered after 'install_new_server'. Installs a new server instance.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, target_version`

### Listener Signature:
```python
@app_event("after_server_install")
async def some_function(self, request, server_name, target_version, server_zip_path, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `InstallNewServerRequest` |
| `server_name` | `str` |
| `target_version` | `str` |
| `server_zip_path` | `str | None` |
| `result` | `InstallNewServerResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_player_connected`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, generation, xuid`

### Listener Signature:
```python
@app_event("after_server_player_connected")
async def some_function(self, name, xuid, server_name, generation, sequence, action, reason, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `name` | `str` |
| `xuid` | `str` |
| `server_name` | `str` |
| `generation` | `str` |
| `sequence` | `int` |
| `action` | `Literal['connected', 'disconnected']` |
| `reason` | `str` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_player_disconnected`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, generation, xuid`

### Listener Signature:
```python
@app_event("after_server_player_disconnected")
async def some_function(self, name, xuid, server_name, generation, sequence, action, reason, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `name` | `str` |
| `xuid` | `str` |
| `server_name` | `str` |
| `generation` | `str` |
| `sequence` | `int` |
| `action` | `Literal['connected', 'disconnected']` |
| `reason` | `str` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_player_first_join`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, player_id`

### Listener Signature:
```python
@app_event("after_server_player_first_join")
async def some_function(self, server_name, player_id, player_name, xuid, connected_at, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `player_id` | `int` |
| `player_name` | `str` |
| `xuid` | `str | None` |
| `connected_at` | `str` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_players_change`
**Description:** Triggered after 'update_server_player_stats'. Internal API to trigger player stat updates for websockets/plugins.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("after_server_players_change")
async def some_function(self, server_name, player_count, players, request, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `player_count` | `int` |
| `players` | `list[bedrock_server_manager.events.builtin.player.PlayerPresence] | list[bedrock_server_manager.models.common.PlayerInfo]` |
| `request` | `PlayerSnapshot | UpdateServerPlayerStatsRequest` |
| `result` | `PlayerChangeResult | UpdateServerPlayerStatsResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_ready`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, generation`

### Listener Signature:
```python
@app_event("after_server_ready")
async def some_function(self, server_name, generation, phase, ready, running, exit_code, reason, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `generation` | `str` |
| `phase` | `str` |
| `ready` | `bool` |
| `running` | `bool` |
| `exit_code` | `int | None` |
| `reason` | `str` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_runtime_change`
**Description:** Application lifecycle notification.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, generation`

### Listener Signature:
```python
@app_event("after_server_runtime_change")
async def some_function(self, server_name, generation, phase, ready, running, exit_code, reason, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `generation` | `str` |
| `phase` | `str` |
| `ready` | `bool` |
| `running` | `bool` |
| `exit_code` | `int | None` |
| `reason` | `str` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_start`
**Description:** Triggered after '_start_server'. Start a server, or report that it is already running; failures raise.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_server_start")
async def some_function(self, request, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `StartServerRequest` |
| `server_name` | `str` |
| `result` | `StartServerResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_status_change`
**Description:** Server status configuration change.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, status`

### Listener Signature:
```python
@app_event("after_server_status_change")
async def some_function(self, server_name, status, request, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `status` | `str` |
| `request` | `StatusRequest` |
| `result` | `StatusResult` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_stop`
**Description:** Triggered after 'stop_server'. Stop a server, or report that it is already stopped; failures raise.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_server_stop")
async def some_function(self, request, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `StopServerRequest` |
| `server_name` | `str` |
| `result` | `StopServerResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_server_update`
**Description:** Triggered after 'update_server'. Updates an existing server instance.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_server_update")
async def some_function(self, request, server_name, send_message, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UpdateServerRequest` |
| `server_name` | `str` |
| `send_message` | `bool` |
| `result` | `UpdateServerResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_set_plugin_status`
**Description:** Triggered after 'set_plugin_status'. Set the enabled/disabled status for a specific plugin.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `plugin_name, enabled`

### Listener Signature:
```python
@app_event("after_set_plugin_status")
async def some_function(self, request, enabled, plugin_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPluginStatusRequest` |
| `enabled` | `bool` |
| `plugin_name` | `str` |
| `result` | `SetPluginStatusResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_set_server_setting`
**Description:** Triggered after 'set_server_setting'. Writes any value to a server's specific persisted configuration
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, key`

### Listener Signature:
```python
@app_event("after_set_server_setting")
async def some_function(self, request, key, value, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetServerSettingRequest` |
| `key` | `str` |
| `value` | `JsonValue` |
| `server_name` | `str` |
| `result` | `SetServerSettingResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_setting_update`
**Description:** Triggered after 'set_global_setting'. Writes a value to the global application settings.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `key`

### Listener Signature:
```python
@app_event("after_setting_update")
async def some_function(self, request, key, value, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetGlobalSettingRequest` |
| `key` | `str` |
| `value` | `JsonValue` |
| `result` | `SetGlobalSettingResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_world_export`
**Description:** Triggered after 'export_world'. Export the server's currently active world to a .mcworld archive.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, export_dir`

### Listener Signature:
```python
@app_event("after_world_export")
async def some_function(self, request, server_name, export_dir, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ExportWorldRequest` |
| `server_name` | `str` |
| `export_dir` | `str | None` |
| `result` | `ExportWorldResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_world_import`
**Description:** Triggered after 'import_world'. Import a world from a .mcworld file, replacing the active world.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, selected_file_path`

### Listener Signature:
```python
@app_event("after_world_import")
async def some_function(self, request, server_name, selected_file_path, stop_start_server, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ImportWorldRequest` |
| `server_name` | `str` |
| `selected_file_path` | `str` |
| `stop_start_server` | `bool` |
| `result` | `ImportWorldResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `after_world_reset`
**Description:** Triggered after 'reset_world'. Resets the server's world by deleting the active world directory.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("after_world_reset")
async def some_function(self, request, server_name, result, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ResetWorldRequest` |
| `server_name` | `str` |
| `result` | `ResetWorldResponse` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `backup_activity`
**Description:** Backup capture, verification, or destination copy outcome; no credentials or file values.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, backup_id, action`

### Listener Signature:
```python
@app_event("backup_activity")
async def some_function(self, server_name, backup_id, action, status, destination, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `backup_id` | `str` |
| `action` | `Literal['capture', 'verify', 'copy', 'delete']` |
| `status` | `Literal['completed', 'failed']` |
| `destination` | `str | None` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `backup_attention`
**Description:** Deduplicated recovery readiness alert without secret values.
- **Cancellable:** No
- **Identity Keys (for re-entrancy):** `server_name, alert_id`

### Listener Signature:
```python
@app_event("backup_attention")
async def some_function(self, server_name, alert_id, message, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `alert_id` | `str` |
| `message` | `str` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_add_global_ban`
**Description:** Triggered before 'add_global_ban'. Adds or updates a batch of players on the global (all-server) ban list.
- **Cancellable:** Yes (`event.cancel()`)

### Listener Signature:
```python
@app_event("before_add_global_ban")
async def some_function(self, request, players, actor_user_id, actor_username, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddGlobalBanRequest` |
| `players` | `list[bedrock_server_manager.models.ban.BanPlayerPayload]` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_add_server_ban`
**Description:** Triggered before 'add_server_ban'. Adds or updates a batch of players on the server ban list.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_add_server_ban")
async def some_function(self, request, players, server_name, actor_user_id, actor_username, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddServerBanRequest` |
| `players` | `list[bedrock_server_manager.models.ban.BanPlayerPayload]` |
| `server_name` | `str` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_addon_disable`
**Description:** Triggered before 'disable_addon'. Disables one or more active addons for a server's active world, preserving files.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_addon_disable")
async def some_function(self, request, addons, stop_start_server, restart_only_on_success, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `DisableAddonRequest` |
| `addons` | `list[bedrock_server_manager.models.addon.AddonActionItem]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_addon_enable`
**Description:** Triggered before 'enable_addon'. Enables one or more disabled addons for a server's active world.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_addon_enable")
async def some_function(self, request, addons, stop_start_server, restart_only_on_success, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `EnableAddonRequest` |
| `addons` | `list[bedrock_server_manager.models.addon.AddonActionItem]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_addon_import`
**Description:** Triggered before 'import_addon'. Installs one or more addons to a specified Bedrock server in a single batch.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_addon_import")
async def some_function(self, request, server_name, addon_file_paths, stop_start_server, restart_only_on_success, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ImportAddonRequest` |
| `server_name` | `str` |
| `addon_file_paths` | `list[str]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_addon_reorder`
**Description:** Triggered before 'reorder_addons'. Reorder the active addons for a server's active world.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_addon_reorder")
async def some_function(self, request, pack_type, uuids, stop_start_server, restart_only_on_success, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ReorderAddonsRequest` |
| `pack_type` | `Literal['behavior', 'resource']` |
| `uuids` | `list[str]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_addon_subpack_update`
**Description:** Triggered before 'update_subpack'. Updates the active subpack for an addon on a server's active world.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name, pack_uuid`

### Listener Signature:
```python
@app_event("before_addon_subpack_update")
async def some_function(self, request, pack_uuid, pack_type, subpack_name, stop_start_server, restart_only_on_success, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UpdateSubpackRequest` |
| `pack_uuid` | `str` |
| `pack_type` | `Literal['behavior', 'resource']` |
| `subpack_name` | `str` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_addon_uninstall`
**Description:** Triggered before 'uninstall_addon'. Uninstalls one or more addons for a server's active world, deleting their files.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_addon_uninstall")
async def some_function(self, request, addons, stop_start_server, restart_only_on_success, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UninstallAddonRequest` |
| `addons` | `list[bedrock_server_manager.models.addon.AddonActionItem]` |
| `stop_start_server` | `bool` |
| `restart_only_on_success` | `bool` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_allowlist_change`
**Description:** Triggered before 'remove_from_allowlist'. Remove a batch of players from the server's allowlist.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_allowlist_change")
async def some_function(self, request, players, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddToAllowlistRequest | RemoveFromAllowlistRequest` |
| `players` | `list[bedrock_server_manager.models.allowlist.AllowlistPlayerPayload] | list[str]` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_backup`
**Description:** Triggered before 'create_server_backup'. Capture one coherent, optionally encrypted server archive.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_backup")
async def some_function(self, request, server_name, encrypted, stop_start_server, purpose, schedule_slot, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `CreateSnapshotRequest` |
| `server_name` | `str` |
| `encrypted` | `bool | None` |
| `stop_start_server` | `bool` |
| `purpose` | `Literal['manual', 'scheduled', 'pre_start', 'pre_update']` |
| `schedule_slot` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_command_send`
**Description:** Triggered before 'send_command'. Sends a command to a running Bedrock server.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name, command`

### Listener Signature:
```python
@app_event("before_command_send")
async def some_function(self, request, command, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SendCommandRequest` |
| `command` | `str` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_delete_server_data`
**Description:** Triggered before 'delete_server_data'. Delete all data associated with a Bedrock server.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_delete_server_data")
async def some_function(self, request, server_name, stop_if_running, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `DeleteServerDataRequest` |
| `server_name` | `str` |
| `stop_if_running` | `bool` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_packet_limit_config_change`
**Description:** Triggered before 'set_packet_limit_config'. Validate and update ``packetlimitconfig.json`` for a server.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_packet_limit_config_change")
async def some_function(self, request, server_name, config, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPacketLimitConfigRequest` |
| `server_name` | `str` |
| `config` | `PacketLimitConfig` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_permission_change`
**Description:** Triggered before 'set_permissions'. Set permission levels for a batch of players on a given server.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_permission_change")
async def some_function(self, request, players, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPermissionsRequest` |
| `players` | `list[bedrock_server_manager.models.permissions.PlayerPermissionPayload]` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_permission_remove`
**Description:** Triggered before 'remove_permissions'. Remove permission entries for a batch of players on a given server.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_permission_remove")
async def some_function(self, request, players, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RemovePermissionsRequest` |
| `players` | `list[str]` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_player_db_scan`
**Description:** Triggered before 'scan_and_update_player_db'. Scans all server logs to discover and save player data.
- **Cancellable:** Yes (`event.cancel()`)

### Listener Signature:
```python
@app_event("before_player_db_scan")
async def some_function(self, request, include_allowlist, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ScanAndUpdatePlayerDbRequest` |
| `include_allowlist` | `bool` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_player_moderation_update`
**Description:** Triggered before 'update_player_moderation_event'. Update the resolution status (``active``, ``disputed``, ``voided``) of a player moderation event.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `player_id, event_id`

### Listener Signature:
```python
@app_event("before_player_moderation_update")
async def some_function(self, request, status, resolution_note, player_id, event_id, actor_user_id, actor_username, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UpdatePlayerModerationRequest` |
| `status` | `Literal['active', 'disputed', 'voided']` |
| `resolution_note` | `str | None` |
| `player_id` | `int` |
| `event_id` | `int` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_player_update`
**Description:** Triggered before 'update_player'. Updates an existing player's gamertag, XUID, alias, and/or notes.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `player_id`

### Listener Signature:
```python
@app_event("before_player_update")
async def some_function(self, request, name, xuid, alias, notes, player_id, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UpdatePlayerRequest` |
| `name` | `str` |
| `xuid` | `str | None` |
| `alias` | `str | None` |
| `notes` | `str | None` |
| `player_id` | `int` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_player_user_link`
**Description:** Triggered before 'link_player_user'. Link or unlink a BSM user account on an existing player.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `player_id`

### Listener Signature:
```python
@app_event("before_player_user_link")
async def some_function(self, request, user_id, player_id, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `LinkPlayerUserRequest` |
| `user_id` | `int | None` |
| `player_id` | `int` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_player_warning_add`
**Description:** Triggered before 'add_player_warning'. Record an administrative warning/strike against a known player.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `player_id`

### Listener Signature:
```python
@app_event("before_player_warning_add")
async def some_function(self, request, reason, server_name, player_id, actor_user_id, actor_username, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddPlayerWarningRequest` |
| `reason` | `str` |
| `server_name` | `str | None` |
| `player_id` | `int` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_players_add`
**Description:** Triggered before 'add_players_manually'. Adds or updates player data in the database.
- **Cancellable:** Yes (`event.cancel()`)

### Listener Signature:
```python
@app_event("before_players_add")
async def some_function(self, request, players, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `AddPlayersManuallyRequest` |
| `players` | `list[bedrock_server_manager.models.player.PlayerPayload]` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_players_kick`
**Description:** Triggered before 'kick_players'. Kick one or more online players from a running server and log moderation events.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_players_kick")
async def some_function(self, request, players, reason, server_name, actor_user_id, actor_username, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `KickPlayersRequest` |
| `players` | `list[str]` |
| `reason` | `str | None` |
| `server_name` | `str` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_players_merge`
**Description:** Triggered before 'merge_players'. Atomically merge a duplicate source player record into a target player record.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `source_player_id, target_player_id`

### Listener Signature:
```python
@app_event("before_players_merge")
async def some_function(self, request, target_player_id, source_player_id, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `MergePlayerRequest` |
| `target_player_id` | `int` |
| `source_player_id` | `int` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_players_message`
**Description:** Triggered before 'message_players'. Send a private whisper, title, or actionbar message to online players.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_players_message")
async def some_function(self, request, players, message, mode, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `MessagePlayersRequest` |
| `players` | `list[str]` |
| `message` | `str` |
| `mode` | `Literal['tell', 'title', 'actionbar']` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_players_remove`
**Description:** Triggered before 'remove_players'. Removes one or more players from the central player database by ID.
- **Cancellable:** Yes (`event.cancel()`)

### Listener Signature:
```python
@app_event("before_players_remove")
async def some_function(self, request, player_ids, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RemovePlayersRequest` |
| `player_ids` | `list[int]` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_players_transfer`
**Description:** Triggered before 'transfer_players'. Transfer one or more online players to another Bedrock server or host:port.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_players_transfer")
async def some_function(self, request, players, host, port, target_server, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `TransferPlayersRequest` |
| `players` | `list[str]` |
| `host` | `str | None` |
| `port` | `int | None` |
| `target_server` | `str | None` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_properties_change`
**Description:** Triggered before 'set_properties'. Set one or multiple server properties for a given server.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_properties_change")
async def some_function(self, request, server_name, properties_to_update, restart_after_modify, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPropertiesRequest` |
| `server_name` | `str` |
| `properties_to_update` | `dict[str, str]` |
| `restart_after_modify` | `bool` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_prune_backups`
**Description:** Triggered before 'prune_old_backups'. Prunes old backups for a server based on retention settings.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_prune_backups")
async def some_function(self, request, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `PruneOldBackupsRequest` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_prune_download_cache`
**Description:** Triggered before 'prune_download_cache'. Prunes old downloaded server archives (.zip) in a directory.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `download_dir, keep_count`

### Listener Signature:
```python
@app_event("before_prune_download_cache")
async def some_function(self, request, download_dir, keep_count, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `PruneDownloadCacheRequest` |
| `download_dir` | `str` |
| `keep_count` | `int | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_remove_global_ban`
**Description:** Triggered before 'remove_global_ban'. Remove a batch of players from the global ban list by XUID.
- **Cancellable:** Yes (`event.cancel()`)

### Listener Signature:
```python
@app_event("before_remove_global_ban")
async def some_function(self, request, players, reason, actor_user_id, actor_username, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RemoveGlobalBanRequest` |
| `players` | `list[str]` |
| `reason` | `str | None` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_remove_server_ban`
**Description:** Triggered before 'remove_server_ban'. Remove a batch of players from the server ban list by XUID.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_remove_server_ban")
async def some_function(self, request, players, reason, server_name, actor_user_id, actor_username, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RemoveServerBanRequest` |
| `players` | `list[str]` |
| `reason` | `str | None` |
| `server_name` | `str` |
| `actor_user_id` | `int | None` |
| `actor_username` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_restore`
**Description:** Triggered before 'recover_server_backup'. Retry an interrupted restore's recovery while preserving its journal on failure.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_restore")
async def some_function(self, *, request, server_name, backup_id=None, components=None, token=None, restart=None, stop_running=None, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `RestoreSnapshotRequest | ListSnapshotsRequest` |
| `server_name` | `str` |
| `backup_id` | `str` |
| `components` | `list[Literal['server_directory', 'world', 'server.properties', 'allowlist.json', 'permissions.json', 'script_config', 'bsm_settings', 'behavior_packs', 'resource_packs', 'development_behavior_packs', 'development_resource_packs']]` |
| `token` | `str` |
| `restart` | `bool` |
| `stop_running` | `bool` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_server_install`
**Description:** Triggered before 'install_new_server'. Installs a new server instance.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name, target_version`

### Listener Signature:
```python
@app_event("before_server_install")
async def some_function(self, request, server_name, target_version, server_zip_path, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `InstallNewServerRequest` |
| `server_name` | `str` |
| `target_version` | `str` |
| `server_zip_path` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_server_players_change`
**Description:** Triggered before 'update_server_player_stats'. Internal API to trigger player stat updates for websockets/plugins.
- **Cancellable:** Yes (`event.cancel()`)

### Listener Signature:
```python
@app_event("before_server_players_change")
async def some_function(self, server_name, player_count, players, request, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `player_count` | `int` |
| `players` | `list[bedrock_server_manager.events.builtin.player.PlayerPresence] | list[bedrock_server_manager.models.common.PlayerInfo]` |
| `request` | `PlayerSnapshot | UpdateServerPlayerStatsRequest` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_server_start`
**Description:** Triggered before '_start_server'. Start a server, or report that it is already running; failures raise.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_server_start")
async def some_function(self, request, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `StartServerRequest` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_server_status_change`
**Description:** Server status configuration change.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name, status`

### Listener Signature:
```python
@app_event("before_server_status_change")
async def some_function(self, server_name, status, request, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `server_name` | `str` |
| `status` | `str` |
| `request` | `StatusRequest` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_server_stop`
**Description:** Triggered before 'stop_server'. Stop a server, or report that it is already stopped; failures raise.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_server_stop")
async def some_function(self, request, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `StopServerRequest` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_server_update`
**Description:** Triggered before 'update_server'. Updates an existing server instance.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_server_update")
async def some_function(self, request, server_name, send_message, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `UpdateServerRequest` |
| `server_name` | `str` |
| `send_message` | `bool` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_set_plugin_status`
**Description:** Triggered before 'set_plugin_status'. Set the enabled/disabled status for a specific plugin.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `plugin_name, enabled`

### Listener Signature:
```python
@app_event("before_set_plugin_status")
async def some_function(self, request, enabled, plugin_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetPluginStatusRequest` |
| `enabled` | `bool` |
| `plugin_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_set_server_setting`
**Description:** Triggered before 'set_server_setting'. Writes any value to a server's specific persisted configuration
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name, key`

### Listener Signature:
```python
@app_event("before_set_server_setting")
async def some_function(self, request, key, value, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetServerSettingRequest` |
| `key` | `str` |
| `value` | `JsonValue` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_setting_update`
**Description:** Triggered before 'set_global_setting'. Writes a value to the global application settings.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `key`

### Listener Signature:
```python
@app_event("before_setting_update")
async def some_function(self, request, key, value, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `SetGlobalSettingRequest` |
| `key` | `str` |
| `value` | `JsonValue` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_world_export`
**Description:** Triggered before 'export_world'. Export the server's currently active world to a .mcworld archive.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name, export_dir`

### Listener Signature:
```python
@app_event("before_world_export")
async def some_function(self, request, server_name, export_dir, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ExportWorldRequest` |
| `server_name` | `str` |
| `export_dir` | `str | None` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_world_import`
**Description:** Triggered before 'import_world'. Import a world from a .mcworld file, replacing the active world.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name, selected_file_path`

### Listener Signature:
```python
@app_event("before_world_import")
async def some_function(self, request, server_name, selected_file_path, stop_start_server, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ImportWorldRequest` |
| `server_name` | `str` |
| `selected_file_path` | `str` |
| `stop_start_server` | `bool` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `before_world_reset`
**Description:** Triggered before 'reset_world'. Resets the server's world by deleting the active world directory.
- **Cancellable:** Yes (`event.cancel()`)
- **Identity Keys (for re-entrancy):** `server_name`

### Listener Signature:
```python
@app_event("before_world_reset")
async def some_function(self, request, server_name, event, **kwargs):
    pass
```
### Available `kwargs`:
| Key Name | Type |
|----------|------|
| `request` | `ResetWorldRequest` |
| `server_name` | `str` |
| `event` | `CancellableEvent` |
| `_triggering_plugin` | `str` (core, or plugin name) |

---


## `on_account_security`
**Description:** Committed account security changes without credentials or factor secrets.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("on_account_security")
async def some_function(self, **kwargs):
    pass
```

---


## `on_load`
**Description:** Application lifecycle notification.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("on_load")
async def some_function(self, **kwargs):
    pass
```

---


## `on_manager_startup`
**Description:** Application lifecycle notification.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("on_manager_startup")
async def some_function(self, **kwargs):
    pass
```

---


## `on_unload`
**Description:** Application lifecycle notification.
- **Cancellable:** No

### Listener Signature:
```python
@app_event("on_unload")
async def some_function(self, **kwargs):
    pass
```
