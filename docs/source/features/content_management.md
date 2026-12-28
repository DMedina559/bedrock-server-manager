# Worlds and addons

Create a [backup](backups.md) before replacing a world, resetting it or changing packs. Content operations can replace gameplay data; inspect task completion and logs before returning the server to players.

## Import and export worlds

Upload a `.mcworld` file through the Web UI content library (`POST /api/v1/content/upload`) or place it directly in the configured `worlds` content directory. Select it for the intended server through the content view. Import replaces the active world. Archive validation/extraction failure preserves the existing world.

Export packages the active world as a `.mcworld` file in the world-content library, where it can be downloaded through the Web UI (`GET /api/v1/content/worlds/{filename}/download`). Confirm the exported file exists before copying or deleting source data.

Reset removes the active world; it does not mean deleting every world belonging to every server. Bedrock creates the replacement on the next start using the configured world properties. Save anything you want to keep first.

## Install and manage addons

Upload `.mcpack` or `.mcaddon` files through the Web UI or place them in the `addons` content library, then select them for installation. Packs must be compatible with your Bedrock version and world. Some features require Bedrock experiment settings.

```{figure} ../../images/web_install_addons.png
:alt: Web interface for installing addons on the selected server
:width: 600px
:align: center

Select an addon from the content library for the intended server.
```

Enabling and disabling packs changes the world's activation lists. Disabled packs can remain installed. Pack ordering follows the stored activation order; test behavior and resource interactions rather than assuming a universal conflict-resolution rule.

```{figure} ../../images/web_manage_installed_addons.png
:alt: Manage Installed Addons dialog showing behavior packs, activation status and ordering controls
:width: 600px
:align: center

Inspect installed behavior and resource packs, adjust their order, and enable or disable them.
```

Removing a pack can affect existing world content. Back up the world, check task results and verify it in-game after restarting. The [manual content guide](../extras/install_content.md) explains direct filesystem placement in the content library.

### Batch addon operations and optional restart

All addon mutation endpoints (`addons:manage`) operate in batch mode, return `202 Accepted` with a background task ID, and accept optional `stop_start_server` (default `false`) and `restart_only_on_success` (default `true`) lifecycle flags:

- `POST /api/v1/server/{server_name}/addon/install` — install one or more staged archives (`{"files": ["pack1.mcaddon", "pack2.mcpack"], "stop_start_server": true, "restart_only_on_success": true}`)
- `POST /api/v1/server/{server_name}/addon/enable`, `POST .../addon/disable`, `DELETE .../addon/uninstall` — enable, disable, or uninstall one or more packs (`{"addons": [{"pack_uuid": "...", "pack_type": "behavior"}], "stop_start_server": true}`)
- `POST /api/v1/server/{server_name}/addon/reorder` — set activation order (`{"pack_type": "behavior", "uuids": [...], "stop_start_server": false}`)
- `POST /api/v1/server/{server_name}/addon/subpack` — select a subpack (`{"pack_uuid": "...", "pack_type": "resource", "subpack_name": "...", "stop_start_server": false}`)

Batch task results summarize per-item outcomes under `applied`, `skipped`, and `failed`.

## Choose a subpack

Some resource packs declare multiple subpacks. In **Manage Installed Addons**, open the resource-pack tab and choose an available subpack for the intended pack. Packs without declared subpacks do not offer this selector.

```{figure} ../../images/web_manage_sub_packs.png
:alt: Resource Packs tab showing an installed pack with a subpack selection dropdown
:width: 600px
:align: center

Choose a declared subpack from the installed resource pack's selector.
```

## Content library management, icons, and archive safety

Manage staged files in `<data_dir>/content/worlds/` and `<data_dir>/content/addons/` through the **Content Library** page or API:

- **List & download:** List staged worlds (`GET /api/v1/content/worlds`) and addons (`GET /api/v1/content/addons`), or download staged files (`GET /api/v1/content/worlds/{filename}/download` and `GET /api/v1/content/addons/{filename}/download`, requires `content:read`).
- **Upload:** Upload `.mcworld`, `.mcpack`, or `.mcaddon` packages (`POST /api/v1/content/upload`, requires `content:manage`). Uploads are bounded by `web.max_content_upload_bytes` (default 4 GiB, returning `413` if exceeded) and atomically overwrite an existing file of the same name. Custom Bedrock server `.zip` installers use `POST /api/v1/downloads/custom/upload` instead (see [Install and update game servers](installation.md)).
- **Delete:** Remove staged files from the content library (`DELETE /api/v1/content/{category}/{filename}` where `category` is `worlds` or `addons`, requires `content:manage`).
- **World & addon icons:** Authenticated endpoints serve the active world's icon (`GET /api/v1/server/{server_name}/world/icon`, falling back to BSM's default app icon) and installed pack icons (`GET /api/v1/server/{server_name}/addon/icon?pack_type=<behavior|resource>&uuid=<pack_uuid>`, requires `addons:read`).
- **Archive & filename validation:** Filenames are restricted to `[A-Za-z0-9._\- ()\[\]+',&~]+` (up to 255 characters) with no `..`, leading dot, trailing space/dot, or Windows reserved names. Uploaded archives are validated before extraction to reject path traversal, absolute paths, colons, symlinks, case-insensitive duplicate entries, conflicting file/directory parent paths, excessive entry counts (`>50,000` entries), and excessive uncompressed size (`>4 GiB`).
