#!/bin/sh
set -eu

mkdir -p /config /media /output

if [ -w /config ]; then
    python3 -m mkv_hub.mux_core.makemkv --bootstrap /config
fi

if [ -n "${PUID:-}" ] && [ -n "${PGID:-}" ]; then
    chown -R "${PUID}:${PGID}" /config
    exec gosu "${PUID}:${PGID}" "$@"
fi

exec "$@"
