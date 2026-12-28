# BSM Marketplace

The BSM Marketplace lets administrators connect plugin and theme catalogs (local directories, GitHub repositories, or self-hosted HTTP/HTTPS JSON feeds), browse available items with version-compatibility and update badges, and install or upgrade them from the web UI or HTTP API.

---

## Quick Start (Web UI)

1. Open **Global → BSM Marketplace** in the navigation sidebar.
   - On first use, BSM automatically registers the built-in **BSM Marketplace** catalog (`DMedina559/bsm-market`) so you can browse and install plugins and themes right away. The default source cannot be deleted or retargeted, but can be disabled and re-enabled at any time from **Manage Sources** (or via `PATCH /api/v1/marketplace/sources/{source_id}`). To disable automatic seeding on fresh installs, set `marketplace.seed_default_source` to `false`.
2. (Optional) Click **Manage Sources → Add Source** to connect additional catalogs.
3. Pick a source type (`Local Directory`, `GitHub Repository`, or `HTTP/HTTPS Catalog`), enter its location, and save.
   - BSM validates and fetches the catalog before persisting the source (unless `sync_immediately` is disabled).
4. Browse the **Plugins**, **Themes**, **Installed**, and **Updates** tabs.
5. Click **Install** (or **Upgrade** / **Reinstall**) on any item.
   - For plugins, you can optionally toggle **Enable after install** to load the plugin immediately.
   - Installed themes appear immediately under **Appearance** (`GET /api/v1/themes`).

---

## Supported Source Types

| Source Type | Modes | Location Format | Auth Token | Best For |
| --- | --- | --- | --- | --- |
| `local` | `catalog`, `repo` | Absolute or `~`-expanded directory path (e.g. `/srv/bsm-market`) | Not used | Local development, air-gapped hosts, shared NFS/bind mounts |
| `github` | `catalog`, `repo` | `owner/repo` or `https://github.com/owner/repo` | Optional GitHub PAT (`Bearer`) | Official catalog (`DMedina559/bsm-market`), community repos, private org repos |
| `http_catalog` | `catalog` | `https://example.com/catalog.json` (or `http://...` with `allow_insecure: true`) | Optional `Bearer` token | Self-hosted registries, static object storage, internal LAN mirrors |

### Local Directory (`local`)

Discovery precedence in `catalog` mode:
1. `catalog.json` at the directory root (supports `items`, `plugins`, and `themes` lists).
2. `plugin.json` at the directory root (single-item manifest).
3. Automatic discovery of top-level:
   - Standalone `.py` files defining a `PluginBase` subclass (metadata extracted statically via AST, including `PluginScope` constants and inferred capability categories).
   - Package directories containing `__init__.py` (using `<dir>/plugin.json` if present, otherwise AST inspection of `__init__.py`; non-plugin helper directories are skipped).
   - `.zip` plugin archives validated with `validate_archive` (reading `plugin.json` if present, otherwise requiring a valid `__init__.py` layout).

In `repo` mode, a root `__init__.py` directory is packaged directly as a single plugin. Symlinks are rejected for manifests, artifacts, and packaged directories.

### GitHub Repository (`github`)

- **Releases-first (default when `ref` is omitted)**:
  1. Queries `/repos/{owner}/{repo}/releases/latest`.
  2. If the release attaches a `catalog.json` or `plugin.json` asset, downloads and parses it (stripping `Authorization` across GitHub's blob-storage redirect) and resolves asset filenames against the release's assets.
  3. Otherwise, turns attached `.py`, `.zip`, and `.css` release assets directly into catalog entries.
- **Branch / tag mode (when `ref` is pinned or no release exists)**:
  1. Looks up the repository's default branch if `ref` is omitted.
  2. Fetches `catalog.json` or `plugin.json` via GitHub's Contents API (`Accept: application/vnd.github.raw+json`).
  3. In `repo` mode without a manifest, packages the repository zipball and resolves the branch's latest commit SHA into `ref` so new commits trigger update detection.
- **Conditional caching**: Uses resource-scoped HTTP `ETag` / `If-None-Match` headers to minimize GitHub API rate-limit usage.

### HTTP / HTTPS Catalog (`http_catalog`)

- Fetches a JSON manifest from the configured URL using conditional `ETag` caching (`If-None-Match`).
- Relative `artifact` paths in the manifest are resolved against the catalog URL with `urljoin`.
- By default, requires `https://` and blocks private, loopback, CGNAT, and link-local addresses.
- Set `allow_insecure: true` to allow `http://` and private/LAN hosts (for example, an internal registry on `192.168.x.x` or `127.0.0.1`). Cloud link-local metadata endpoints remain blocked even when `allow_insecure` is enabled.

---

## Catalog & Manifest Schema

A `catalog.json` file can be:
- A JSON object with any combination of `items`, `plugins`, and `themes` arrays (`plugins` defaults entries to `kind: "plugin"`, `themes` defaults entries to `kind: "theme"`).
- A top-level JSON array of entry objects.
- A single-item JSON object (`plugin.json`).

Duplicate `(kind, id)` entries within a source are deduplicated (first entry wins), up to 1,000 entries per source.

### Entry Field Reference

| Field | Required | Type | Description |
| --- | :---: | --- | --- |
| `id` (or `plugin_id`) | Yes | `string` | Unique identifier. Plugins must be valid Python identifiers (1–64 chars, not starting with `_`, not reserved); themes must match `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$` and not collide with built-in theme names. |
| `kind` | No | `"plugin" \| "theme"` | Item type. Defaults to `"plugin"` (or `"theme"` inside a `"themes"` array). |
| `name` | No | `string` | Human-readable display name (defaults to `id`). |
| `version` | No | `string` | SemVer/numeric version string (e.g. `"1.2.0"`, `"1.2.0-rc1"`, `"1.2.0.post1"`). Defaults to `"0.0.0"`. |
| `artifact` | Yes* | `string` | Relative file/directory path, release asset filename, or HTTPS URL (`http_catalog` also accepts `url`). Optional in GitHub `repo` manifests (defaults to repository zipball). |
| `artifact_type` | No | `"py" \| "zip" \| "directory" \| "css"` | Inferred from extension or directory if omitted. |
| `description` | No | `string` | Short summary (bounded to 4,000 chars). |
| `author` | No | `string` | Author name or GitHub owner. |
| `sha256` | No | `string` | 64-char hex SHA-256 digest (optional `sha256:` prefix). Verified before installation when provided. |
| `min_bsm_version` | No | `string` | Minimum compatible BSM version. Blocks install unless `force: true` is passed. |
| `plugin_api_version` | No | `string` | PEP 440 Plugin SDK compatibility specifier (e.g. `">=1.0,<2.0"`). Evaluated against core `PLUGIN_API_VERSION` in the catalog (`api_compatibility`: `"compatible"`, `"incompatible"`, or `"unknown"` when omitted) and enforced before download/installation. |
| `ref` | No | `string` | Optional Git ref, tag, or commit SHA used for artifact fetching and update detection. |
| `permissions` | No | `string[]` | Declared plugin permission scopes displayed on the marketplace card. |
| `license` | No | `string` | SPDX identifier or license name (e.g. `"MIT"`). |
| `license_url` | No | `string` | `http://` or `https://` URL to the license text (unsafe schemes are stripped). |
| `homepage` | No | `string` | `http://` or `https://` project homepage URL. |
| `repository` | No | `string` | `http://` or `https://` source repository URL. |
| `categories` | No | `string[]` | Filterable category slugs (e.g. `"events"`, `"custom-ui"`, `"settings"`, `"credentials"`). |
| `tags` | No | `string[]` | Free-form searchable tags. |
| `release_notes` | No | `string` | Release notes text (bounded to 16,000 chars). |
| `preview_colors` | No | `dict[str, list[str]]` | Theme palette swatches keyed by `"dark"`, `"light"`, or `"default"`, each containing up to 6 hex colors (`#RGB`–`#RRGGBBAA`). Auto-extracted from CSS for local themes when omitted. |

### Example `catalog.json`

```json
{
  "items": [
    {
      "kind": "plugin",
      "id": "example_plugin",
      "name": "Example Plugin",
      "version": "1.2.0",
      "author": "Author Name",
      "description": "Concise summary of the plugin.",
      "artifact": "plugins/example_plugin.py",
      "artifact_type": "py",
      "sha256": "<64-char-hex-digest>",
      "min_bsm_version": "4.2.0",
      "plugin_api_version": ">=1.0,<2.0",
      "permissions": ["servers:read"],
      "license": "MIT",
      "license_url": "https://opensource.org/licenses/MIT",
      "categories": ["utility"],
      "tags": ["example"]
    }
  ],
  "themes": [
    {
      "id": "amethyst",
      "name": "Amethyst",
      "version": "1.0.0",
      "author": "Author Name",
      "description": "Custom purple palette.",
      "artifact": "themes/amethyst.css",
      "artifact_type": "css",
      "preview_colors": {
        "dark": ["#0f0b16", "#181223", "#221a32", "#c28aea"],
        "light": ["#f2f0f7", "#fcfcfd", "#e3ddee", "#47136c"]
      }
    }
  ]
}
```

---

## HTTP API & Permissions

Marketplace operations use dedicated `marketplace:*` permissions for source/catalog management, while installing or upgrading items enforces the target domain's permission:

| Endpoint | Operation ID | Required Permission |
| --- | --- | --- |
| `GET /api/v1/marketplace/sources` | `list_marketplace_sources` | `marketplace:read` |
| `GET /api/v1/marketplace/catalog` | `get_marketplace_catalog` | `marketplace:read` |
| `POST /api/v1/marketplace/sources` | `create_marketplace_source` | `marketplace:manage` |
| `PATCH /api/v1/marketplace/sources/{source_id}` | `update_marketplace_source` | `marketplace:manage` |
| `POST /api/v1/marketplace/sources/sync` | `sync_all_marketplace_sources` | `marketplace:manage` |
| `POST /api/v1/marketplace/sources/{source_id}/sync` | `sync_marketplace_source` | `marketplace:manage` |
| `DELETE /api/v1/marketplace/sources/{source_id}` | `delete_marketplace_source` | `marketplace:delete` |
| `POST /api/v1/marketplace/install` | `install_marketplace_item` | `plugins:manage` (`kind="plugin"`) or `themes:manage` (`kind="theme"`) |
| `POST /api/v1/marketplace/{item_id}/upgrade` | `upgrade_marketplace_item` | `plugins:manage` (`kind="plugin"`) or `themes:manage` (`kind="theme"`) |

Related destructive endpoints outside `/api/v1/marketplace/*`:
- `DELETE /api/v1/plugins/{plugin_name}` requires `plugins:delete` (and additionally `credentials:delete` when `purge_credentials=true`).
- `DELETE /api/v1/themes/{theme_name}` requires `themes:delete`.

---

## Provenance, Upgrades & Caching

- **Catalog cache**: Cached in SQLite (`marketplace_sources.cached_catalog`) with a default 15-minute TTL. Browsing `/api/v1/marketplace/catalog` lazily refreshes stale enabled sources concurrently (up to 4 in flight) with per-source locking to coalesce duplicate refreshes.
- **Internet connectivity pre-check**: Before contacting remote `github` or public `http_catalog` sources, BSM runs the same internet connectivity check used for Bedrock downloads (`check_internet_connectivity`). Explicit remote source creation (with `sync_immediately`), single-source sync, and remote installs fail fast with HTTP `503` when offline. Batch syncs (`POST /api/v1/marketplace/sources/sync`) and lazy catalog refreshes check connectivity once, record `last_error` on remote sources, and continue serving cached catalogs as well as `local` and LAN (`allow_insecure: true`) sources without failing.
- **Installation provenance**: Successful installs and upgrades record `source_id`, `source_name`, `source_plugin_id`, `installed_version`, `installed_ref`, and `sha256` in `marketplace_installations` (themes are keyed as `theme:<name>`).
- **Lifecycle sync**:
  - Renaming a source automatically propagates the new `source_name` to tracked installations.
  - Deleting a plugin or theme removes its provenance record.
  - Manually uploading a plugin (`POST /api/v1/plugins/upload?overwrite=true`) or theme (`POST /api/v1/themes/upload?overwrite=true`) clears stale marketplace provenance so the UI never reports outdated hashes or versions.
- **Scheduled refresh**: BSM registers the built-in `system:sync_marketplace_sources` scheduler task (`{"force": false}`). If any enabled source fails to sync, the scheduled run reports an error so administrators can inspect `last_error` in **Manage Sources**.

---

## Security & Integrity Model

- **SSRF protection**: Every remote catalog request, artifact download, and redirect hop (up to 5 hops) is validated off the event loop via `validate_remote_url_async` and enforced at connection time through `ValidatedResolver` (with DNS caching disabled) to prevent DNS rebinding. Private, loopback, CGNAT (`100.64.0.0/10`), multicast, reserved, unspecified, IPv6-mapped IPv4, and link-local cloud-metadata IPs (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254`) are blocked both as literals and via DNS resolution. HTTPS-to-HTTP downgrades are rejected unless `allow_insecure` is set.
- **Credential isolation & origin binding**: Source tokens are stored outside SQLite in private `0600` files under `<config_dir>/credentials/marketplace_sources/<source_id>.json` (symlinks rejected prior to path resolution, directory created lazily on write) and are never returned by any API endpoint. `Authorization` headers are stripped on every HTTP redirect and scoped strictly to the configured GitHub repository API prefix or exact HTTP catalog origin. Retargeting an authenticated source to a different GitHub repository or HTTP origin requires explicitly clearing (`clear_token: true`) or replacing the stored token.
- **Resource & archive bounds**: Remote catalog responses are capped at 5 MiB; plugin downloads default to `web.max_plugin_upload_bytes` (50 MiB) and theme downloads default to `web.max_theme_upload_bytes` (2 MiB). ZIP archives and GitHub zipball repacks enforce entry-count and streamed actual uncompressed-byte ceilings.
- **Metadata sanitization**: `homepage`, `repository`, and `license_url` are restricted to `http://`/`https://` URLs without embedded credentials; `preview_colors` only accepts valid hex colors; theme CSS is validated against binary NULs, unbalanced braces, and HTML/script markup.

---

## Troubleshooting

- **No internet connectivity (`503`)**: Remote `github` and public `http_catalog` operations require outbound internet access. Offline hosts can still browse cached catalogs and sync `local` or LAN (`allow_insecure: true`) sources.
- **Source creation fails with `400`**: Verify the directory path, `owner/repo` slug, or HTTPS URL. For LAN/HTTP catalogs, enable **Allow insecure HTTP / LAN** (`allow_insecure: true`).
- **GitHub rate limits (`403`)**: Add a read-only GitHub Personal Access Token to the source to raise the API rate limit from 60 to 5,000 requests/hour.
- **SHA-256 mismatch (`400`)**: The artifact changed after `catalog.json` was generated. Regenerate hashes in the catalog (e.g. `python3 scripts/sync_catalog.py` in `bsm-market`) and re-sync the source.
- **Incompatible BSM version (`400`)**: Upgrade BSM or pass `force: true` (**Install Anyway** / **Upgrade Anyway**) to override `min_bsm_version`.
- **Incompatible Plugin API (`400`)**: The plugin declares a `plugin_api_version` specifier incompatible with core's `PLUGIN_API_VERSION`. `force: true` does not bypass Plugin API incompatibility; update BSM or install a plugin release matching the active Plugin API.
- **Ambiguous item ID (`400`)**: When a source contains both a plugin and a theme with the same `id`, pass `"kind": "plugin"` or `"kind": "theme"` explicitly.
