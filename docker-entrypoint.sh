#!/bin/sh
set -e

if [ "$1" = "start" ]; then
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
        fix_ownership() {
            target="$1"
            [ -n "$target" ] && [ -e "$target" ] || return 0
            if [ -n "$(find "$target" -maxdepth 2 \( ! -uid "$PUID" -o ! -gid "$PGID" \) -print -quit 2>/dev/null)" ]; then
                chown -R "$PUID:$PGID" "$target"
            fi
        }

        fix_ownership "${BSM_CONFIG_DIR:-}"
        fix_ownership "${BSM_DATA_DIR:-}"
        fix_ownership /config
        fix_ownership /data
        fix_ownership /home/bsm

        if [ -z "$HOME" ] || [ "$HOME" = "/root" ]; then
            export HOME=/home/bsm
        fi

        exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
    fi
fi

exec "$@"
