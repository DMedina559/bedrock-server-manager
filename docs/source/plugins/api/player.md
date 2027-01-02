# Player plugin APIs

> _Generated from registered core contracts._

---
This list contains all functions available to plugins via the `self.api` object.
For an updated list of available APIs, please download and run the [api_docs_generator](https://github.com/DMedina559/bedrock-server-manager/blob/main/plugins/api_docs_generator.py) plugin.

## `player.add_player_warning`
```python
await self.api.player.add_player_warning(request: bedrock_server_manager.models.player.AddPlayerWarningRequest)
```
- **Async (Requires await):** Yes

- **Description:** Record an administrative warning/strike against a known player.

- **Required Permission:** `bans:manage`

- **Returns:** `AddPlayerWarningResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import AddPlayerWarningRequest
request = AddPlayerWarningRequest(reason=..., player_id=...)
result = await self.api.player.add_player_warning(request)
```
- **Request schema:** [AddPlayerWarningRequest](models.md#addplayerwarningrequest)
- **Response schema:** [AddPlayerWarningResponse](models.md#addplayerwarningresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.AddPlayerWarningRequest` | `REQUIRED` |

---


## `player.add_players_manually`
```python
await self.api.player.add_players_manually(request: bedrock_server_manager.models.player.AddPlayersManuallyRequest)
```
- **Async (Requires await):** Yes

- **Description:** Adds or updates player data in the database.

- **Required Permission:** `players:manage`

- **Returns:** `AddPlayersManuallyResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import AddPlayersManuallyRequest
request = AddPlayersManuallyRequest(players=...)
result = await self.api.player.add_players_manually(request)
```
- **Request schema:** [AddPlayersManuallyRequest](models.md#addplayersmanuallyrequest)
- **Response schema:** [AddPlayersManuallyResponse](models.md#addplayersmanuallyresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.AddPlayersManuallyRequest` | `REQUIRED` |

---


## `player.apply_player_group`
```python
await self.api.player.apply_player_group(request: bedrock_server_manager.models.player.ApplyPlayerGroupRequest)
```
- **Async (Requires await):** Yes

- **Description:** Bulk-apply a player group's members to allowlists, permissions, or bans across servers.

- **Required Permission:** `players:manage`

- **Returns:** `ApplyPlayerGroupResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import ApplyPlayerGroupRequest
request = ApplyPlayerGroupRequest(servers=..., action=..., group_id=...)
result = await self.api.player.apply_player_group(request)
```
- **Request schema:** [ApplyPlayerGroupRequest](models.md#applyplayergrouprequest)
- **Response schema:** [ApplyPlayerGroupResponse](models.md#applyplayergroupresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.ApplyPlayerGroupRequest` | `REQUIRED` |

---


## `player.create_player_group`
```python
await self.api.player.create_player_group(request: bedrock_server_manager.models.player.CreatePlayerGroupRequest)
```
- **Async (Requires await):** Yes

- **Description:** Create a managed player group with optional initial members.

- **Required Permission:** `players:manage`

- **Returns:** `CreatePlayerGroupResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import CreatePlayerGroupRequest
request = CreatePlayerGroupRequest(name=...)
result = await self.api.player.create_player_group(request)
```
- **Request schema:** [CreatePlayerGroupRequest](models.md#createplayergrouprequest)
- **Response schema:** [CreatePlayerGroupResponse](models.md#createplayergroupresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.CreatePlayerGroupRequest` | `REQUIRED` |

---


## `player.delete_player_custom_value`
```python
await self.api.player.delete_player_custom_value(request: bedrock_server_manager.models.player.DeletePlayerCustomValueRequest)
```
- **Async (Requires await):** Yes

- **Description:** Delete a dot-path key from a player's plugin custom JSON metadata.

- **Required Permission:** `players:manage`

- **Returns:** `DeletePlayerCustomValueResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import DeletePlayerCustomValueRequest
request = DeletePlayerCustomValueRequest(player_id=..., key=...)
result = await self.api.player.delete_player_custom_value(request)
```
- **Request schema:** [DeletePlayerCustomValueRequest](models.md#deleteplayercustomvaluerequest)
- **Response schema:** [DeletePlayerCustomValueResponse](models.md#deleteplayercustomvalueresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.DeletePlayerCustomValueRequest` | `REQUIRED` |

---


## `player.delete_player_group`
```python
await self.api.player.delete_player_group(request: bedrock_server_manager.models.player.DeletePlayerGroupRequest)
```
- **Async (Requires await):** Yes

- **Description:** Delete a managed player group by ID.

- **Required Permission:** `players:manage`

- **Returns:** `DeletePlayerGroupResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import DeletePlayerGroupRequest
request = DeletePlayerGroupRequest(group_id=...)
result = await self.api.player.delete_player_group(request)
```
- **Request schema:** [DeletePlayerGroupRequest](models.md#deleteplayergrouprequest)
- **Response schema:** [DeletePlayerGroupResponse](models.md#deleteplayergroupresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.DeletePlayerGroupRequest` | `REQUIRED` |

---


## `player.get_all_known_players`
```python
await self.api.player.get_all_known_players(request: bedrock_server_manager.models.player.GetAllKnownPlayersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return player data enriched with live online status, supporting search, filtering, and pagination.

- **Required Permission:** `players:read`

- **Returns:** `GetAllKnownPlayersResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetAllKnownPlayersRequest
request = GetAllKnownPlayersRequest()
result = await self.api.player.get_all_known_players(request)
```
- **Request schema:** [GetAllKnownPlayersRequest](models.md#getallknownplayersrequest)
- **Response schema:** [GetAllKnownPlayersResponse](models.md#getallknownplayersresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetAllKnownPlayersRequest` | `REQUIRED` |

---


## `player.get_my_player_profile`
```python
await self.api.player.get_my_player_profile(request: bedrock_server_manager.models.player.GetMyPlayerProfileRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return read-only linked player profile(s), stats, server access, and moderation summary for a user.

- **Required Permission:** `players:read`

- **Returns:** `GetMyPlayerProfileResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetMyPlayerProfileRequest
request = GetMyPlayerProfileRequest(user_id=...)
result = await self.api.player.get_my_player_profile(request)
```
- **Request schema:** [GetMyPlayerProfileRequest](models.md#getmyplayerprofilerequest)
- **Response schema:** [GetMyPlayerProfileResponse](models.md#getmyplayerprofileresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetMyPlayerProfileRequest` | `REQUIRED` |

---


## `player.get_player`
```python
await self.api.player.get_player(request: bedrock_server_manager.models.player.GetPlayerRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return a single player record enriched with live online status.

- **Required Permission:** `players:read`

- **Returns:** `GetPlayerResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPlayerRequest
request = GetPlayerRequest(player_id=...)
result = await self.api.player.get_player(request)
```
- **Request schema:** [GetPlayerRequest](models.md#getplayerrequest)
- **Response schema:** [GetPlayerResponse](models.md#getplayerresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetPlayerRequest` | `REQUIRED` |

---


## `player.get_player_access`
```python
await self.api.player.get_player_access(request: bedrock_server_manager.models.player.GetPlayerAccessRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return a player's allowlist, permission, and ban status across all servers.

- **Required Permission:** `players:read`

- **Returns:** `GetPlayerAccessResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPlayerAccessRequest
request = GetPlayerAccessRequest(player_id=...)
result = await self.api.player.get_player_access(request)
```
- **Request schema:** [GetPlayerAccessRequest](models.md#getplayeraccessrequest)
- **Response schema:** [GetPlayerAccessResponse](models.md#getplayeraccessresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetPlayerAccessRequest` | `REQUIRED` |

---


## `player.get_player_activity`
```python
await self.api.player.get_player_activity(request: bedrock_server_manager.models.player.GetPlayerActivityRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return active player counts, peak concurrency, and inactive player candidates.

- **Required Permission:** `players:read`

- **Returns:** `GetPlayerActivityResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPlayerActivityRequest
request = GetPlayerActivityRequest()
result = await self.api.player.get_player_activity(request)
```
- **Request schema:** [GetPlayerActivityRequest](models.md#getplayeractivityrequest)
- **Response schema:** [GetPlayerActivityResponse](models.md#getplayeractivityresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetPlayerActivityRequest` | `REQUIRED` |

---


## `player.get_player_custom_value`
```python
await self.api.player.get_player_custom_value(request: bedrock_server_manager.models.player.GetPlayerCustomValueRequest)
```
- **Async (Requires await):** Yes

- **Description:** Read a dot-path key from a player's plugin custom JSON metadata.

- **Required Permission:** `players:read`

- **Returns:** `GetPlayerCustomValueResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPlayerCustomValueRequest
request = GetPlayerCustomValueRequest(player_id=..., key=...)
result = await self.api.player.get_player_custom_value(request)
```
- **Request schema:** [GetPlayerCustomValueRequest](models.md#getplayercustomvaluerequest)
- **Response schema:** [GetPlayerCustomValueResponse](models.md#getplayercustomvalueresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetPlayerCustomValueRequest` | `REQUIRED` |

---


## `player.get_player_history`
```python
await self.api.player.get_player_history(request: bedrock_server_manager.models.player.GetPlayerHistoryRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return lifetime playtime totals and paginated/filtered session history for a player.

- **Required Permission:** `players:read`

- **Returns:** `GetPlayerHistoryResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPlayerHistoryRequest
request = GetPlayerHistoryRequest(player_id=...)
result = await self.api.player.get_player_history(request)
```
- **Request schema:** [GetPlayerHistoryRequest](models.md#getplayerhistoryrequest)
- **Response schema:** [GetPlayerHistoryResponse](models.md#getplayerhistoryresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetPlayerHistoryRequest` | `REQUIRED` |

---


## `player.get_player_leaderboard`
```python
await self.api.player.get_player_leaderboard(request: bedrock_server_manager.models.player.GetPlayerLeaderboardRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return top players ranked by playtime or session count.

- **Required Permission:** `players:read`

- **Returns:** `GetPlayerLeaderboardResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPlayerLeaderboardRequest
request = GetPlayerLeaderboardRequest()
result = await self.api.player.get_player_leaderboard(request)
```
- **Request schema:** [GetPlayerLeaderboardRequest](models.md#getplayerleaderboardrequest)
- **Response schema:** [GetPlayerLeaderboardResponse](models.md#getplayerleaderboardresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetPlayerLeaderboardRequest` | `REQUIRED` |

---


## `player.get_player_moderation`
```python
await self.api.player.get_player_moderation(request: bedrock_server_manager.models.player.GetPlayerModerationRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return recorded moderation events (bans, unbans, kicks, warnings) for a player.

- **Required Permission:** `bans:read`

- **Returns:** `GetPlayerModerationResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPlayerModerationRequest
request = GetPlayerModerationRequest(player_id=...)
result = await self.api.player.get_player_moderation(request)
```
- **Request schema:** [GetPlayerModerationRequest](models.md#getplayermoderationrequest)
- **Response schema:** [GetPlayerModerationResponse](models.md#getplayermoderationresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.GetPlayerModerationRequest` | `REQUIRED` |

---


## `player.kick_players`
```python
await self.api.player.kick_players(request: bedrock_server_manager.models.player.KickPlayersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Kick one or more online players from a running server and log moderation events.

- **Required Permission:** `bans:manage`

- **Returns:** `KickPlayersResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import KickPlayersRequest
request = KickPlayersRequest(players=..., server_name='example')
result = await self.api.player.kick_players(request)
```
- **Request schema:** [KickPlayersRequest](models.md#kickplayersrequest)
- **Response schema:** [KickPlayersResponse](models.md#kickplayersresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.KickPlayersRequest` | `REQUIRED` |

---


## `player.list_player_groups`
```python
await self.api.player.list_player_groups(request: bedrock_server_manager.models.player.ListPlayerGroupsRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return all managed player groups with member IDs.

- **Required Permission:** `players:read`

- **Returns:** `ListPlayerGroupsResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import ListPlayerGroupsRequest
request = ListPlayerGroupsRequest()
result = await self.api.player.list_player_groups(request)
```
- **Request schema:** [ListPlayerGroupsRequest](models.md#listplayergroupsrequest)
- **Response schema:** [ListPlayerGroupsResponse](models.md#listplayergroupsresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.ListPlayerGroupsRequest` | `REQUIRED` |

---


## `player.merge_players`
```python
await self.api.player.merge_players(request: bedrock_server_manager.models.player.MergePlayerRequest)
```
- **Async (Requires await):** Yes

- **Description:** Atomically merge a duplicate source player record into a target player record.

- **Required Permission:** `players:manage`

- **Returns:** `MergePlayerResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import MergePlayerRequest
request = MergePlayerRequest(target_player_id=..., source_player_id=...)
result = await self.api.player.merge_players(request)
```
- **Request schema:** [MergePlayerRequest](models.md#mergeplayerrequest)
- **Response schema:** [MergePlayerResponse](models.md#mergeplayerresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.MergePlayerRequest` | `REQUIRED` |

---


## `player.message_players`
```python
await self.api.player.message_players(request: bedrock_server_manager.models.player.MessagePlayersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Send a private whisper, title, or actionbar message to online players.

- **Required Permission:** `servers:command`

- **Returns:** `MessagePlayersResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import MessagePlayersRequest
request = MessagePlayersRequest(players=..., message=..., server_name='example')
result = await self.api.player.message_players(request)
```
- **Request schema:** [MessagePlayersRequest](models.md#messageplayersrequest)
- **Response schema:** [MessagePlayersResponse](models.md#messageplayersresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.MessagePlayersRequest` | `REQUIRED` |

---


## `player.prune_player_moderation_events`
```python
await self.api.player.prune_player_moderation_events(request: bedrock_server_manager.models.player.PrunePlayerModerationRequest)
```
- **Async (Requires await):** Yes

- **Description:** Count or delete old/voided player moderation log entries.

- **Required Permission:** `bans:manage`

- **Returns:** `PrunePlayerModerationResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import PrunePlayerModerationRequest
request = PrunePlayerModerationRequest()
result = await self.api.player.prune_player_moderation_events(request)
```
- **Request schema:** [PrunePlayerModerationRequest](models.md#pruneplayermoderationrequest)
- **Response schema:** [PrunePlayerModerationResponse](models.md#pruneplayermoderationresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.PrunePlayerModerationRequest` | `REQUIRED` |

---


## `player.remove_players`
```python
await self.api.player.remove_players(request: bedrock_server_manager.models.player.RemovePlayersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Removes one or more players from the central player database by ID.

- **Required Permission:** `players:manage`

- **Returns:** `RemovePlayersResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import RemovePlayersRequest
request = RemovePlayersRequest(player_ids=...)
result = await self.api.player.remove_players(request)
```
- **Request schema:** [RemovePlayersRequest](models.md#removeplayersrequest)
- **Response schema:** [RemovePlayersResponse](models.md#removeplayersresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.RemovePlayersRequest` | `REQUIRED` |

---


## `player.scan_and_update_player_db`
```python
await self.api.player.scan_and_update_player_db(request: bedrock_server_manager.models.player.ScanAndUpdatePlayerDbRequest)
```
- **Async (Requires await):** Yes

- **Description:** Scans all server logs to discover and save player data.

- **Required Permission:** `players:manage`

- **Returns:** `ScanAndUpdatePlayerDbResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import ScanAndUpdatePlayerDbRequest
request = ScanAndUpdatePlayerDbRequest()
result = await self.api.player.scan_and_update_player_db(request)
```
- **Request schema:** [ScanAndUpdatePlayerDbRequest](models.md#scanandupdateplayerdbrequest)
- **Response schema:** [ScanAndUpdatePlayerDbResponse](models.md#scanandupdateplayerdbresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.ScanAndUpdatePlayerDbRequest` | `REQUIRED` |

---


## `player.set_player_custom_value`
```python
await self.api.player.set_player_custom_value(request: bedrock_server_manager.models.player.SetPlayerCustomValueRequest)
```
- **Async (Requires await):** Yes

- **Description:** Write a dot-path key in a player's plugin custom JSON metadata.

- **Required Permission:** `players:manage`

- **Returns:** `SetPlayerCustomValueResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import SetPlayerCustomValueRequest
request = SetPlayerCustomValueRequest(key=..., value=..., player_id=...)
result = await self.api.player.set_player_custom_value(request)
```
- **Request schema:** [SetPlayerCustomValueRequest](models.md#setplayercustomvaluerequest)
- **Response schema:** [SetPlayerCustomValueResponse](models.md#setplayercustomvalueresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.SetPlayerCustomValueRequest` | `REQUIRED` |

---


## `player.set_player_group_members`
```python
await self.api.player.set_player_group_members(request: bedrock_server_manager.models.player.SetPlayerGroupMembersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Replace, add, or remove members on a managed player group.

- **Required Permission:** `players:manage`

- **Returns:** `SetPlayerGroupMembersResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import SetPlayerGroupMembersRequest
request = SetPlayerGroupMembersRequest(group_id=...)
result = await self.api.player.set_player_group_members(request)
```
- **Request schema:** [SetPlayerGroupMembersRequest](models.md#setplayergroupmembersrequest)
- **Response schema:** [SetPlayerGroupMembersResponse](models.md#setplayergroupmembersresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.SetPlayerGroupMembersRequest` | `REQUIRED` |

---


## `player.transfer_players`
```python
await self.api.player.transfer_players(request: bedrock_server_manager.models.player.TransferPlayersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Transfer one or more online players to another Bedrock server or host:port.

- **Required Permission:** `servers:command`

- **Returns:** `TransferPlayersResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import TransferPlayersRequest
request = TransferPlayersRequest(players=..., server_name='example')
result = await self.api.player.transfer_players(request)
```
- **Request schema:** [TransferPlayersRequest](models.md#transferplayersrequest)
- **Response schema:** [TransferPlayersResponse](models.md#transferplayersresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.TransferPlayersRequest` | `REQUIRED` |

---


## `player.update_player`
```python
await self.api.player.update_player(request: bedrock_server_manager.models.player.UpdatePlayerRequest)
```
- **Async (Requires await):** Yes

- **Description:** Updates an existing player's gamertag, XUID, alias, and/or notes.

- **Required Permission:** `players:manage`

- **Returns:** `UpdatePlayerResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import UpdatePlayerRequest
request = UpdatePlayerRequest(name=..., player_id=...)
result = await self.api.player.update_player(request)
```
- **Request schema:** [UpdatePlayerRequest](models.md#updateplayerrequest)
- **Response schema:** [UpdatePlayerResponse](models.md#updateplayerresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.UpdatePlayerRequest` | `REQUIRED` |

---


## `player.update_player_access`
```python
await self.api.player.update_player_access(request: bedrock_server_manager.models.player.UpdatePlayerAccessRequest)
```
- **Async (Requires await):** Yes

- **Description:** Update a player's allowlist, permission level, or ban status across multiple servers.

- **Required Permission:** `players:manage`

- **Returns:** `UpdatePlayerAccessResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import UpdatePlayerAccessRequest
request = UpdatePlayerAccessRequest(servers=..., player_id=...)
result = await self.api.player.update_player_access(request)
```
- **Request schema:** [UpdatePlayerAccessRequest](models.md#updateplayeraccessrequest)
- **Response schema:** [UpdatePlayerAccessResponse](models.md#updateplayeraccessresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.UpdatePlayerAccessRequest` | `REQUIRED` |

---


## `player.update_player_group`
```python
await self.api.player.update_player_group(request: bedrock_server_manager.models.player.UpdatePlayerGroupRequest)
```
- **Async (Requires await):** Yes

- **Description:** Update a managed player group's name, color, or description.

- **Required Permission:** `players:manage`

- **Returns:** `UpdatePlayerGroupResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import UpdatePlayerGroupRequest
request = UpdatePlayerGroupRequest(group_id=...)
result = await self.api.player.update_player_group(request)
```
- **Request schema:** [UpdatePlayerGroupRequest](models.md#updateplayergrouprequest)
- **Response schema:** [UpdatePlayerGroupResponse](models.md#updateplayergroupresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.UpdatePlayerGroupRequest` | `REQUIRED` |

---


## `player.update_player_moderation_event`
```python
await self.api.player.update_player_moderation_event(request: bedrock_server_manager.models.player.UpdatePlayerModerationRequest)
```
- **Async (Requires await):** Yes

- **Description:** Update the resolution status (``active``, ``disputed``, ``voided``) of a player moderation event.

- **Required Permission:** `bans:manage`

- **Returns:** `UpdatePlayerModerationResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import UpdatePlayerModerationRequest
request = UpdatePlayerModerationRequest(status=..., player_id=..., event_id=...)
result = await self.api.player.update_player_moderation_event(request)
```
- **Request schema:** [UpdatePlayerModerationRequest](models.md#updateplayermoderationrequest)
- **Response schema:** [UpdatePlayerModerationResponse](models.md#updateplayermoderationresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.UpdatePlayerModerationRequest` | `REQUIRED` |
