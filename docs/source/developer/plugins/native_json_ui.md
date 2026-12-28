# Native JSON UI for Plugins

Bedrock Server Manager lets plugins define native web UI pages with a JSON schema (Schema `2.0.0`) instead of shipping custom React, HTML, or CSS. Pages inherit BSM's active theme, density, authentication, ingress prefix, and WebSocket connection automatically.

- **Interactive Playground:** Open `/app/playground` in the Web UI to build schemas visually, validate them against the Draft-07 JSON Schema, dry-run actions, inspect live `formState`, and simulate WebSocket streams without calling live endpoints.
- **Machine-readable references (in `bsm-frontend`):** `docs/plugin-ui/COMPONENTS.md`, `docs/plugin-ui/component-registry.json`, and `docs/plugin-ui/page-schema.json`.
- **Runnable marketplace examples (in `bsm-market`):** `plugins/dynamic_page_test.py`, `plugins/config_editor.py`, `plugins/friends_list.py`, and `plugins/gamertag_lookup.py`.

## How it works

Define an authenticated FastAPI `GET` route tagged with `plugin-json-ui` that returns a **Page Envelope** (recommended) or a legacy component node / array of nodes. The frontend discovers routes with that tag, loads the schema via `?url=<route_path>`, and renders it inside `PluginRenderer` wrapped by an error boundary.

### URL, server context, and limits

- **Query parameters & selected server:** Query parameters on the page URL (other than `url`) are forwarded to your route, and `?server=<selected_server>` is appended automatically from the sidebar selector unless already set. Switching servers re-fetches your route and resets `formState`, validation errors, and open modals.
- **Same-origin schema URLs:** Only same-origin `http:`/`https:` paths are accepted; protocol-relative (`//`) or backslash (`\`) URLs are rejected.
- **Safety bounds:** Schemas are bounded to a maximum nesting depth of **32**, at most **1,000** nodes, and regex `pattern` strings up to **256** characters.

### Page envelope

Wrap your page in a top-level envelope to configure headings, initial form state, polling, and WebSocket subscriptions (legacy schemas returning a single node or array of nodes directly remain supported):

| Property | Type | Required | Description |
|---|---|---|---|
| `title` | `string` | No | Optional page heading rendered above `body` |
| `description` | `string` | No | Optional subtitle rendered beneath `title` |
| `refreshInterval` | `number` | No | Auto-refresh interval in seconds (values `>= 1000` are treated as milliseconds; effective minimum `1000 ms`) |
| `websocketSubscriptions` | `string[]` | No | WebSocket topics to subscribe to on mount (`{server}` is replaced with the selected server; `{server}` topics are skipped until a server is selected) |
| `initialValues` | `object` | No | Initial `formState` key/value pairs seeded before user interaction |
| `body` | `Node \| Node[]` | Yes | Root component node or array of component nodes (`layout` is accepted as a legacy alias) |

### Minimal authenticated plugin

Include a unique `operation_id`, declare any capability `permissions` your route calls on `self.api`, and guard the route with `Security(require_permissions, scopes=["plugins:pages"])` (or a custom `plugin:<plugin_name>:<perm>` scope):

```python
from fastapi import Depends, Request, Security
from fastapi.responses import JSONResponse
from bedrock_server_manager import (
    PluginBase,
    app_event,
    get_current_user,
    require_permissions,
)


class MyPlugin(PluginBase):
    version = "1.0.0"
    plugin_api_version = ">=1.0,<2.0"
    permissions = ["servers:read"]

    @app_event("on_load")
    async def plugin_loaded(self, **kwargs):
        self.router = self.create_router(
            tags=["My Plugin"],
            dependencies=[Depends(get_current_user)],
        )

        @self.router.get(
            "/ui",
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
                        "title": "My Plugin",
                        "body": {
                            "type": "EmptyState",
                            "props": {
                                "icon": "Server",
                                "title": "No server selected",
                                "description": "Choose a server from the sidebar to inspect its status.",
                            },
                        },
                    }
                )

            status = await self.api.system.get_server_running_status(
                {"server_name": server}
            )
            return JSONResponse(
                content={
                    "title": f"Status for {server}",
                    "description": "Live Bedrock server runtime status.",
                    "body": {
                        "type": "Card",
                        "props": {"title": "Runtime", "icon": "Server"},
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
                }
            )
```

## Conditional rules (`visibleIf` / `disabledIf`)

Every component node has `{ "type": "<ComponentName>", "props": { ... }, "children": [ ... ] }` (plain strings and numbers are also rendered as text). Any component supports `props.visibleIf` (omits the node when `false`) and `props.disabledIf` (sets `props.disabled`), evaluated against `formState`:

| Operator | Type | Description |
|---|---|---|
| `all` | `Rule[]` | Logical AND: every nested rule must be true |
| `any` | `Rule[]` | Logical OR: at least one nested rule must be true |
| `not` | `Rule` | Logical NOT: negates the nested rule |
| `field` | `string` | Form field key (`id` or `name`); alone checks truthiness |
| `equals` / `notEquals` | `any` | Strict equality (`===`) / inequality (`!==`) |
| `in` / `notIn` | `any[]` | Array membership / non-membership |
| `gt` / `gte` / `lt` / `lte` | `number` | Numeric comparisons |
| `contains` | `string \| any` | Substring check for strings or membership check for arrays |
| `isEmpty` | `boolean` | Checks `null`, `undefined`, `""`, or `[]` |

```json
{
  "all": [
    {"field": "enable_webhook", "equals": true},
    {"field": "retry_count", "gte": 1},
    {"not": {"field": "webhook_url", "isEmpty": true}}
  ]
}
```

## Available components

All **39 components** below match `bsm-frontend`'s `ComponentRegistry` (`Schema 2.0.0`). Every component accepts an optional `className` string; props marked with `*` are required.

### Layout (11)

| Component | Props | Notes |
|---|---|---|
| `Container` | `id`, `label` | Standard block wrapper (`id`/`label` used when placed directly inside `Tabs`) |
| `Card` | `title`, `subtitle`, `icon` | Primary section panel with optional header title, subtitle, and icon |
| `Row` | `gap` (`"12px"`), `align`, `justify` | Wrapping horizontal flex row |
| `Column` | `gap` (`"12px"`), `flex` (`1`) | Vertical flex column |
| `Grid` | `columns`, `minColumnWidth` (`"240px"`), `gap` (`"16px"`) | Responsive multi-column grid (auto-fits when `columns` is omitted; collapses to 1 column on narrow screens) |
| `Divider` | — | Horizontal separator (`<hr>`) |
| `Accordion` | `title`*, `defaultOpen` (`false`) | Accessible collapsible panel (`aria-expanded`/`aria-controls`) |
| `Modal` | `id`*, `title` | Focus-trapped dialog controlled by `open_modal` / `close_modal` |
| `Tabs` | `activeTab`, `ariaLabel` (`"Section tabs"`), `onTabChangeAction` | WAI-ARIA tablist with Arrow/Home/End keyboard navigation |
| `Tab` | `id`*, `label`* | Tab pane inside `Tabs` |
| `DraggableList` | `items`* (`object[]`), `labelField`, `descriptionField`, `badgeField`, `itemTemplate` (`Node`), `itemClassName`, `disabled` (`false`), `showMoveButtons` (`true`), `onReorderAction` | Lazy-loaded sortable list; `itemTemplate` supports `{{item.field}}` and `{{index}}` interpolation; `onReorderAction` receives `payload.items` with the new order |

### Inputs (7)

All 7 input components bind to `formState` under **`props.id || props.name`**, render visible `label` and `helpText`, support `ariaLabel`, `required`, `disabled`, and `onChangeAction` (single action or chain), and participate in client-side validation before `api_call` (`includeFormState: true`).

| Component | Props | Notes |
|---|---|---|
| `Input` | `id`/`name`, `label`, `type` (`"text"`), `value`/`defaultValue`, `placeholder`, `helpText`, `required`, `minLength`, `maxLength`, `pattern`, `patternMessage`, `min`, `max`, `step`, `autoComplete`, `readOnly`, `disabled`, `onChangeAction` | Supported `type` values: `text`, `number`, `password`, `email`, `url`, `tel`, `search`, `date`, `time`, `datetime-local`, `color` |
| `Textarea` | `id`/`name`, `label`, `value`/`defaultValue`, `placeholder`, `rows` (`4`), `helpText`, `required`, `minLength`, `maxLength`, `pattern`, `patternMessage`, `readOnly`, `disabled`, `onChangeAction` | Resizable multi-line text field |
| `Select` | `id`/`name`, `label`, `options`*, `value`/`defaultValue`, `placeholder`, `helpText`, `required`, `disabled`, `onChangeAction` | `options` accepts shorthand strings/numbers (`["a", "b"]`) or `{label, value, disabled?}` objects |
| `Slider` | `id`/`name`, `label`, `min` (`0`), `max` (`100`), `step` (`1`), `value`/`defaultValue`, `unit` (`""`), `required`, `helpText`, `disabled`, `onChangeAction` | Stores a number and displays the live value with optional `unit` suffix |
| `Switch` | `id`/`name`, `label`, `checked`/`defaultChecked` (`false`)/`value`, `required`, `helpText`, `disabled`, `onChangeAction` | Boolean toggle switch |
| `Checkbox` | `id`/`name`, `label`, `checked`/`defaultChecked` (`false`)/`value`, `required`, `helpText`, `disabled`, `onChangeAction` | Boolean checkbox |
| `FileUpload` | `id`/`name`, `label`, `accept`, `multiple` (`false`), `dropzone` (`false`), `title`, `description`, `buttonLabel`, `required`, `helpText`, `disabled`, `onChangeAction` | Stores `File` (or `File[]` when `multiple: true`); setting `title` or `description` implicitly enables drag-and-drop dropzone mode; causes `api_call` (`includeFormState: true`) to submit `multipart/form-data` automatically |

### Display and monitoring (19)

| Component | Props | Notes |
|---|---|---|
| `Text` | `content`*, `variant` (`"body"`) | Variants: `h1`, `h2`, `h3`, `h4`, `body`, `muted`, `caption` |
| `Label` | `content`*, `htmlFor` | Standalone visible `<label>` |
| `Badge` | `content`*, `variant` (`"primary"`) | Variants: `primary`, `secondary`, `success`, `danger`, `warning`, `info`, `dark` |
| `TagList` | `tags`* (`(string \| {label, variant?})[]`), `variant` (`"secondary"`), `emptyText` | Horizontal pill list |
| `CopyField` | `label`, `value`*, `secret` (`false`), `helpText` | Read-only value with copy button and optional Show/Hide masking (`secret: true`) |
| `CodeBlock` | `content`*, `title` | Monospace code/command display with copy button |
| `Image` | `src`*, `alt` (`""`), `width`, `height` | Validated via `resolvePluginUrl` (preserves ingress prefix; blocks unsafe schemes and mixed-content `http://` on HTTPS pages) |
| `iframe` | `src`*, `title` (`"Plugin content"`), `height` (`"400px"`) | Sandboxed without `allow-same-origin` (`allow-scripts allow-forms allow-popups`, `referrerPolicy="no-referrer"`) |
| `Link` | `href`*, `label`*, `ariaLabel`, `target` (`"_self"` \| `"_blank"`), `icon` | Uses React Router for `/app/*` when `_self`; external `_blank` links set `rel="noopener noreferrer"` |
| `LogViewer` | `lines`, `height` (`200`), `ariaLabel`, `socketTopic` | Bounded to 1,000 lines, auto-scrolls with sticky **Scroll to bottom**, supports live WebSocket frames |
| `StatCard` | `label`*, `value`*, `subtitle`, `icon`, `trend` (`"up"` \| `"down"` \| `"neutral"`), `trendLabel`, `socketTopic`, `dataKey` | Metric card; `dataKey` extracts nested fields from `message.data` (omit for direct scalar frames) |
| `StatusIndicator` | `status`* (`"running"` \| `"stopped"` \| `"warning"`), `text`* | Colored dot with status text |
| `ProgressBar` | `value` (`0`), `max` (`100`), `label`, `ariaLabel`, `showLabel` (`true`), `variant` (`"primary"` \| `"success"` \| `"warning"` \| `"danger"` \| `"info"`) | Accessible `progressbar` clamped to `0–100%` |
| `Alert` | `title`, `message`, `variant` (`"info"` \| `"success"` \| `"warning"` \| `"danger"` \| `"error"`), `icon` | Callout banner with automatic default icon and ARIA role |
| `Table` | `headers`* (`string[]`), `rows`* (`(string \| number \| Node)[][]`), `caption`, `ariaLabel`, `responsive` (`true`), `emptyMessage` (`"No data available."`) | Mobile-responsive table supporting nested component nodes (such as `Badge`, `Button`, `Link`) inside cells |
| `KeyValueList` | `items` (`[{label, value, monospace?}]`), `entries` (`object`) | Semantic `<dl>` key/value list |
| `EmptyState` | `icon` (`"Info"`), `title`, `description` | Empty-view callout (accepts children for follow-up action buttons) |
| `Icon` | `name`*, `size` (`20`), `ariaLabel` | Standalone allowlisted Lucide icon |
| `Chart` | `type` (`"line"` \| `"bar"` \| `"area"` \| `"pie"`), `data`, `xAxisKey` (`"name"`, legacy alias `xAxis`), `series` (`[{dataKey, name?, color?}]`), `dataKey` (`"value"`, alias `valueKey`), `nameKey` (`"name"`), `showLegend` (`false`), `layout` (`"horizontal"` \| `"vertical"`), `height` (`300`), `ariaLabel`, `colors`, `emptyMessage` (`"No chart data available."`), `socketTopic`, `updateMode` (`"append"` \| `"replace"`), `maxPoints` (`20`) | Lazy-loaded Recharts visualization with rolling WebSocket history |

### Actions (2)

| Component | Props | Notes |
|---|---|---|
| `Button` | `label`*, `ariaLabel`, `variant` (`"primary"` \| `"secondary"` \| `"danger"` \| `"success"` \| `"warning"`), `icon`, `compact` (`false`), `disabled` (`false`), `onClickAction` | Executes a single action or action chain; automatically shows busy state while API/download mutations are pending |
| `FileDownload` | `label` (`"Download"`), `endpoint`*, `filename` (`"download"`), `variant`, `compact` (`false`), `disabled` (`false`) | Triggers an authenticated `download_file` action with busy feedback |

## Actions and action chaining

Action props (`onClickAction`, `onChangeAction`, `onReorderAction`, `onTabChangeAction`) accept either a **single action object** or an **array of actions** executed sequentially. Chaining halts immediately if a confirmation dialog is cancelled, client-side validation fails, or an action returns an error.

Every action accepts an optional `confirm` prompt (`string`, `true`, or `{"title", "message", "confirmLabel", "cancelLabel", "variant": "danger"}`).

| Action `type` | Props (`*` required) | Behavior |
|---|---|---|
| `api_call` | `endpoint`*, `method` (`"POST"`; allows `GET`, `POST`, `PUT`, `PATCH`, `DELETE`), `payload`, `includeFormState` (`false`), `skipValidation` (`false`), `refresh` (`false`), `resetForm` (`false`), `closeModal` (`false`), `confirm` | Calls a same-origin endpoint. Validates form fields when `includeFormState && !skipValidation`; merges `payload` + `formState` (`formState` wins on duplicate keys; auto-switches to `FormData` when `File`/`File[]` is present; omits body on `GET` and on empty `DELETE`). Requires JSON response `status === "success"` or truthy `task_id` (or `null`/empty body) |
| `download_file` | `endpoint`*, `filename` (`"download"`), `confirm` | Downloads a file from a validated same-origin endpoint |
| `navigate` | `route`, `url`, `params`, `replaceParams` (`false`), `dynamicParam`, `confirm` | Routes to an internal SPA path (`route`, e.g. `"/plugins"`), switches the plugin schema endpoint (`url`), or updates query params (`params`; `null`/`undefined`/`""` deletes a key). On `onChangeAction` / `onTabChangeAction`, `dynamicParam` populates `params[dynamicParam]` with the new value |
| `open_modal` | `modalId`*, `confirm` | Opens the `Modal` with matching `props.id` |
| `close_modal` | `confirm` | Closes the currently open `Modal` |
| `refresh` | `confirm` | Refetches the remote dynamic page schema |
| `copy` | `text` (or `content`), `message` (`"Copied to clipboard"`), `confirm` | Copies text to the clipboard and displays a toast |
| `reset_form` | `confirm` | Resets `formState` and validation errors back to initial defaults |
| `set_field` | `field` + `value`, or `fields` (`object`), `confirm` | Updates one or more `formState` fields without a backend call and clears their validation errors |
| `toast` | `message`*, `variant` (`"info"` \| `"success"` \| `"warning"` \| `"error"`), `confirm` | Shows a notification toast |

```json
[
  {
    "type": "api_call",
    "method": "POST",
    "endpoint": "/api/v1/ext/my_plugin/save",
    "includeFormState": true,
    "refresh": true,
    "closeModal": true,
    "confirm": {
      "title": "Apply settings?",
      "message": "This updates the plugin configuration.",
      "confirmLabel": "Apply"
    }
  },
  {
    "type": "toast",
    "message": "Configuration applied",
    "variant": "success"
  }
]
```

## Real-time updates (WebSockets)

1. List topics in the Page Envelope's `websocketSubscriptions` array (`{server}` is replaced with the selected server name).
2. Pass a matching `socketTopic` on any streaming component:
   - **`StatCard`:** Uses dot-path `dataKey` into `message.data` (for example, `"process_info.cpu_percent"` on `resource-monitor:{server}`), or omits `dataKey` for direct scalar frames.
   - **`LogViewer`:** Formats string, array, or object `message.data` chunks (splitting strings on `\n`) and retains up to the latest 1,000 lines.
   - **`Chart`:** Appends incoming point(s) (or replaces when `updateMode: "replace"`), bounded to `maxPoints` (default `20`).

## Supported icons

Icon names are matched case-sensitively against the **44 curated Lucide icons** (unknown names fall back to `Info`):

`Activity`, `AlertCircle`, `AlertTriangle`, `Archive`, `ArrowDown`, `ArrowUp`, `BarChart3`, `Check`, `CheckCircle2`, `ChevronDown`, `ChevronUp`, `Clock`, `Copy`, `Cpu`, `Database`, `Download`, `Edit`, `ExternalLink`, `Eye`, `EyeOff`, `FileText`, `Filter`, `Folder`, `HelpCircle`, `Info`, `Lock`, `Play`, `Plus`, `RefreshCw`, `RotateCcw`, `Save`, `Search`, `Server`, `Settings`, `Shield`, `Square`, `Tag`, `Terminal`, `Trash2`, `Unlock`, `Upload`, `Users`, `Wrench`, `X`

## Working examples

### Page envelope with form validation, presets, and action chaining

```json
{
  "title": "Webhook Notifications",
  "description": "Configure outbound alerts for the selected server.",
  "initialValues": {
    "enable_webhook": true,
    "webhook_url": "",
    "threshold": 80
  },
  "body": {
    "type": "Card",
    "props": {"title": "Settings", "icon": "Settings"},
    "children": [
      {
        "type": "Switch",
        "props": {
          "id": "enable_webhook",
          "label": "Enable Webhook Notifications"
        }
      },
      {
        "type": "Input",
        "props": {
          "id": "webhook_url",
          "label": "Webhook URL",
          "type": "url",
          "placeholder": "https://hooks.example.com/...",
          "required": true,
          "pattern": "^https://.+",
          "patternMessage": "Webhook URL must start with https://",
          "visibleIf": {"field": "enable_webhook", "equals": true}
        }
      },
      {
        "type": "Slider",
        "props": {
          "id": "threshold",
          "label": "CPU Alert Threshold",
          "min": 10,
          "max": 100,
          "step": 5,
          "unit": "%",
          "visibleIf": {"field": "enable_webhook", "equals": true}
        }
      },
      {
        "type": "Row",
        "props": {"gap": "10px"},
        "children": [
          {
            "type": "Button",
            "props": {
              "label": "Save",
              "icon": "Save",
              "variant": "primary",
              "onClickAction": {
                "type": "api_call",
                "method": "PUT",
                "endpoint": "/api/v1/ext/my_plugin/settings",
                "includeFormState": true,
                "refresh": true
              }
            }
          },
          {
            "type": "Button",
            "props": {
              "label": "Reset",
              "icon": "RotateCcw",
              "variant": "secondary",
              "onClickAction": [
                {"type": "reset_form"},
                {"type": "toast", "message": "Form reset to defaults", "variant": "info"}
              ]
            }
          }
        ]
      }
    ]
  }
}
```

### Real-time monitoring dashboard with Grid, StatCards, and LogViewer

```json
{
  "title": "Live Server Telemetry",
  "websocketSubscriptions": [
    "resource-monitor:{server}",
    "server_log:{server}"
  ],
  "body": [
    {
      "type": "Grid",
      "props": {"columns": 2, "gap": "12px"},
      "children": [
        {
          "type": "StatCard",
          "props": {
            "label": "CPU Usage (%)",
            "value": "0",
            "icon": "Cpu",
            "socketTopic": "resource-monitor:{server}",
            "dataKey": "process_info.cpu_percent",
            "trend": "neutral"
          }
        },
        {
          "type": "StatCard",
          "props": {
            "label": "Memory (MB)",
            "value": "0",
            "icon": "Database",
            "socketTopic": "resource-monitor:{server}",
            "dataKey": "process_info.memory_mb"
          }
        }
      ]
    },
    {
      "type": "Card",
      "props": {"title": "Live Console", "icon": "Terminal"},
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
