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
import pathlib
import re

key = os.environ["MAKEMKV_KEY"].strip()
if key:
    conf = pathlib.Path("/config/settings.conf")
    lines = conf.read_text(encoding="utf-8", errors="replace").splitlines() if conf.exists() else []
    line_val = f'app_Key="{key}"'
    replaced = False
    out = []
    for line in lines:
        if re.match(r"^\s*app_Key\s*=", line):
            if not replaced:
                out.append(line_val)
                replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(line_val)
    conf.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
fi

if [ -n "${PUID:-}" ] && [ -n "${PGID:-}" ]; then
    chown -R "${PUID}:${PGID}" /config
    exec gosu "${PUID}:${PGID}" "$@"
fi

exec "$@"
