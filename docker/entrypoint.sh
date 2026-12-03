#!/bin/sh
set -eu

mkdir -p /config /media /output

if [ -n "${PUID:-}" ] && [ -n "${PGID:-}" ]; then
    chown -R "${PUID}:${PGID}" /config
    exec gosu "${PUID}:${PGID}" "$@"
fi

exec "$@"
