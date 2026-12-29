# Scheduler plugin APIs

> _Generated from registered core contracts._

---
This list contains all functions available to plugins via the `self.api` object.
For an updated list of available APIs, please download and run the [api_docs_generator](https://github.com/DMedina559/bedrock-server-manager/blob/main/plugins/api_docs_generator.py) plugin.

## `scheduler.get_execution_group`
```python
await self.api.scheduler.get_execution_group(request: bedrock_server_manager.models.scheduler.GetExecutionGroupRequest)
```
- **Async (Requires await):** Yes

- **Description:** Read detailed per-target execution state for an execution group.

- **Required Permission:** `scheduler:read`

- **Returns:** `ExecutionGroupDetail`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetExecutionGroupRequest
request = GetExecutionGroupRequest(group_id=...)
result = await self.api.scheduler.get_execution_group(request)
```
- **Request schema:** [GetExecutionGroupRequest](models.md#getexecutiongrouprequest)
- **Response schema:** [ExecutionGroupDetail](models.md#executiongroupdetail)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.scheduler.GetExecutionGroupRequest` | `REQUIRED` |

---


## `scheduler.list_schedule_groups`
```python
await self.api.scheduler.list_schedule_groups(request: bedrock_server_manager.models.scheduler.ListExecutionGroupsRequest)
```
- **Async (Requires await):** Yes

- **Description:** List paginated execution group summaries for a schedule.

- **Required Permission:** `scheduler:read`

- **Returns:** `ListExecutionGroupsResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import ListExecutionGroupsRequest
request = ListExecutionGroupsRequest(schedule_id=...)
result = await self.api.scheduler.list_schedule_groups(request)
```
- **Request schema:** [ListExecutionGroupsRequest](models.md#listexecutiongroupsrequest)
- **Response schema:** [ListExecutionGroupsResponse](models.md#listexecutiongroupsresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.scheduler.ListExecutionGroupsRequest` | `REQUIRED` |

---


## `scheduler.list_scheduler_targets`
```python
await self.api.scheduler.list_scheduler_targets(request: bedrock_server_manager.models.scheduler.ListTargetOptionsRequest)
```
- **Async (Requires await):** Yes

- **Description:** Enumerate selectable resource options for a registered target adapter.

- **Required Permission:** `scheduler:read`

- **Returns:** `ListTargetOptionsResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import ListTargetOptionsRequest
request = ListTargetOptionsRequest(resource_type=...)
result = await self.api.scheduler.list_scheduler_targets(request)
```
- **Request schema:** [ListTargetOptionsRequest](models.md#listtargetoptionsrequest)
- **Response schema:** [ListTargetOptionsResponse](models.md#listtargetoptionsresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.scheduler.ListTargetOptionsRequest` | `REQUIRED` |

---


## `scheduler.list_schedules`
```python
await self.api.scheduler.list_schedules(request: bedrock_server_manager.models.scheduler.ListSchedulesRequest)
```
- **Async (Requires await):** Yes

- **Description:** Read schedule configuration, availability, task metadata, and recent groups.

- **Required Permission:** `scheduler:read`

- **Returns:** `ListSchedulesResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import ListSchedulesRequest
request = ListSchedulesRequest()
result = await self.api.scheduler.list_schedules(request)
```
- **Request schema:** [ListSchedulesRequest](models.md#listschedulesrequest)
- **Response schema:** [ListSchedulesResponse](models.md#listschedulesresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.scheduler.ListSchedulesRequest` | `REQUIRED` |
