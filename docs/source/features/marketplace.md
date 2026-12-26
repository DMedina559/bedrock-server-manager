# BSM Marketplace

The BSM Marketplace lets administrators configure plugin and theme sources, browse catalogs with compatibility and update indicators, and install or upgrade items directly from the web UI or HTTP API.

## Supported Source Types

| Source Type | Modes | Description |
| --- | --- | --- |
| `local` | `catalog`, `repo` | Reads a local directory containing `catalog.json`, `plugin.json`, or auto-discovered standalone `.py`, package directories, and `.zip` plugins. |
| `github` | `catalog`, `repo` | Fetches releases (preferred when `ref` is omitted) or branch/tag manifests (`catalog.json` / `plugin.json`) from public or private GitHub repositories. |
| `http_catalog` | `catalog` | Fetches a JSON catalog from an HTTPS URL (or LAN/HTTP URL when `allow_insecure` is explicitly enabled). |

## Permissions

Marketplace endpoints follow BSM's granular access policy:

- **Browse sources & catalog** (`GET /api/marketplace/sources`, `GET /api/marketplace/catalog`): requires `plugins:read`.
- **Manage sources & sync** (`POST/PATCH/DELETE /api/marketplace/sources*`): requires `plugins:manage`.
- **Install or upgrade a plugin** (`POST /api/marketplace/install`, `POST /api/marketplace/{item_id}/upgrade` with `kind="plugin"`): requires `plugins:manage`.
- **Install or upgrade a theme** (`POST /api/marketplace/install`, `POST /api/marketplace/{item_id}/upgrade` with `kind="theme"`): requires `settings:manage` (matching custom theme upload and deletion).

## Catalog Manifest Format (`catalog.json`)

A `catalog.json` file may contain a top-level list of entries, or an object with any combination of `items`, `plugins`, and `themes` arrays:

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

### Security & Integrity Safeguards

- **SSRF protection**: Remote catalog and artifact requests enforce HTTPS, reject private/loopback/CGNAT/link-local/cloud-metadata IP addresses (including via DNS resolution), validate every redirect hop (up to 5 hops), and strip `Authorization` headers on all redirects and cross-origin/cross-repository URLs.
- **Self-hosted opt-in**: `http_catalog` sources may set `allow_insecure: true` for LAN/HTTP servers; link-local cloud metadata addresses (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254`) remain blocked even in insecure mode.
- **Credential storage**: Source tokens are stored outside SQLite in private `0600` JSON files under `<config_dir>/credentials/marketplace_sources/` and are never returned by API responses.
- **Integrity & bounds**: Optional `sha256` checksums are verified before installation; remote catalog responses, local manifests, archive entry counts, uncompressed archive sizes, and plugin/theme upload sizes are strictly bounded.
- **URL & palette sanitization**: External metadata links (`homepage`, `repository`, `license_url`) are restricted to `http://` and `https://` URLs without embedded credentials; theme `preview_colors` are restricted to valid hex colors.

## Scheduled Synchronization

BSM registers the built-in `system:sync_marketplace_sources` scheduler task (`{"force": false}`) to periodically refresh enabled marketplace sources and detect available updates.
