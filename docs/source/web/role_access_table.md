# Accounts, roles and access

BSM authenticates dashboard and API users. Its roles control management access, independently of Minecraft allowlists and player permissions.

| Role | Typical scope |
|---|---|
| User | Authenticated views and permitted account/task operations |
| Moderator | Operational actions such as starting/stopping servers and editing supported player-access files |
| Administrator | Installation, destructive maintenance, users, global settings, plugins and runtime control |

Permissions are attached to individual routes. This table summarizes the roles; it is not a promise that every endpoint in a category has the same policy. Task operations can also depend on task ownership. Consult the running API documentation and route implementation for an integration's exact requirements.

Authentication endpoints and invitation registration have their own public/token-based flows. Plugin endpoints must explicitly apply their required authentication dependencies.

## Manage user accounts, selectable permissions, and per-server access

Administrators can inspect accounts in **Users**, create invitations, and edit a user's role, active status, account permissions, and server access policy. Confirm the intended account before saving access changes. Invitation expiry is reported when the invitation is created.

### Selectable account permissions (`role` vs. `custom`)

Every account uses one of two permission modes, managed via `GET/PUT /api/v1/access/users/{user_id}/permissions` and previewed with `POST /api/v1/access/users/{user_id}/permissions/preview` (requires `access:manage`):

- **`role` (default):** Effective permissions come from the account's base role (`user`, `moderator`, or `admin`).
- **`custom`:** Effective permissions are the explicitly selected permission list plus personal account permissions (`account:read`, `account:manage`, `sessions:manage`, `tokens:manage`, `health:read`, `plugins:pages`, `runtime:metrics`, `tasks:read`). Changing an account's base role via `POST /api/v1/users/{user_id}/role` clears custom permissions and reverts the account to `role` mode.

Administrative guardrails enforced on all account and invitation permission changes:

- **Delegation ceiling:** An actor modifying another account's permissions (or creating a custom-permission invitation) cannot grant any permission the actor does not hold (`403`).
- **Self-modification & lockout protection:** Administrators cannot edit their own account permissions (`409`), and cannot remove `users:manage` or `access:manage` from (or disable, demote, or delete) the last active full administrator (`409`).

### Per-server access grants

Administrators can leave an account's server access unrestricted (`all`) or restrict it to `assigned` servers (`GET/PUT /api/v1/access/users/{user_id}/servers`) with specific server-scoped permissions (for example, `servers:read`, `servers:lifecycle`, `servers:command`, and `backups:create`). Per-server assignments narrow access within the account's **effective account permissions** (either its role defaults or its custom permission selection)—they never grant a permission the account does not hold. Use `POST /api/v1/access/users/{user_id}/servers/preview` to inspect effective capabilities before saving.

### Role and permission reference

<!-- BEGIN GENERATED PERMISSIONS -->
BSM defines 73 built-in permissions across 28 categories, plus dynamic plugin permissions (`plugin:<plugin_name>:<perm>`). Default role grants remain an upper bound; credentials, server assignments and MFA policy can narrow effective access.

| Permission | Category | `user` | `moderator` | `admin` | Server-scoped? | Delegatable to integration tokens? |
|---|---|---|---|---|---|---|
| `access:manage` | access | — | — | Yes | No | **No** |
| `account:manage` | account | Yes | Yes | Yes | No | **No** |
| `account:read` | account | Yes | Yes | Yes | No | Yes |
| `addons:manage` | addons | — | — | Yes | Yes | Yes |
| `addons:read` | addons | — | Yes | Yes | Yes | Yes |
| `allowlist:manage` | allowlist | — | Yes | Yes | Yes | Yes |
| `allowlist:read` | allowlist | — | Yes | Yes | Yes | Yes |
| `application:logs` | application | — | — | Yes | No | Yes |
| `audit:read` | audit | — | — | Yes | No | Yes |
| `backups:create` | backups | — | Yes | Yes | Yes | Yes |
| `backups:delete` | backups | — | Yes | Yes | Yes | Yes |
| `backups:destinations` | backups | — | — | Yes | Yes | Yes |
| `backups:export` | backups | — | — | Yes | Yes | Yes |
| `backups:manage` | backups | — | Yes | Yes | Yes | Yes |
| `backups:prune` | backups | — | Yes | Yes | Yes | Yes |
| `backups:read` | backups | — | Yes | Yes | Yes | Yes |
| `backups:restore` | backups | — | Yes | Yes | Yes | Yes |
| `bans:manage` | bans | — | — | Yes | Yes | Yes |
| `bans:read` | bans | — | — | Yes | Yes | Yes |
| `content:delete` | content | — | — | Yes | Yes | Yes |
| `content:manage` | content | — | — | Yes | Yes | Yes |
| `content:read` | content | — | Yes | Yes | Yes | Yes |
| `credentials:delete` | credentials | — | — | Yes | No | **No** |
| `credentials:manage` | credentials | — | — | Yes | No | **No** |
| `credentials:read` | credentials | — | — | Yes | No | **No** |
| `diagnostics:read` | diagnostics | — | — | Yes | No | Yes |
| `downloads:delete` | downloads | — | — | Yes | No | Yes |
| `downloads:manage` | downloads | — | — | Yes | No | Yes |
| `downloads:prune` | downloads | — | — | Yes | No | Yes |
| `downloads:read` | downloads | — | Yes | Yes | No | Yes |
| `health:read` | health | Yes | Yes | Yes | No | Yes |
| `marketplace:delete` | marketplace | — | — | Yes | No | Yes |
| `marketplace:manage` | marketplace | — | — | Yes | No | Yes |
| `marketplace:read` | marketplace | — | — | Yes | No | Yes |
| `permissions:manage` | permissions | — | Yes | Yes | Yes | Yes |
| `permissions:read` | permissions | — | Yes | Yes | Yes | Yes |
| `players:manage` | players | — | Yes | Yes | No | Yes |
| `players:read` | players | — | Yes | Yes | No | Yes |
| `plugins:delete` | plugins | — | — | Yes | No | Yes |
| `plugins:manage` | plugins | — | — | Yes | No | Yes |
| `plugins:pages` | plugins | Yes | Yes | Yes | No | Yes |
| `plugins:read` | plugins | — | — | Yes | No | Yes |
| `properties:manage` | properties | — | Yes | Yes | Yes | Yes |
| `properties:read` | properties | — | Yes | Yes | Yes | Yes |
| `runtime:metrics` | runtime | Yes | Yes | Yes | No | Yes |
| `runtime:read` | runtime | — | — | Yes | No | Yes |
| `runtime:restart` | runtime | — | — | Yes | No | Yes |
| `runtime:shutdown` | runtime | — | — | Yes | No | Yes |
| `scheduler:delete` | scheduler | — | — | Yes | No | Yes |
| `scheduler:manage` | scheduler | — | — | Yes | No | Yes |
| `scheduler:read` | scheduler | — | — | Yes | No | Yes |
| `servers:command` | servers | — | Yes | Yes | Yes | Yes |
| `servers:configure` | servers | — | — | Yes | Yes | Yes |
| `servers:delete` | servers | — | — | Yes | Yes | Yes |
| `servers:inspect` | servers | — | Yes | Yes | Yes | Yes |
| `servers:install` | servers | — | — | Yes | Yes | Yes |
| `servers:lifecycle` | servers | — | Yes | Yes | Yes | Yes |
| `servers:logs` | servers | — | Yes | Yes | Yes | Yes |
| `servers:read` | servers | Yes | Yes | Yes | Yes | Yes |
| `sessions:admin` | sessions | — | — | Yes | No | **No** |
| `sessions:manage` | sessions | Yes | Yes | Yes | No | **No** |
| `settings:manage` | settings | — | — | Yes | No | Yes |
| `settings:read` | settings | — | — | Yes | No | Yes |
| `tasks:read` | tasks | Yes | Yes | Yes | No | Yes |
| `themes:delete` | themes | — | — | Yes | No | Yes |
| `themes:manage` | themes | — | — | Yes | No | Yes |
| `tokens:manage` | tokens | Yes | Yes | Yes | No | **No** |
| `users:delete` | users | — | — | Yes | No | **No** |
| `users:manage` | users | — | — | Yes | No | **No** |
| `users:read` | users | — | Yes | Yes | No | Yes |
| `worlds:manage` | worlds | — | — | Yes | Yes | Yes |
| `worlds:read` | worlds | Yes | Yes | Yes | Yes | Yes |
| `worlds:reset` | worlds | — | — | Yes | Yes | Yes |
<!-- END GENERATED PERMISSIONS -->

```{figure} ../../images/web_users_page.png
:alt: User Management listing BSM accounts, assigned roles and active status
:width: 600px
:align: center

The user list shows account roles and whether each account is active.
```

```{figure} ../../images/web_manage_user.png
:alt: Edit User dialog with a BSM role selector and account activation control
:width: 600px
:align: center

Edit the selected account's BSM role and active status.
```

## Your account, MFA, sessions, and integration tokens

Open **Account** to manage your profile, security credentials, and API integrations across five tabs:

- **Sessions:** Inspect active login sessions (`bsm-cli auth sessions`), rename devices, revoke individual or all other sessions, and manage remembered trusted devices.
- **Integrations:** Create, preview, rotate, and revoke named integration tokens (`bsm_it_...`) scoped to specific permissions, optional assigned servers, and an expiration window.
- **My access:** Inspect your effective role, global permissions, and per-server access grants.
- **Activity:** Review recent account security events (logins, MFA changes, token and session changes).
- **Password & MFA:** Update your password, enroll a TOTP authenticator app with single-use recovery codes, and register **WebAuthn Passkeys** for passwordless sign-in and step-up verification. Sensitive account and destructive changes require recent authentication verification (`X-BSM-Recent-Auth: required`, valid for 5 minutes / 300 seconds).

### Passkeys, TOTP MFA, and trusted devices

- **WebAuthn Passkeys:** Each user can register up to 20 passkeys (`POST /api/v1/account/security/passkeys/register/options` and `/verify`) with user verification required (`uv=required`). Passkeys support direct passwordless sign-in from the login page (`POST /api/v1/auth/passkey/options` and `/verify`) and satisfy recent-auth step-up prompts (`POST /api/v1/account/security/passkeys/verify/options` and `/verify`). Accounts with at least one registered passkey and no TOTP enrolled automatically require passkey sign-in (`401` with `X-BSM-MFA: passkey`); enrolling TOTP allows password + TOTP sign-in alongside passkeys.
- **TOTP MFA & recovery codes:** Enrolling an authenticator app (`POST /api/v1/account/security/mfa/enroll` and `/confirm`) generates a 160-bit Base32 TOTP secret (SHA-1, 6 digits, 30-second period) and **10 single-use 20-character hexadecimal recovery codes**. Store recovery codes offline; if you lose your authenticator and have no passkey or recovery code, an administrator can clear MFA from **Users** (`DELETE /api/v1/access/users/{user_id}/mfa`, requires `sessions:admin`) or locally via `bedrock-server-manager reset-mfa <user>`. When `security.require_admin_mfa` is enabled in Global Settings, `admin` accounts and any custom-permission account holding privileged admin capabilities (`users:manage`, `access:manage`, `settings:manage`, or `plugins:manage`) are restricted to onboarding and account-security routes until TOTP or a passkey is configured.
- **Trusted devices:** Checking **Remember this device for 30 days** during MFA verification registers a device cookie (`bsm_trusted_device_<owner_id>`, opaque token prefix `bsm_td_`) valid for 30 days (up to 20 trusted devices per user); non-cookie API clients pass the token in `X-BSM-Trusted-Device-Token`. Manage or revoke trusted devices from **Account → Sessions** or via `bsm-cli api call list_trusted_devices` / `revoke_trusted_devices`.

### Integration tokens (`bsm_it_...`)

Integration tokens allow scripts, CI/CD pipelines, and `bsm-cli auth login --token` to authenticate without interactive cookies or MFA prompts:

- Each user can maintain up to 100 active tokens (`tokens:manage`), and administrators can inspect or revoke any user's tokens (`access:manage`).
- A token's requested scopes cannot include non-delegatable permissions (`access:manage`, `account:manage`, `credentials:read`, `credentials:manage`, `credentials:delete`, `sessions:manage`, `sessions:admin`, `tokens:manage`, `users:manage`, and `users:delete`).
- Effective token permissions are evaluated **live** on every request as the intersection of the token's granted scopes and the owning user's current effective account permissions (role or custom) and server assignments. If the owning user's permissions are reduced, server access is removed, or account is disabled, the token immediately loses that access without needing manual revocation.

### Invitations and password requirements

- **Invitations:** Administrators create single-use registration links (`POST /api/v1/register/generate-token`, requires `users:manage`) choosing the invitee's initial `role` (`user`, `moderator`, or `admin`), `permission_mode` (`"role"` or `"custom"`), and an optional `permissions` list when `permission_mode` is `"custom"`. Custom-permission invitations also require `access:manage` and are bounded by the creator's delegation ceiling. Invitations expire after **24 hours**.
- **Password policy:** Passwords must be at least **8 characters** (up to **1024 UTF-8 bytes**), contain at least **4 distinct characters**, and not appear in the packaged common-passwords blocklist. Changing a password revokes all other sessions and trusted devices for that account.

### Security audit log

Administrators (`audit:read`) can paginate the structured security and administrative audit trail (newest first) in the Web UI (**Audit Log**, `GET /api/v1/audit-log/list?limit=100&offset=0`, `limit` 1–500) or from the CLI (`bsm-cli audit --limit 100 --offset 0`).

Your BSM role describes access to the manager; it does not grant Minecraft operator permissions. See [HTTP permissions and browser authentication](../developer/http_access.md) for full details on scopes, MFA, passkeys, and token policies.

```{figure} ../../images/web_account_page.png
:alt: My Account page with profile information and a password-change form
:width: 600px
:align: center

Inspect your own account profile and update your password.
```

## Runtime shutdown and restart

Runtime status requires an administrator (`runtime:read`). Shutdown (`runtime:shutdown`) and restart (`runtime:restart`) accept administrator authentication (including scoped integration tokens) or the separate private per-instance local credentials (`X-BSM-Shutdown-Token` and `X-BSM-Restart-Token`) used by the local CLI. Each local credential grants only its single route and must be protected with the configuration directory. See [runtime control](../extras/web_runtime.md).

## Grant access deliberately

Give each person their own account and the minimum role needed for their work. Review invitation expiry and account access when responsibilities change. Changing a BSM role does not change a player's Bedrock operator status.
