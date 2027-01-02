# Ban plugin APIs

> _Generated from registered core contracts._

---
This list contains all functions available to plugins via the `self.api` object.
For an updated list of available APIs, please download and run the [api_docs_generator](https://github.com/DMedina559/bedrock-server-manager/blob/main/plugins/api_docs_generator.py) plugin.

## `ban.add_global_ban`
```python
await self.api.ban.add_global_ban(request: AddGlobalBanRequest)
```
- **Async (Requires await):** Yes

- **Description:** Adds or updates a batch of players on the global (all-server) ban list.

- **Required Permission:** `bans:manage`

- **Returns:** `AddGlobalBanResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import AddGlobalBanRequest
request = AddGlobalBanRequest(players=...)
result = await self.api.ban.add_global_ban(request)
```
- **Request schema:** [AddGlobalBanRequest](models.md#addglobalbanrequest)
- **Response schema:** [AddGlobalBanResponse](models.md#addglobalbanresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `AddGlobalBanRequest` | `REQUIRED` |

---


## `ban.add_server_ban`
```python
await self.api.ban.add_server_ban(request: AddServerBanRequest)
```
- **Async (Requires await):** Yes

- **Description:** Adds or updates a batch of players on the server ban list.

- **Required Permission:** `bans:manage`

- **Returns:** `AddServerBanResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import AddServerBanRequest
request = AddServerBanRequest(players=..., server_name='example')
result = await self.api.ban.add_server_ban(request)
```
- **Request schema:** [AddServerBanRequest](models.md#addserverbanrequest)
- **Response schema:** [AddServerBanResponse](models.md#addserverbanresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `AddServerBanRequest` | `REQUIRED` |

---


## `ban.get_global_bans`
```python
await self.api.ban.get_global_bans(request: GetGlobalBansRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return all global (all-server) bans.

- **Required Permission:** `bans:read`

- **Returns:** `GetGlobalBansResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetGlobalBansRequest
request = GetGlobalBansRequest()
result = await self.api.ban.get_global_bans(request)
```
- **Request schema:** [GetGlobalBansRequest](models.md#getglobalbansrequest)
- **Response schema:** [GetGlobalBansResponse](models.md#getglobalbansresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `GetGlobalBansRequest` | `REQUIRED` |

---


## `ban.get_server_bans`
```python
await self.api.ban.get_server_bans(request: GetServerBansRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return all bans for a specific server (optionally including global bans).

- **Required Permission:** `bans:read`

- **Returns:** `GetServerBansResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetServerBansRequest
request = GetServerBansRequest(server_name='example')
result = await self.api.ban.get_server_bans(request)
```
- **Request schema:** [GetServerBansRequest](models.md#getserverbansrequest)
- **Response schema:** [GetServerBansResponse](models.md#getserverbansresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `GetServerBansRequest` | `REQUIRED` |

---


## `ban.remove_global_ban`
```python
await self.api.ban.remove_global_ban(request: RemoveGlobalBanRequest)
```
- **Async (Requires await):** Yes

- **Description:** Remove a batch of players from the global ban list by XUID.

- **Required Permission:** `bans:manage`

- **Returns:** `RemoveGlobalBanResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import RemoveGlobalBanRequest
request = RemoveGlobalBanRequest(players=...)
result = await self.api.ban.remove_global_ban(request)
```
- **Request schema:** [RemoveGlobalBanRequest](models.md#removeglobalbanrequest)
- **Response schema:** [RemoveGlobalBanResponse](models.md#removeglobalbanresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `RemoveGlobalBanRequest` | `REQUIRED` |

---


## `ban.remove_server_ban`
```python
await self.api.ban.remove_server_ban(request: RemoveServerBanRequest)
```
- **Async (Requires await):** Yes

- **Description:** Remove a batch of players from the server ban list by XUID.

- **Required Permission:** `bans:manage`

- **Returns:** `RemoveServerBanResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import RemoveServerBanRequest
request = RemoveServerBanRequest(players=..., server_name='example')
result = await self.api.ban.remove_server_ban(request)
```
- **Request schema:** [RemoveServerBanRequest](models.md#removeserverbanrequest)
- **Response schema:** [RemoveServerBanResponse](models.md#removeserverbanresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `RemoveServerBanRequest` | `REQUIRED` |
