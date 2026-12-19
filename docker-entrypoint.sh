#!/bin/sh
set -e

SKIP_CHOWN=0
if [ "$1" = "healthcheck" ]; then
    SKIP_CHOWN=1
    shift
    set -- bedrock-server-manager web health --quiet "$@"
elif [ "$1" = "start" ]; then
    shift
    set -- bedrock-server-manager web start --host "$HOST" --port "$PORT" "$@"
fi

if [ "$(id -u)" = "0" ]; then
    PUID="${PUID:-1000}"
    PGID="${PGID:-1000}"

    case "$PUID" in
        ''|*[!0-9]*)
            echo "Invalid PUID: $PUID" >&2
            exit 1
            ;;
    esac
    case "$PGID" in
        ''|*[!0-9]*)
            echo "Invalid PGID: $PGID" >&2
            exit 1
            ;;
    esac

    if [ "$PUID" != "0" ]; then
        if [ "$SKIP_CHOWN" = "0" ]; then
            if [ -z "${BSM_CONFIG_DIR:-}" ] && [ -d /root/.config/bedrock-server-manager ] \
                && [ -n "$(ls -A /root/.config/bedrock-server-manager 2>/dev/null)" ]; then
                echo "Error: detected existing data in /root/.config/bedrock-server-manager without BSM_CONFIG_DIR set." >&2
                echo "Set BSM_CONFIG_DIR=/config (and migrate/mount your config there), or explicitly set PUID=0 to keep running as root." >&2
                exit 1
            fi

            fix_ownership() {
                target="$1"
                [ -n "$target" ] && [ -e "$target" ] && [ ! -L "$target" ] || return 0
                find "$target" -xdev ! -type l \( ! -uid "$PUID" -o ! -gid "$PGID" \) \
                    -exec chown -h "$PUID:$PGID" {} +
            }

            fix_ownership "${BSM_CONFIG_DIR:-}"
            fix_ownership "${BSM_DATA_DIR:-}"
            fix_ownership /config
            fix_ownership /data
            fix_ownership /home/bsm
        fi

        if [ -z "$HOME" ] || [ "$HOME" = "/root" ]; then
            export HOME=/home/bsm
        fi

        exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
    fi
fi

exec "$@"
