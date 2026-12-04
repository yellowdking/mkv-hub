#!/bin/sh
set -eu

mkdir -p /config /media /output
mkdir -p /config/data

if [ ! -s /config/nocore.mmcp.xml ] && [ -w /config ]; then
    cat <<'EOF' > /config/nocore.mmcp.xml
<?xml version="1.0" encoding="utf-8"?>
<profile>
    <name lang="eng">No-Core</name>
    <profileSettings
        app_DefaultSelectionString="+sel:all,-sel:core"
    />
</profile>
EOF
fi

if [ ! -s /config/settings.conf ] && [ -w /config ]; then
    cat <<'EOF' > /config/settings.conf
app_DataDir="/config/data"
app_DefaultSelectionString="+sel:all,-sel:core"
app_DestinationDir="/output"
app_DestinationType="2"
app_UpdateEnable="0"
EOF
fi

if [ -w /config ] && [ ! -e /config/.MakeMKV ] && [ ! -L /config/.MakeMKV ]; then
    ln -s /config /config/.MakeMKV 2>/dev/null || true
fi

if [ -n "${MAKEMKV_KEY:-}" ] && [ -w /config ]; then
    MAKEMKV_KEY="${MAKEMKV_KEY}" python3 - <<'PY' || true
import os
import sys

from mkv_hub.mux_core import resolve_makemkv_key_input, set_makemkv_key

raw_key = os.environ.get("MAKEMKV_KEY", "").strip()
if raw_key:
    try:
        resolved_key, key_kind = resolve_makemkv_key_input(raw_key)
        set_makemkv_key(resolved_key, "/config/settings.conf")
        print(f"[entrypoint] configured MakeMKV app_Key ({key_kind})", file=sys.stderr)
    except Exception as exc:
        print(f"[entrypoint] warning: ignored invalid MAKEMKV_KEY ({type(exc).__name__}: {exc})", file=sys.stderr)
PY
fi

if [ -n "${PUID:-}" ] && [ -n "${PGID:-}" ]; then
    chown -R "${PUID}:${PGID}" /config
    exec gosu "${PUID}:${PGID}" "$@"
fi

exec "$@"
