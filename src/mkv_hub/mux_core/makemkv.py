"""MakeMKV default profile, settings.conf management, and beta key refresh."""

from __future__ import annotations

import os
import re
import urllib.request
from pathlib import Path
from uuid import uuid4

MAKEMKV_BETA_KEY_URL = "https://forum.makemkv.com/forum/viewtopic.php?f=5&t=1053"

_DEFAULT_NOCORE_PROFILE_XML = """<?xml version="1.0" encoding="utf-8"?>
<profile>
    <name lang="eng">NoCore</name>
    <mkvSettings
        ignoreForcedSubtitlesFlag="false"
        useISO639Type2T="false"
        setFirstAudioTrackAsDefault="true"
        setFirstSubtitleTrackAsDefault="false"
        setFirstForcedSubtitleTrackAsDefault="false"
        insertFirstChapterIfMissing="false"
    />
    <profileSettings
        app_DefaultSelectionString="-sel:all,+sel:(favlang|nolang|single),-sel:(havemulti|havecore),-sel:mvcvideo,=100:all,-10:favlang"
    />
</profile>
"""

_DEFAULT_SETTINGS_CONF = """# MakeMKV settings
app_DefaultProfileName = "NoCore"
"""

_KEY_LINE_RE = re.compile(r"^\s*app_Key\s*=")
_CODE_BETA_KEY_RE = re.compile(r"<code>\s*(T-[A-Za-z0-9@._\-]{20,120})\s*</code>")
_PLAIN_BETA_KEY_RE = re.compile(r"(?<![A-Za-z0-9])(T-[A-Za-z0-9@._\-]{20,120})(?![A-Za-z0-9])")


def _write_text_atomic(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f"{target.name}.{uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def ensure_makemkv_defaults(config_dir: str | Path) -> tuple[Path, Path]:
    """Write nocore.mmcp.xml and default settings.conf in config_dir if missing."""
    root = Path(config_dir)
    root.mkdir(parents=True, exist_ok=True)

    profile_path = root / "nocore.mmcp.xml"
    if not profile_path.exists():
        _write_text_atomic(profile_path, _DEFAULT_NOCORE_PROFILE_XML)

    settings_path = root / "settings.conf"
    if not settings_path.exists():
        _write_text_atomic(settings_path, _DEFAULT_SETTINGS_CONF)

    return settings_path, profile_path


def set_makemkv_key(key: str, settings_conf: str | Path) -> Path:
    """Update or insert app_Key in MakeMKV settings.conf without touching other settings."""
    cleaned = key.strip()
    if not cleaned:
        raise ValueError("MakeMKV key cannot be empty")

    conf_path = Path(settings_conf)
    lines: list[str] = []
    if conf_path.exists():
        lines = conf_path.read_text(encoding="utf-8", errors="replace").splitlines()

    new_line = f'app_Key = "{cleaned}"'
    replaced = False
    updated_lines: list[str] = []
    for line in lines:
        if _KEY_LINE_RE.match(line):
            if not replaced:
                updated_lines.append(new_line)
                replaced = True
        else:
            updated_lines.append(line)

    if not replaced:
        updated_lines.append(new_line)

    _write_text_atomic(conf_path, "\n".join(updated_lines) + "\n")
    return conf_path


def extract_makemkv_beta_key(html: str) -> str:
    """Extract the MakeMKV beta registration key from forum topic HTML."""
    m = _CODE_BETA_KEY_RE.search(html)
    if m:
        return m.group(1).strip()
    m = _PLAIN_BETA_KEY_RE.search(html)
    if m:
        return m.group(1).strip()
    raise RuntimeError("未能从 MakeMKV 论坛页面解析到 Beta Key")


def refresh_makemkv_beta_key(
    settings_conf: str | Path,
    timeout: float = 10.0,
) -> str:
    """Fetch the current MakeMKV beta key from the official forum and write it to settings.conf."""
    req = urllib.request.Request(
        MAKEMKV_BETA_KEY_URL,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; mkv-hub/0.3.0)",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    html = raw.decode("utf-8", errors="replace")
    key = extract_makemkv_beta_key(html)
    set_makemkv_key(key, settings_conf)
    return key
