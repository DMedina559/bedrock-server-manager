# Properties plugin APIs

> _Generated from registered core contracts._

---
This list contains all functions available to plugins via the `self.api` object.
For an updated list of available APIs, please download and run the [api_docs_generator](https://github.com/DMedina559/bedrock-server-manager/blob/main/plugins/api_docs_generator.py) plugin.

## `properties.get_packet_limit_config`
```python
await self.api.properties.get_packet_limit_config(request: bedrock_server_manager.models.properties.GetPacketLimitConfigRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return the parsed and raw ``packetlimitconfig.json`` for a server.

- **Required Permission:** `properties:read`

- **Returns:** `GetPacketLimitConfigResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPacketLimitConfigRequest
request = GetPacketLimitConfigRequest(server_name='example')
result = await self.api.properties.get_packet_limit_config(request)
```
- **Request schema:** [GetPacketLimitConfigRequest](models.md#getpacketlimitconfigrequest)
- **Response schema:** [GetPacketLimitConfigResponse](models.md#getpacketlimitconfigresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.properties.GetPacketLimitConfigRequest` | `REQUIRED` |

---


## `properties.get_properties`
```python
await self.api.properties.get_properties(request: bedrock_server_manager.models.properties.GetPropertiesRequest)
```
- **Async (Requires await):** Yes

- **Description:** Return the current server properties for a given server.

- **Required Permission:** `properties:read`

- **Returns:** `GetPropertiesResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetPropertiesRequest
request = GetPropertiesRequest(server_name='example')
result = await self.api.properties.get_properties(request)
```
- **Request schema:** [GetPropertiesRequest](models.md#getpropertiesrequest)
- **Response schema:** [GetPropertiesResponse](models.md#getpropertiesresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.properties.GetPropertiesRequest` | `REQUIRED` |

---


## `properties.get_raw_properties`
```python
await self.api.properties.get_raw_properties(request: bedrock_server_manager.models.properties.GetRawPropertiesRequest)
```
- **Async (Requires await):** Yes

- **Description:** Read the complete properties document without parsing its keys or comments.

- **Required Permission:** `properties:read`

- **Returns:** `GetRawPropertiesResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import GetRawPropertiesRequest
request = GetRawPropertiesRequest(server_name='example')
result = await self.api.properties.get_raw_properties(request)
```
- **Request schema:** [GetRawPropertiesRequest](models.md#getrawpropertiesrequest)
- **Response schema:** [GetRawPropertiesResponse](models.md#getrawpropertiesresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.properties.GetRawPropertiesRequest` | `REQUIRED` |

---


## `properties.reload_packet_limit_config`
```python
await self.api.properties.reload_packet_limit_config(request: bedrock_server_manager.models.properties.ReloadPacketLimitConfigRequest)
```
- **Async (Requires await):** Yes

- **Description:** Trigger ``reloadpacketlimitconfig`` on a running Bedrock server.

- **Required Permission:** `properties:manage`

- **Returns:** `ReloadPacketLimitConfigResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import ReloadPacketLimitConfigRequest
request = ReloadPacketLimitConfigRequest(server_name='example')
result = await self.api.properties.reload_packet_limit_config(request)
```
- **Request schema:** [ReloadPacketLimitConfigRequest](models.md#reloadpacketlimitconfigrequest)
- **Response schema:** [ReloadPacketLimitConfigResponse](models.md#reloadpacketlimitconfigresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.properties.ReloadPacketLimitConfigRequest` | `REQUIRED` |

---


## `properties.set_packet_limit_config`
```python
await self.api.properties.set_packet_limit_config(request: bedrock_server_manager.models.properties.SetPacketLimitConfigRequest)
```
- **Async (Requires await):** Yes

- **Description:** Validate and update ``packetlimitconfig.json`` for a server.

- **Required Permission:** `properties:manage`

- **Returns:** `SetPacketLimitConfigResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import SetPacketLimitConfigRequest
request = SetPacketLimitConfigRequest(server_name='example', config=...)
result = await self.api.properties.set_packet_limit_config(request)
```
- **Request schema:** [SetPacketLimitConfigRequest](models.md#setpacketlimitconfigrequest)
- **Response schema:** [SetPacketLimitConfigResponse](models.md#setpacketlimitconfigresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.properties.SetPacketLimitConfigRequest` | `REQUIRED` |

---


## `properties.set_properties`
```python
await self.api.properties.set_properties(request: bedrock_server_manager.models.properties.SetPropertiesRequest)
```
- **Async (Requires await):** Yes

- **Description:** Set one or multiple server properties for a given server.

- **Required Permission:** `properties:manage`

- **Returns:** `SetPropertiesResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import SetPropertiesRequest
request = SetPropertiesRequest(server_name='example', properties_to_update=...)
result = await self.api.properties.set_properties(request)
```
- **Request schema:** [SetPropertiesRequest](models.md#setpropertiesrequest)
- **Response schema:** [SetPropertiesResponse](models.md#setpropertiesresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.properties.SetPropertiesRequest` | `REQUIRED` |

---


## `properties.validate_property_value`
```python
self.api.properties.validate_property_value(request: bedrock_server_manager.models.properties.ValidatePropertyValueRequest)
```
- **Async (Requires await):** No

- **Description:** Validates a specific server property value before it gets applied.

- **Authorization:** No additional capability required.

- **Returns:** `ValidatePropertyValueResponse`

Runtime context and plugin identity are injected by the bridge. Failures raise application exceptions; plugin cancellation raises `APICancelledError`.

```python
from bedrock_server_manager.models import ValidatePropertyValueRequest
request = ValidatePropertyValueRequest(property_name=..., value=...)
result = self.api.properties.validate_property_value(request)
```
- **Request schema:** [ValidatePropertyValueRequest](models.md#validatepropertyvaluerequest)
- **Response schema:** [ValidatePropertyValueResponse](models.md#validatepropertyvalueresponse)
- **Transport error schema:** [APIErrorResponse](models.md#apierrorresponse)
**Parameters:**

| Name | Type | Default |
|------|------|---------|
| `request` | `bedrock_server_manager.models.properties.ValidatePropertyValueRequest` | `REQUIRED` |
