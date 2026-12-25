# Native JSON UI for Plugins

Bedrock Server Manager lets plugins define native web UI pages with a JSON component schema instead of shipping custom React, HTML, or CSS. Pages inherit BSM's active theme, density, authentication, ingress prefix, and WebSocket connection automatically.

For complete runnable examples in this repository, see `plugins/dynamic_page_test.py`, `plugins/config_editor.py`, and `plugins/event_sender_plugin/routes.py`.

## How it works

Define an authenticated FastAPI `GET` route tagged with `plugin-json-ui` that returns a JSON node (or an array of nodes). The frontend discovers routes with that tag, loads the schema via `?url=<route_path>`, and renders it through `PluginRenderer`.

### URL, server context, and root options

- **Query parameters & selected server:** When a user opens a plugin page, the frontend forwards any query parameters (other than `url`) to your route and automatically appends `?server=<selected_server>` from the sidebar selector unless already set. Changing the selected server re-fetches your route and resets local form/modal state.
- **Same-origin schema URLs:** Only same-origin `http:`/`https:` paths are loaded; protocol-relative (`//`) or backslash (`\`) URLs are rejected.
- **Root-level schema properties:**
  - `websocketSubscriptions` (`string[]`): Topics to subscribe to while the page is mounted (`{server}` is substituted with the selected server; topics containing `{server}` are skipped until a server is selected).
  - `refreshInterval` (`number`): Optional automatic schema polling interval. Values `< 1000` are interpreted as **seconds**; values `>= 1000` are interpreted as **milliseconds** (effective minimum `1000 ms`).

### Minimal authenticated plugin

Include a unique `operation_id`, declare any capability `permissions` your route calls on `self.api`, and guard the route with `Security(require_permissions, scopes=["plugins:pages"])` (or a custom `plugin:<plugin_name>:<perm>` scope):

```python
from fastapi import APIRouter, Depends, Request, Security
from fastapi.responses import JSONResponse
from bedrock_server_manager import (
    PluginBase,
    app_event,
    get_current_user,
    require_permissions,
)


class MyPlugin(PluginBase):
    version = "1.0.0"
    permissions = ["servers:read"]

    @app_event("on_load")
    async def plugin_loaded(self, **kwargs):
        self.router = APIRouter(
            tags=["My Plugin"],
            dependencies=[Depends(get_current_user)],
        )

        @self.router.get(
            "/my_plugin/ui",
            operation_id="my_plugin_native_ui",
            response_class=JSONResponse,
            name="My Plugin UI",
            tags=["plugin-json-ui"],
            dependencies=[
                Security(require_permissions, scopes=["plugins:pages"])
            ],
        )
        async def get_ui(request: Request, server: str = ""):
            if not server:
                return JSONResponse(
                    content={
                        "type": "Alert",
                        "props": {
                            "title": "No server selected",
                            "message": "Choose a server from the sidebar.",
                            "variant": "info",
                        },
                    }
                )

            status = await self.api.system.get_server_running_status(
                {"server_name": server}
            )
            return JSONResponse(
                content={
                    "type": "Container",
                    "children": [
                        {
                            "type": "Text",
                            "props": {"content": f"Status for {server}", "variant": "h1"},
                        },
                        {
                            "type": "Card",
                            "props": {"title": "Runtime"},
                            "children": [
                                {
                                    "type": "StatusIndicator",
                                    "props": {
                                        "status": "running" if status.is_running else "stopped",
                                        "text": "Online" if status.is_running else "Offline",
                                    },
                                }
                            ],
                        },
                    ],
                }
            )
```

## Node schema and conditional rules

Every component node has `{ "type": "<ComponentName>", "props": { ... }, "children": [ ... ] }` (plain string children are also rendered as text). Unknown component types render a dashed red warning box.

Any component supports form-driven conditional props referencing an input's form key (`id` or `name`):

- **`visibleIf`:** Omits the node completely when the rule evaluates to `false`.
- **`disabledIf`:** Sets `props.disabled` to the evaluated boolean.

Supported rule shapes:

```json
{ "field": "enable_feature" }
{ "field": "mode", "equals": "advanced" }
{ "field": "mode", "notEquals": "disabled" }
{ "field": "tier", "in": ["pro", "enterprise"] }
```

When none of `equals`, `notEquals`, or `in` is provided, the rule checks truthiness (`Boolean(formState[field])`).

## Available components

All 34 components below match the frontend's `ComponentRegistry` (`bsm-frontend/frontend/src/features/plugins/componentRegistry.js`). Every component accepts an optional `className` string.

### Layout

| Component | Props | Notes |
|---|---|---|
| `Container` | `className` | Main page wrapper (`div.container`) |
| `Card` | `title`, `className` | Panel with optional header (`h3`) and body |
| `Row` | `gap` (`"10px"`), `className` | Wrapping horizontal flex row |
| `Column` | `gap` (`"10px"`), `flex` (`1`), `className` | Vertical flex column |
| `Divider` | `className` | Horizontal separator (`<hr>`) |
| `Accordion` | `title`, `defaultOpen` (`false`), `className` | Collapsible section |
| `Modal` | `id` *(required)*, `title`, `className` | Dialog opened by `open_modal` matching `id` |
| `Tabs` | `activeTab`, `className` | Tab bar wrapping `Tab` children; defaults to first tab |
| `Tab` | `id` *(defaults to 0-based index)*, `label` (`"Tab N"`), `className` | Tab panel inside `Tabs` |
| `DraggableList` | `items` (`[{id, name?}]`), `onReorderAction`, `className`, `itemClassName` | Reorderable list; renders `item.name \|\| item.id` and triggers `onReorderAction` with `payload.items` set to the new order |

### Forms and inputs

Interactive inputs (`Input`, `Textarea`, `Slider`, `Select`, `Switch`, `Checkbox`, `FileUpload`) bind to local page form state under **`props.id || props.name`**. All except `FileUpload` support `onChangeAction` (triggered immediately on change).

- `Input`, `Textarea`, `Slider`, `Select`, and `FileUpload` use `label` / `ariaLabel` for accessibility (`aria-label`); pair them with a `Label` component (`htmlFor`) when you want a visible field label.
- `Switch` and `Checkbox` render `label` visibly next to the control.
- An `Input` with neither `id` nor `name` is automatically marked `readOnly`.

| Component | Props | Notes |
|---|---|---|
| `Input` | `id`/`name`, `label`, `ariaLabel`, `type` (`"text"`), `value`/`defaultValue`, `placeholder`, `readOnly`, `disabled`, `onChangeAction` | Single-line input |
| `Textarea` | `id`/`name`, `label`, `ariaLabel`, `value`/`defaultValue`, `placeholder`, `rows` (`4`), `readOnly`, `disabled`, `onChangeAction` | Resizable multi-line input |
| `Slider` | `id`/`name`, `label`, `ariaLabel`, `value`/`defaultValue` (`0`), `min` (`0`), `max` (`100`), `step` (`1`), `disabled`, `onChangeAction` | Numeric range slider with live value readout |
| `Select` | `id`/`name`, `label`, `ariaLabel`, `options` (`[{label, value}]`), `value`/`defaultValue`, `disabled`, `onChangeAction` | Dropdown selector |
| `Switch` | `id`/`name`, `label`, `checked`/`defaultChecked` (`false`), `disabled`, `onChangeAction` | Boolean toggle switch |
| `Checkbox` | `id`/`name`, `label`, `checked`/`defaultChecked` (`false`), `disabled`, `onChangeAction` | Boolean checkbox |
| `FileUpload` | `id`/`name`, `label`, `ariaLabel`, `accept`, `disabled` | Stores the chosen `File`; causes `api_call` (`includeFormState: true`) to submit `multipart/form-data` automatically |
| `FileDownload` | `endpoint` *(required)*, `filename` (`"download"`), `label` (`"Download"`), `variant` (`"primary"` \| `"secondary"`), `disabled`, `style` | Authenticated file download button |
| `Button` | `label`, `variant` (`"primary"` \| `"secondary"` \| `"danger"`), `icon`, `disabled`, `onClickAction` | Action button |

### Display, media, and monitoring

| Component | Props | Notes |
|---|---|---|
| `Text` | `content`, `variant` (`"h1"` \| `"h2"` \| `"h3"` \| `"body"`) | Renders `<h1>`, `<h2>`, `<h3>`, or `<p>` |
| `Label` | `content`, `htmlFor` | Visible form `<label>` |
| `Badge` | `content`, `variant` (`"primary"` \| `"secondary"` \| `"success"` \| `"danger"` \| `"warning"`) | Status pill |
| `Alert` | `title`, `message`, `variant` (`"info"` \| `"success"` \| `"warning"` \| `"danger"` \| `"error"`), `icon` | Contextual alert box (auto-selects icon when omitted) |
| `ProgressBar` | `value` (`0`), `max` (`100`), `showLabel` (`true`), `variant` (`"primary"` \| `"success"` \| `"warning"` \| `"danger"`) | Accessible progress bar clamped to `0–100%` |
| `Icon` | `name`, `size` (`20`) | Standalone allowlisted Lucide icon |
| `CodeBlock` | `content`, `title` | Monospace block with copy-to-clipboard button |
| `Image` | `src`, `alt`, `width`, `height` | URL resolved via `resolvePluginUrl` (preserves ingress prefix; blocks `http://` images on `https://` pages) |
| `Link` | `href`, `label`, `target` (`"_self"` \| `"_blank"`), `icon` | Safe link (`/app/...` respects base path; `_blank` adds `noopener noreferrer` and defaults to `ExternalLink` icon) |
| `iframe` | `src`, `title` (`"Plugin content"`), `height` (`"400px"`) | Sandboxed (`allow-scripts allow-forms allow-popups`, `referrerPolicy="no-referrer"`); unsafe or mixed-content URLs render a blocked warning |
| `StatusIndicator` | `status`, `text` | Colored dot (`status-<status>`) followed by `text` |
| `Table` | `headers` (`string[]`), `rows` (`(string \| Node)[][]`) | Table supporting strings or nested component nodes (such as `Badge` or `Button`) inside cells |
| `StatCard` | `label`, `value`, `icon`, `trend` (`"up"` \| `"down"` \| `"neutral"`), `socketTopic`, `dataKey` | Metric card with optional live WebSocket dot-path binding |
| `LogViewer` | `lines` (`string[]`), `height` (`200`), `socketTopic` | Scrolling log view (retains up to 1,000 lines, auto-scrolls with sticky **Scroll to bottom** button) |
| `Chart` | `type` (`"line"` \| `"area"` \| `"bar"` \| `"pie"`), `data`, `xAxis`, `series` (`[{dataKey, color, name}]`), `height` (`300`), `showLegend` (`false`), `layout` (`"horizontal"` \| `"vertical"`), `colors`, `nameKey` (`"name"`), `valueKey` (`"value"`), `socketTopic`, `updateMode` (`"append"` \| `"replace"`), `maxPoints` (`20`) | Recharts visualization supporting static data and live WebSocket streaming |

## Actions

Actions are attached to `Button` (`onClickAction`), inputs (`onChangeAction`), or `DraggableList` (`onReorderAction`).

### `api_call`

Always sends an authenticated HTTP **`POST`** to `endpoint`:

```json
{
  "type": "api_call",
  "endpoint": "/api/my_plugin/submit",
  "payload": {"server_name": "survival"},
  "includeFormState": true,
  "refresh": true,
  "closeModal": true
}
```

- **Request body:** Merges `payload` with `formState` when `includeFormState: true` (`formState` overrides duplicate keys in `payload`). If any field value is a `File` (from `FileUpload`), the frontend sends `multipart/form-data` (`FormData`) instead of JSON (object values are JSON-stringified).
- **Response contract:** The endpoint must return JSON with `status === "success"` or a truthy `task_id` (any other response is treated as an error and shown in an error toast).
- **Post-success behavior:** Shows a toast (`message`, or `"Action started"` / `"Action successful"`), refetches the page schema if `refresh: true` (and ties background `task_id` completion to schema refresh), and closes the active modal if `closeModal: true`.

### `download_file`

Downloads an authenticated file from `endpoint` as `filename` (used automatically by `FileDownload`, or explicitly on a `Button`):

```json
{
  "type": "download_file",
  "endpoint": "/api/my_plugin/export",
  "filename": "report.json"
}
```

### `navigate`

Updates URL query parameters (`params`) **or** switches the loaded Native JSON UI schema endpoint (`url`). If `params` is set, it takes precedence over `url`:

```json
{
  "type": "navigate",
  "params": {"file": "server.properties"}
}
```

```json
{
  "type": "navigate",
  "url": "/my_plugin/details"
}
```

On input `onChangeAction`, pass `dynamicParam` to write the changed input's value into `params[dynamicParam]` automatically (for example, `{"type": "navigate", "dynamicParam": "selected_file"}`).

### `open_modal` and `close_modal`

```json
{"type": "open_modal", "modalId": "confirm_modal"}
{"type": "close_modal"}
```

## Real-time updates (WebSockets)

1. List topics in the root `websocketSubscriptions` array (`{server}` is replaced with the selected server name).
2. Pass a matching `socketTopic` on any streaming component:
   - **`StatCard`:** Uses dot-path `dataKey` to read nested fields from `message.data` (for example, `"process_info.cpu_percent"` on `resource-monitor:{server}`).
   - **`LogViewer`:** Splits incoming string `message.data` on `\n` and appends up to the latest 1,000 lines.
   - **`Chart`:** Appends `message.data` (or replaces when `updateMode: "replace"` or when `message.data` is an array), bounded to `maxPoints` (default `20`).

## Supported icons

`PluginIcon` bundles an explicit allowlist of **18 Lucide icons**:

`Activity`, `AlertCircle`, `CheckCircle2`, `Info`, `Terminal`, `Save`, `Trash2`, `Plus`, `X`, `Upload`, `Download`, `ChevronDown`, `ChevronUp`, `Copy`, `ExternalLink`, `Play`, `Square`, `RotateCcw`

Any other icon name falls back to `Info`.

## Working examples

### Form with conditional field and API submission

```json
{
  "type": "Container",
  "children": [
    {
      "type": "Card",
      "props": {"title": "Plugin Settings"},
      "children": [
        {
          "type": "Switch",
          "props": {
            "id": "enable_webhook",
            "label": "Enable Webhook Notifications",
            "defaultChecked": true
          }
        },
        {
          "type": "Label",
          "props": {
            "content": "Webhook URL",
            "htmlFor": "webhook_url",
            "visibleIf": {"field": "enable_webhook", "equals": true}
          }
        },
        {
          "type": "Input",
          "props": {
            "id": "webhook_url",
            "label": "Webhook URL",
            "type": "url",
            "placeholder": "https://hooks.example.com/...",
            "visibleIf": {"field": "enable_webhook", "equals": true}
          }
        },
        {
          "type": "Button",
          "props": {
            "label": "Save Configuration",
            "icon": "Save",
            "variant": "primary",
            "onClickAction": {
              "type": "api_call",
              "endpoint": "/api/my_plugin/save_settings",
              "includeFormState": true,
              "refresh": true
            }
          }
        }
      ]
    }
  ]
}
```

### Table with nested Badge cells

```json
{
  "type": "Card",
  "props": {"title": "Recent Actions"},
  "children": [
    {
      "type": "Table",
      "props": {
        "headers": ["User", "Action", "Timestamp", "Status"],
        "rows": [
          [
            "admin",
            "Server Start",
            "2026-10-27 10:00",
            {"type": "Badge", "props": {"content": "Success", "variant": "success"}}
          ],
          [
            "admin",
            "Backup Run",
            "2026-10-27 12:00",
            {"type": "Badge", "props": {"content": "Failed", "variant": "danger"}}
          ]
        ]
      }
    }
  ]
}
```

### Real-time monitoring dashboard

```json
{
  "websocketSubscriptions": [
    "resource-monitor:{server}",
    "server_log:{server}"
  ],
  "type": "Container",
  "children": [
    {
      "type": "Text",
      "props": {"content": "Live Server Telemetry", "variant": "h2"}
    },
    {
      "type": "Row",
      "children": [
        {
          "type": "Column",
          "children": [
            {
              "type": "StatCard",
              "props": {
                "label": "CPU Usage (%)",
                "value": "0",
                "icon": "Activity",
                "socketTopic": "resource-monitor:{server}",
                "dataKey": "process_info.cpu_percent",
                "trend": "neutral"
              }
            }
          ]
        },
        {
          "type": "Column",
          "children": [
            {
              "type": "StatCard",
              "props": {
                "label": "Memory (MB)",
                "value": "0",
                "icon": "Save",
                "socketTopic": "resource-monitor:{server}",
                "dataKey": "process_info.memory_mb"
              }
            }
          ]
        }
      ]
    },
    {
      "type": "Card",
      "props": {"title": "Live Console"},
      "children": [
        {
          "type": "LogViewer",
          "props": {
            "socketTopic": "server_log:{server}",
            "lines": ["--- Waiting for logs ---"],
            "height": 300
          }
        }
      ]
    }
  ]
}
```
