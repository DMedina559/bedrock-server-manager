# HTTP API and clients

BSM exposes a versioned, typed HTTP API under `/api/v1` for integrations and the frontend. While the host is running:

- `GET /api/versions` (public, unversioned) returns supported HTTP API versions, OpenAPI and WebSocket endpoints, the active `plugin_api_version`, and deprecation/sunset metadata.
- `GET /api/v1/openapi.json` provides the OpenAPI 3.1 schema for HTTP API `v1`.
- `/docs` provides interactive Swagger UI with a built-in API version selector.
- `GET /api/health` is an unversioned readiness probe alias matching `GET /api/v1/health`.

All versioned responses include `X-BSM-API-Version`. When an older API version is deprecated, responses also include RFC 9745 `Deprecation` (`@<unix-timestamp>`), RFC 8594 `Sunset`, and `Link: <...>; rel="successor-version"` headers (all exposed via CORS).

Inspect the running installation's schema before constructing requests; model fields and routes can change between releases.

## Authenticate

- **Named integration tokens (recommended for scripts and automation):** Create a scoped integration token (`bsm_it_...`) under **Account → Integrations** (`POST /api/v1/account/tokens`, requires recent interactive verification) with only the permissions and servers the integration requires, and pass `Authorization: Bearer bsm_it_...`. Integration tokens survive interactive session logouts and can be rotated or revoked independently.
- **Interactive login sessions:** Submit form-encoded `username` and `password` (plus optional `otp`, `remember_me`, `remember_device`, or `trusted_device_token`; or complete WebAuthn passkey authentication via `POST /api/v1/auth/passkey/options` and `/api/v1/auth/passkey/verify`) to `POST /api/v1/auth/token`. If MFA is required, BSM returns `401` with `X-BSM-MFA: required` (or `X-BSM-MFA: passkey` for passkey-only accounts). Browser clients send `X-BSM-Auth-Mode: cookie` for `HttpOnly` session cookies and pass `X-CSRF-Token` (from `X-BSM-CSRF-Token`) on state-changing requests.
- **Recent authentication step-up:** Sensitive account and security routes return `403` with `X-BSM-Recent-Auth: required` until the interactive session verifies within the last 5 minutes via `POST /api/v1/account/security/verify` (or passkey step-up).

```sh
# 0. Discover supported API versions
curl http://127.0.0.1:11325/api/versions

# 1. Obtain a session bearer token (add -d "otp=123456" if TOTP MFA is enabled)
curl -X POST http://127.0.0.1:11325/api/v1/auth/token \
  -d "username=admin&password=your-password"

# 2. Step-up verify, then mint a scoped integration token (201 Created)
curl -X POST http://127.0.0.1:11325/api/v1/account/security/verify \
  -H "Authorization: Bearer <session_jwt>" \
  -H "Content-Type: application/json" \
  -d '{"password": "your-password"}'

curl -X POST http://127.0.0.1:11325/api/v1/account/tokens \
  -H "Authorization: Bearer <session_jwt>" \
  -H "Content-Type: application/json" \
  -d '{"name": "ci-bot", "permissions": ["servers:read", "backups:create"], "expires_in_days": 30}'
```

Do not put tokens in URLs or commit them to scripts. Permissions are enforced by route dependencies (`x-bsm-access` in OpenAPI); see [HTTP permissions and browser authentication](../developer/http_access.md) and the [shutdown guide](web_runtime.md).

## Handle responses, errors, and background tasks

- **Errors:** Failed requests return a structured error envelope (`{"error": {"code": "...", "message": "..."}}`). Session invalidation sets `X-BSM-Session-Invalid: 1`; enforced admin MFA onboarding sets `X-BSM-MFA-Enrollment: required`.
- **Asynchronous tasks (`202 Accepted`):** Long-running operations (installs, backups, restores, batch addon changes) return a `task_id`. Poll `GET /api/v1/tasks/status/{task_id}` (or listen to `task:<task_id>` over `/api/v1/ws`) through terminal completion instead of treating acceptance as success.
- **Shutdown:** During shutdown, new `/api/v1/*` mutations receive HTTP `503`. A shutdown response with HTTP `202` confirms acceptance, not completed cleanup. Avoid blindly retrying destructive operations after a lost connection; inspect current server/task state first.

```sh
curl -H "Authorization: Bearer bsm_it_your_token" \
  http://127.0.0.1:11325/api/v1/tasks/status/<task_id>
```

## Key API patterns

### Batch addon mutations and optional restart

All addon mutation endpoints (`addons:manage`) accept batch arrays, optional `stop_start_server` (default `false`) and `restart_only_on_success` (default `true`), and return `202 Accepted`:

```sh
# Install one or more staged addons with optional stop/restart
curl -X POST http://127.0.0.1:11325/api/v1/server/survival/addon/install \
  -H "Authorization: Bearer bsm_it_your_token" \
  -H "Content-Type: application/json" \
  -d '{"files": ["pack1.mcaddon"], "stop_start_server": true, "restart_only_on_success": true}'

# Enable / disable / uninstall (POST .../addon/enable, POST .../addon/disable, DELETE .../addon/uninstall)
curl -X POST http://127.0.0.1:11325/api/v1/server/survival/addon/enable \
  -H "Authorization: Bearer bsm_it_your_token" \
  -H "Content-Type: application/json" \
  -d '{"addons": [{"pack_uuid": "00000000-0000-0000-0000-000000000001", "pack_type": "behavior"}]}'
```

`POST .../addon/reorder` (`{"pack_type", "uuids", ...}`) and `POST .../addon/subpack` (`{"pack_uuid", "pack_type", "subpack_name", ...}`) accept the same lifecycle flags.

### Standardized batch server access-control endpoints

Allowlist, permission, and ban endpoints accept typed `players` arrays and return `BatchOperationResponse` (`applied`, `skipped`, `failed`):

- **Permissions (`permissions:read` / `permissions:manage`):** `GET /api/v1/server/{server_name}/permissions/get` returns only entries configured in that server's `permissions.json` (use `GET /api/v1/players/get` for the global player directory). `POST .../permissions/set` takes `{"players": [{"xuid": "...", "name": "...", "permission": "operator"}]}`.
- **Allowlist (`allowlist:read` / `allowlist:manage`):** `POST .../allowlist/add` takes `{"players": [{"name": "Steve", "ignoresPlayerLimit": false}]}`; `DELETE .../allowlist/remove` takes `{"players": ["Steve"]}`.
- **Bans (`bans:read` / `bans:manage`):** `POST .../bans/add` takes `{"players": [{"xuid": "...", "name": "...", "reason": "..."}]}`; `DELETE .../bans/remove` takes `{"players": ["<xuid>"]}`.

### Selectable account permissions, invitations, and previews

- `GET /api/v1/access/policy` (`account:read`): Catalog of built-in and plugin permissions.
- `GET/PUT /api/v1/access/users/{user_id}/permissions` & `POST .../permissions/preview` (`access:manage`): Switch an account between `"role"` and `"custom"` permissions (`{"mode": "custom", "permissions": [...]}`).
- `GET/PUT /api/v1/access/users/{user_id}/servers` & `POST .../servers/preview` (`access:manage`): Restrict an account to `"assigned"` servers (`{"mode": "assigned", "grants": [{"server_id": "<32-hex>", "permissions": [...]}]}`).
- `POST /api/v1/account/tokens/preview` (`tokens:manage`): Preview effective scopes before creating a token.
- `POST /api/v1/register/generate-token` (`users:manage`, plus `access:manage` for `"custom"`): Create a 24-hour invitation with `{"role", "permission_mode", "permissions"}`.
- Callers cannot grant permissions they do not hold (`403`), cannot modify their own permissions (`409`), and cannot remove `users:manage`/`access:manage` from the last active admin (`409`).

### Custom Bedrock server ZIP uploads

- `GET /api/v1/downloads/list` (`downloads:read`): List uploaded custom ZIPs and metadata.
- `POST /api/v1/downloads/custom/upload?overwrite=false` (`downloads:manage`, multipart `file`): Upload and validate a custom server `.zip` (`409` on conflict unless `overwrite=true`, `413` above `web.max_content_upload_bytes`).
- `DELETE /api/v1/downloads/custom/{filename}` (`downloads:delete`): Delete a custom ZIP.
- Pass `"server_version": "CUSTOM"` and `"server_zip_path": "<filename>.zip"` to `POST /api/v1/server/install`.

## Upgrade integrations

Negotiate the target version via `GET /api/versions` and regenerate generated clients from `/api/v1/openapi.json` after contract changes. Verify request names, nullable fields, response models, and error handling against the installed backend. Plugin-defined routes are mounted under `/api/v1/ext/{plugin_id}/...` and define their own contracts and authentication requirements.

### Transitional compatibility (4.2.x)

Throughout the `4.2.x` release cycle, BSM provides an isolated transitional compatibility layer (`LegacyApiCompatMiddleware`) so existing unversioned clients keep working while migrating to `/api/v1`:

| Request | Behavior |
|---|---|
| `/api/v1/servers` | Canonical explicit `v1` |
| `/api/servers` | Implicit `v1` alias (deprecated; emits `X-BSM-API-Version: v1`, RFC 9745 `Deprecation`, and `Link: <...>; rel="successor-version"`) |
| `/api/openapi.json` | Deprecated alias to `/api/v1/openapi.json` |
| `/auth/*` (e.g. `/auth/token`, `/auth/logout`, `/auth/passkey/*`) | Deprecated alias to `/api/v1/auth/*` |
| `/audit-log/*` | Deprecated alias to `/api/v1/audit-log/*` |
| `/ws` | Deprecated alias to `/api/v1/ws` |
| `/api/v2/servers` (unmounted version) | Explicitly rejected (`404`, `error.code="not_found"`, `error.details.reason="unsupported_api_version"`); never falls back to `v1` |

- Unspecified versions always resolve to **`v1` (never `latest`)**, even if `v2` is introduced before the transitional layer is removed in `4.3.0+`.
- Legacy routes are excluded from `/api/v1/openapi.json` and pass through the exact same authentication, CSRF/Origin checks, body/upload limits, permissions, and handlers as explicit `/api/v1/*` requests.

Use [WebSockets](websockets.md) (`/api/v1/ws`) for live notifications; use HTTP state reads to reconcile after reconnecting.
