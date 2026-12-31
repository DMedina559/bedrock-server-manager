# Storage plugin APIs

> _Generated from registered core contracts._

---
This list contains all functions available to plugins via the `self.api` object.
For an updated list of available APIs, please download and run the [api_docs_generator](https://github.com/DMedina559/bedrock-server-manager/blob/main/plugins/api_docs_generator.py) plugin.

## `storage.get_application_storage`
```python
await self.api.storage.get_application_storage(request: GetApplicationStorageRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return cached async storage totals across servers, backups, content, downloads, plugins, DB, logs, and host disks.

- **Required Permission:** `servers:read`

- **Returns:** `GetApplicationStorageResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetApplicationStorageRequest
request = GetApplicationStorageRequest()
result = await self.api.storage.get_application_storage(request)
```
- **Request schema:** [GetApplicationStorageRequest](models.md#getapplicationstoragerequest)
- **Response schema:** [GetApplicationStorageResponse](models.md#getapplicationstorageresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `GetApplicationStorageRequest` | `REQUIRED` |

---


## `storage.get_server_storage`
```python
await self.api.storage.get_server_storage(request: GetServerStorageRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return a cached async disk-usage breakdown for one managed server.

- **Required Permission:** `servers:read`

- **Returns:** `GetServerStorageResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetServerStorageRequest
request = GetServerStorageRequest(server_name='example')
result = await self.api.storage.get_server_storage(request)
```
- **Request schema:** [GetServerStorageRequest](models.md#getserverstoragerequest)
- **Response schema:** [GetServerStorageResponse](models.md#getserverstorageresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `GetServerStorageRequest` | `REQUIRED` |
