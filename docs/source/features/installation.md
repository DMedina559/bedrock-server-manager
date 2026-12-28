# Install and update game servers

Install BSM itself using the [package installation guide](../extras/installation.md). This page covers the Bedrock Dedicated Servers managed by BSM.

## Install a server

Create a server with a unique name and choose a release selector: `LATEST`, `PREVIEW`, a supported specific version, or `CUSTOM`. Preview builds may be unsuitable for existing production worlds. Availability of a specific release depends on the download source and local cache.

```{figure} ../../images/web_install_server.png
:alt: Install New Server form with a server name and Bedrock release selector
:width: 600px
:align: center

Choose a server name and release before starting installation.
```

For `CUSTOM` releases, manage installer ZIPs in `<data_dir>/.downloads/custom/` (resolved from `paths.downloads`):

- **Upload (`POST /api/v1/downloads/custom/upload`, `downloads:manage`):** Upload a Bedrock server `.zip` via multipart `file`. Pass `?overwrite=true` to replace an existing file of the same name (otherwise duplicates return `409 Conflict`). Uploads enforce `web.max_content_upload_bytes` (default 4 GiB, returning `413`). Filenames must match `[A-Za-z0-9._\- ]+`, end in `.zip`, and be at most 255 characters. Archives are CRC-checked and must contain the host-matching executable (`bedrock_server` on Linux or `bedrock_server.exe` on Windows) and `server.properties` at the **ZIP root**.
- **List & delete:** List available custom archives with `GET /api/v1/downloads/list` (`downloads:read`) and remove unused ones with `DELETE /api/v1/downloads/custom/{filename}` (`downloads:manage`).
- **Install & prune:** Pass `"server_version": "CUSTOM"` and `"server_zip_path": "<filename>.zip"` (basename only) to `POST /api/v1/server/install`. Prune older cached `stable` or `preview` release archives via `PUT /api/v1/downloads/prune` (`downloads:prune`, body `{"directory": "stable"|"preview", "keep": 3}`).

```sh
curl -X POST "http://127.0.0.1:11325/api/v1/downloads/custom/upload?overwrite=true" \
  -H "Authorization: Bearer bsm_it_your_token" \
  -F "file=@bedrock-server-1.21.90.zip"
```

If a server directory with the chosen `server_name` already exists, installation stops and returns `status: "confirm_needed"` unless `overwrite: true` is confirmed (which deletes the existing server directory before installing and requires `servers:delete` plus recent interactive verification for interactive sessions).

Follow installation progress to completion, then review properties, game ports, allowlist and player permissions before starting. Each simultaneously running server needs distinct game ports. Confirm the process is running and inspect its logs before connecting.

## Update deliberately

Create a backup before updating. Select the desired release through the server's update action and follow the task result. Maintenance can stop and restart a running game server; configuration-preservation behavior is separate from your backup policy.

Review the new Bedrock version's compatibility with your world and packs. Avoid treating an older binary as a safe rollback for a world already opened by a newer release.

## Automatic startup and updates

Autostart and update-before-start are plugin-driven policies. Review the enabled plugins and the server's `autostart`/`autoupdate` settings before relying on them. A restart can trigger configured automation; it is not always just relaunching the same binary.

```{figure} ../../images/web_server_settings.png
:alt: Server Settings showing installed version, status, autostart, autoupdate and target version
:width: 600px
:align: center

Per-server manager settings control startup and update policy; they are separate from Bedrock properties.
```

See [bundled plugins](default_plugins.md), [configuration](configuration.md) and [backup and restore](backups.md).
