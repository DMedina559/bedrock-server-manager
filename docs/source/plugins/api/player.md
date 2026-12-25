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


## `player.get_all_known_players`
```python
await self.api.player.get_all_known_players(request: bedrock_server_manager.models.player.GetAllKnownPlayersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return all player data from the database.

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


## `player.remove_players`
```python
await self.api.player.remove_players(request: bedrock_server_manager.models.player.RemovePlayersRequest)
```
- **Async (Requires await):** Yes

- **Description:** Removes one or more players from the central player database by XUID.

- **Required Permission:** `players:manage`

- **Returns:** `RemovePlayersResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import RemovePlayersRequest
request = RemovePlayersRequest(players=...)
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


## `player.update_player`
```python
await self.api.player.update_player(request: bedrock_server_manager.models.player.UpdatePlayerRequest)
```
- **Async (Requires await):** Yes

- **Description:** Updates an existing player's gamertag and/or XUID in the database.

- **Required Permission:** `players:manage`

- **Returns:** `UpdatePlayerResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import UpdatePlayerRequest
request = UpdatePlayerRequest(name=..., xuid='2535412345678901', current_xuid=...)
result = await self.api.player.update_player(request)
```
- **Request schema:** [UpdatePlayerRequest](models.md#updateplayerrequest)
- **Response schema:** [UpdatePlayerResponse](models.md#updateplayerresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.player.UpdatePlayerRequest` | `REQUIRED` |
