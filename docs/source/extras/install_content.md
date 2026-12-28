# Place content files manually

In addition to uploading archives through the Web UI or HTTP API, you can place archives directly on the host filesystem. Resolve directory roots from application settings (`paths.content` and `paths.downloads`); paths need not be relative to your checkout or server directory.

| Directory | Files | HTTP upload endpoint |
|---|---|---|
| `<paths.content>/worlds/` | `.mcworld` world archives | `POST /api/v1/content/upload` (`content:manage`) |
| `<paths.content>/addons/` | `.mcpack` and `.mcaddon` archives | `POST /api/v1/content/upload` (`content:manage`) |
| `<paths.downloads>/custom/` | Custom Bedrock server `.zip` installers | `POST /api/v1/downloads/custom/upload` (`downloads:manage`) |

```sh
# Upload a world or addon to the content library
curl -X POST http://127.0.0.1:11325/api/v1/content/upload \
  -H "Authorization: Bearer bsm_it_your_token" \
  -F "file=@my-pack.mcaddon"

# Upload a custom Bedrock server installer ZIP
curl -X POST "http://127.0.0.1:11325/api/v1/downloads/custom/upload?overwrite=true" \
  -H "Authorization: Bearer bsm_it_your_token" \
  -F "file=@bedrock-server-1.21.90.zip"
```

Copy complete files into the matching directory using an account with appropriate permissions. Symbolic links are rejected (`HTTP 403`), filenames must be at most 255 characters with safe characters (no `..`, leading dot, trailing space/dot, or Windows reserved names), and HTTP uploads are bounded by `web.max_content_upload_bytes` (default 4 GiB, returning `413`). Copying an archive into the library makes it available to select—it does not automatically install it into a server.

```{figure} ../../images/cli_install_content.png
:alt: Interactive CLI content selection and installation screen
:width: 600px
:align: center

Content can also be selected through the interactive CLI client.
```


Back up the active world before installation and follow the resulting task through completion. See [content management](../features/content_management.md) for replacement effects, export, activation and removal.
