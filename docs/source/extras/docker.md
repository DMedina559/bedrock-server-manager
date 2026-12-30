# Run BSM in Docker

Official images are available as `dmedina559/bedrock-server-manager` and `ghcr.io/dmedina559/bedrock-server-manager`. Choose `stable` for the latest stable release or pin a published version tag for repeatable upgrades (no `latest` tag is published). Check the image's release notes before replacing a running installation.

## Persist configuration and data

Set explicit paths and mount both directories. This avoids depending on the image account's platform defaults:

```yaml
services:
  bsm:
    image: dmedina559/bedrock-server-manager:stable
    ports:
      - "11325:11325/tcp"
      - "19132:19132/tcp"
      - "19132:19132/udp"
    environment:
      BSM_CONFIG_DIR: /config
      BSM_DATA_DIR: /data
      HOST: 0.0.0.0
      PORT: "11325"
    volumes:
      - bsm_config:/config
      - bsm_data:/data
    stop_grace_period: 180s
    restart: on-failure
volumes:
  bsm_config:
  bsm_data:
```

Start with `docker compose up -d` and inspect `docker compose logs bsm`. Open the host's port 11325 to reach BSM. The BSM web port (`11325/tcp`) is separate from Minecraft Bedrock's NetherNet ports; publish both the TCP signaling port (`server-port`) and UDP gameplay port(s) (`server-udp-ports`) for each server. Review firewall exposure before using this example on a public host.

## Networking and NetherNet ports

Modern Bedrock Dedicated Server uses WebRTC-based NetherNet transport:

- **TCP signaling (`server-port`, default `19132/tcp`)**: Dual-stack (IPv4 + IPv6) HTTP/TCP listener used for the initial client handshake. Both `19132:19132/tcp` and `19132:19132/udp` must be published (legacy IPv6 port `19133/udp` is no longer required).
- **UDP gameplay (`server-udp-ports`, defaults to `server-port`)**: Carries gameplay traffic once negotiated. Leaving `server-udp-ports` unset (or set to a single port) uses single shared UDP port mode, which is recommended for Docker bridge networking. Avoid publishing wide UDP port ranges (for example `19400-19500`) in bridge mode because Docker's userland proxy scales poorly with large ranges.
- **Bridge NAT (`server-public-ip` and `public:local` mappings)**: In Docker's default bridge network, containers only see an internal bridge address (such as `172.x.x.x`). Set `server-public-ip` in `server.properties` to the host's LAN or public IP so clients receive a reachable WebRTC UDP candidate. If the published host UDP port differs from the container port (for example `- "29132:19132/udp"`), also set `server-udp-ports=29132:19132`.
- **Host networking (Linux) and LAN discovery**: Using `network_mode: host` on Linux avoids bridge NAT altogether (only set `server-public-ip` when behind an external router/NAT), makes wide UDP port ranges practical, and allows LAN discovery on UDP port `7551` when `enable-lan-visibility=true`.
- **Multiple Bedrock servers**: Each server sharing the container or host needs non-conflicting `server-port` (TCP) and `server-udp-ports` (UDP) values, even if `server-ip` differs.

| Variable | Default | Purpose |
|---|---|---|
| `HOST` | `0.0.0.0` | Web server bind address inside the container |
| `PORT` | `11325` | Web server bind port inside the container |
| `PUID` / `PGID` | `1000` / `1000` | Runtime UID/GID used after entrypoint ownership checks |
| `BSM_CONFIG_DIR` | `/config` (recommended) | Configuration, database, logs, runtime, and credentials root |
| `BSM_DATA_DIR` | `<config_dir>/data` | Server installations, backups, content, downloads, plugins, and themes |
| `BSM_DB_URL` | SQLite under `<config_dir>/db/` | Optional external PostgreSQL, MySQL, or MariaDB connection URL |
| `BSM_LOG_LEVEL` | `DEBUG` | File logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) |
| `BSM_CONSOLE_LOG_LEVEL` | `INFO` | Console/stdout logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) |
| `BSM_LOG_KEEP` | `5` | Retained session log files per source (app and each server) |
| `BSM_LOG_MAX_BYTES` | `10485760` | Maximum bytes per application log file before rotation |
| `BSM_LOG_BACKUP_COUNT` | `4` | Rotated `.log.N` backup files retained per application log session |

The image starts the web host using `HOST` and `PORT`, drops privileges to `PUID:PGID` (defaulting to `1000:1000`, the `bsm` account) after updating non-symlink ownership mismatches on `/config` and `/data` (and configured `BSM_CONFIG_DIR`/`BSM_DATA_DIR`), and includes a built-in `HEALTHCHECK` (`bedrock-server-manager web health --quiet`) that probes `/api/health` over loopback using the local runtime readiness token. Set `PUID` and `PGID` to match your host user when using bind mounts, or run the container directly with `--user <uid>:<gid>` (such as Kubernetes `runAsNonRoot: true`) once volume ownership matches. If an older container stored data under `/root/.config/bedrock-server-manager` without setting `BSM_CONFIG_DIR`, startup refuses to initialize a fresh config in `/home/bsm`—migrate that directory to `/config` with `BSM_CONFIG_DIR=/config` (or explicitly set `PUID=0` until migrated). Its backend installation includes external-database extras; `BSM_DB_URL` selects another database. Database storage outside these volumes needs its own backup policy.

## Stop, upgrade, and run local recovery commands

Use `docker compose stop` to stop the container deliberately. BSM handles graceful process shutdown, but Docker's deadline (`stop_grace_period`) must allow cleanup to complete. HTTP shutdown can be restarted by external policies such as `always` or `unless-stopped`; BSM does not rewrite those policies.

To run local administration or account-recovery commands inside the container, pass the container's `BSM_CONFIG_DIR` (`/config`) and match the runtime user (`-u 1000:1000`, or your configured `PUID:PGID`):

```sh
docker compose exec -u 1000:1000 bsm bedrock-server-manager --config-dir /config web health
docker compose exec -u 1000:1000 bsm bedrock-server-manager --config-dir /config reset-password admin
docker compose exec -u 1000:1000 bsm bedrock-server-manager --config-dir /config reset-mfa admin
docker compose exec -u 1000:1000 bsm bedrock-server-manager --config-dir /config database status
```

*(Note: `database upgrade` requires stopping BSM first so no active process holds the database.)*

Back up both volumes (`bsm_config` and `bsm_data`) and any external database before upgrading. In particular, `/config/credentials/` holds `jwt.key` (JWT session signing key), `mfa.key` (Fernet key encrypting stored TOTP secrets), and `backup.key` (host keyring for encrypted `.bsmbackup` archives). Losing `/config/credentials/jwt.key` after initialization prevents BSM from starting and invalidates active sessions; losing `mfa.key` or `backup.key` invalidates existing TOTP enrollments and host-managed backup keys. Pull the chosen image and recreate the container while retaining its mounts. Deleting a container differs from deleting its volumes; avoid volume removal unless you intend to discard persisted data.

See [runtime supervision](web_runtime.md), [backups](../features/backups.md) and [troubleshooting](../general/troubleshooting.md).
