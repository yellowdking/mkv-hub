"""Unified external toolchain discovery, version capability resolution, and health report."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from mkv_hub import __version__
from mkv_hub.contracts import AppSettings, ToolStatus

ENV_MKVMERGE_PATH = "MKV_HUB_MKVMERGE_PATH"
ENV_FFMPEG_PATH = "MKV_HUB_FFMPEG_PATH"
ENV_MAKEMKVCON_PATH = "MKV_HUB_MAKEMKVCON_PATH"
ENV_UDFREAD_LIB = "MKV_HUB_UDFREAD_LIB"

WINDOWS_DEFAULT_MKVMERGE_PATHS: tuple[str, ...] = (
    r"C:\Program Files\MKVToolNix\mkvmerge.exe",
    r"C:\Program Files (x86)\MKVToolNix\mkvmerge.exe",
)

WINDOWS_DEFAULT_MAKEMKVCON_PATHS: tuple[str, ...] = (
    r"C:\Program Files (x86)\MakeMKV\makemkvcon64.exe",
    r"C:\Program Files\MakeMKV\makemkvcon64.exe",
    r"C:\Program Files (x86)\MakeMKV\makemkvcon.exe",
)

MACOS_DEFAULT_MAKEMKVCON_PATHS: tuple[str, ...] = (
    "/Applications/MakeMKV.app/Contents/MacOS/makemkvcon",
)

_SEMVER_MULTI_RE = re.compile(r"v?(\d+(?:\.\d+)+)")
_SEMVER_SINGLE_RE = re.compile(r"\bv(\d+)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class MkvmergeCapabilities:
    """Resolved CLI capabilities for a given mkvmerge version."""

    version_text: str = ""
    version_tuple: tuple[int, ...] = ()
    ui_language: str | None = None
    default_track_flag: str = "--default-track-flag"
    forced_display_flag: str = "--forced-display-flag"
    json_identify_flag: str = "-J"


def resolve_executable(
    configured_path: str,
    binary_names: tuple[str, ...],
    fallback_paths: tuple[str, ...] = (),
    *,
    env_var: str | None = None,
) -> str:
    """Resolve an external binary via config, env override, PATH, and known install paths."""
    candidates: list[str] = []
    if configured_path and configured_path.strip():
        candidates.append(configured_path.strip())
    if env_var:
        env_val = os.environ.get(env_var, "").strip()
        if env_val:
            candidates.append(env_val)

    for candidate in candidates:
        p = Path(candidate)
        if p.is_file():
            return str(p)
        resolved = shutil.which(candidate)
        if resolved:
            return resolved

    for name in binary_names:
        resolved = shutil.which(name)
        if resolved:
            return resolved

    for fallback in fallback_paths:
        if Path(fallback).is_file():
            return fallback

    return ""


def parse_semver_tuple(version_text: str) -> tuple[int, ...]:
    """Extract numeric version tuple (e.g. 'mkvmerge v92.0' -> (92, 0))."""
    text = (version_text or "").strip()
    if not text:
        return ()
    m = _SEMVER_MULTI_RE.search(text)
    if m:
        return tuple(int(part) for part in m.group(1).split("."))
    m_single = _SEMVER_SINGLE_RE.search(text)
    if m_single:
        return (int(m_single.group(1)),)
    return ()


def parse_ui_language_list(output: str) -> str | None:
    """Parse `mkvmerge --ui-language list` output and pick en or en_US if supported."""
    codes: set[str] = set()
    for line in (output or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.endswith((":", "：")):
            continue
        code = stripped.split(None, 1)[0]
        if code:
            codes.add(code)

    for preferred in ("en", "en_US"):
        if preferred in codes:
            return preferred
    return None


def resolve_mkvmerge_capabilities(
    version_text: str = "",
    *,
    ui_language: str | None = None,
) -> MkvmergeCapabilities:
    """Map mkvmerge version string to compatible CLI flag names."""
    version_tuple = parse_semver_tuple(version_text)
    if version_tuple and version_tuple < (65,):
        default_flag = "--default-track"
        forced_flag = "--forced-track"
    else:
        default_flag = "--default-track-flag"
        forced_flag = "--forced-display-flag"

    return MkvmergeCapabilities(
        version_text=version_text.strip(),
        version_tuple=version_tuple,
        ui_language=ui_language,
        default_track_flag=default_flag,
        forced_display_flag=forced_flag,
        json_identify_flag="-J",
    )


def read_mkvmerge_version(mkvmerge_path: str) -> str:
    """Invoke `mkvmerge --version` safely and return the first output line."""
    try:
        proc = subprocess.run(
            [mkvmerge_path, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    output = (proc.stdout or proc.stderr or "").strip()
    return output.splitlines()[0].strip() if output else ""


def _makemkvcon_fallback_paths() -> tuple[str, ...]:
    if sys.platform.startswith("win"):
        return WINDOWS_DEFAULT_MAKEMKVCON_PATHS
    if sys.platform == "darwin":
        return MACOS_DEFAULT_MAKEMKVCON_PATHS
    return ()


def detect_tools(
    settings: AppSettings | None = None,
    *,
    mkvmerge_version_reader: Callable[[str], str] | None = None,
) -> ToolStatus:
    """Detect mkvmerge (required) and optional tools/libraries without touching optical drives."""
    from mkv_hub import iso_reader

    cfg = settings or AppSettings()
    mkvmerge_path = resolve_executable(
        cfg.mkvmerge_path,
        ("mkvmerge", "mkvmerge.exe"),
        WINDOWS_DEFAULT_MKVMERGE_PATHS,
        env_var=ENV_MKVMERGE_PATH,
    )
    version_reader = mkvmerge_version_reader or read_mkvmerge_version
    mkvmerge_version = version_reader(mkvmerge_path) if mkvmerge_path else ""
    mkvmerge_available = bool(mkvmerge_path and mkvmerge_version)

    ffmpeg_path = resolve_executable(
        cfg.ffmpeg_path,
        ("ffmpeg", "ffmpeg.exe"),
        env_var=ENV_FFMPEG_PATH,
    )
    ffmpeg_available = bool(ffmpeg_path)

    makemkvcon_path = resolve_executable(
        "",
        ("makemkvcon", "makemkvcon64", "makemkvcon64.exe", "makemkvcon.exe"),
        _makemkvcon_fallback_paths(),
        env_var=ENV_MAKEMKVCON_PATH,
    )
    makemkvcon_available = bool(makemkvcon_path)

    udfread_available = bool(iso_reader.is_libudfread_available())
    udfread_path = iso_reader.get_libudfread_path() if udfread_available else ""

    return ToolStatus(
        mkvmerge_available=mkvmerge_available,
        mkvmerge_path=mkvmerge_path,
        mkvmerge_version=mkvmerge_version,
        ffmpeg_available=ffmpeg_available,
        ffmpeg_path=ffmpeg_path,
        makemkvcon_available=makemkvcon_available,
        makemkvcon_path=makemkvcon_path,
        udfread_available=udfread_available,
        udfread_path=udfread_path,
    )


def collect_dependency_report(settings: AppSettings | None = None) -> dict[str, Any]:
    """Collect a structured JSON-serializable runtime dependency diagnostic report."""
    from mkv_hub import iso_reader

    status = detect_tools(settings)
    caps = resolve_mkvmerge_capabilities(status.mkvmerge_version)
    return {
        "app_version": __version__,
        "python_version": platform.python_version(),
        "platform": sys.platform,
        "mkvmerge": {
            "available": status.mkvmerge_available,
            "path": status.mkvmerge_path,
            "version": status.mkvmerge_version,
            "version_tuple": list(caps.version_tuple),
            "capabilities": {
                "default_track_flag": caps.default_track_flag,
                "forced_display_flag": caps.forced_display_flag,
                "json_identify_flag": caps.json_identify_flag,
            },
        },
        "udfread": {
            "available": status.udfread_available,
            "path": status.udfread_path,
        },
        "iso_backends": iso_reader.list_iso_backends(),
        "ffmpeg": {
            "available": status.ffmpeg_available,
            "path": status.ffmpeg_path,
        },
        "makemkvcon": {
            "available": status.makemkvcon_available,
            "path": status.makemkvcon_path,
        },
        "tool_status": asdict(status),
    }
