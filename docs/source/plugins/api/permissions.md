# Permissions plugin APIs

> _Generated from registered core contracts._

---
This list contains all functions available to plugins via the `self.api` object.
For an updated list of available APIs, please download and run the [api_docs_generator](https://github.com/DMedina559/bedrock-server-manager/blob/main/plugins/api_docs_generator.py) plugin.

## `permissions.get_permissions`
```python
await self.api.permissions.get_permissions(request: bedrock_server_manager.models.permissions.GetPermissionsRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return the server's permissions configuration, formatted with player names.

- **Required Permission:** `permissions:read`

- **Returns:** `GetPermissionsResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPermissionsRequest
request = GetPermissionsRequest(server_name='example')
result = await self.api.permissions.get_permissions(request)
```
- **Request schema:** [GetPermissionsRequest](models.md#getpermissionsrequest)
- **Response schema:** [GetPermissionsResponse](models.md#getpermissionsresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.permissions.GetPermissionsRequest` | `REQUIRED` |

---


## `permissions.remove_permissions`
```python
await self.api.permissions.remove_permissions(request: bedrock_server_manager.models.permissions.RemovePermissionsRequest)
```
- **Async (Requires await):** Yes

- **Description:** Remove permission entries for a batch of players on a given server.

- **Required Permission:** `permissions:manage`

- **Returns:** `RemovePermissionsResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import RemovePermissionsRequest
request = RemovePermissionsRequest(players=..., server_name='example')
result = await self.api.permissions.remove_permissions(request)
```
- **Request schema:** [RemovePermissionsRequest](models.md#removepermissionsrequest)
- **Response schema:** [RemovePermissionsResponse](models.md#removepermissionsresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.permissions.RemovePermissionsRequest` | `REQUIRED` |

---


## `permissions.set_permissions`
```python
await self.api.permissions.set_permissions(request: bedrock_server_manager.models.permissions.SetPermissionsRequest)
```
- **Async (Requires await):** Yes

- **Description:** Set permission levels for a batch of players on a given server.

- **Required Permission:** `permissions:manage`

- **Returns:** `SetPermissionsResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import SetPermissionsRequest
request = SetPermissionsRequest(players=..., server_name='example')
result = await self.api.permissions.set_permissions(request)
```
- **Request schema:** [SetPermissionsRequest](models.md#setpermissionsrequest)
- **Response schema:** [SetPermissionsResponse](models.md#setpermissionsresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.permissions.SetPermissionsRequest` | `REQUIRED` |
