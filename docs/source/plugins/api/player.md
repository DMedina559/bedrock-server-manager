# Player plugin APIs

> _Generated from registered core contracts._

---
This list contains all functions available to plugins via the `self.api` object.
For an updated list of available APIs, please download and run the [api_docs_generator](https://github.com/DMedina559/bedrock-server-manager/blob/main/plugins/api_docs_generator.py) plugin.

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


## `player.get_all_known_players`
```python
await self.api.player.get_all_known_players(request: bedrock_server_manager.models.player.GetAllKnownPlayersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return all player data from the database enriched with live online status.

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

- **Description:** Return session history and per-server playtime totals for a player.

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
