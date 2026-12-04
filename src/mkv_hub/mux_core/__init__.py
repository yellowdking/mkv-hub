"""Mux core package: mkvmerge backend, planner, concurrent queue, config, bdinfo, and makemkv."""

from mkv_hub.mux_core.backend import (
    FakeMuxBackend,
    MkvmergeBackend,
    build_mkvmerge_command,
    detect_tools,
    map_language_label,
    normalize_audio_codec_label,
    parse_mkvmerge_progress,
)
from mkv_hub.mux_core.bdinfo import BDInfoTrack, ParsedBDInfo, parse_bdinfo
from mkv_hub.mux_core.config import DEFAULT_PRESETS, ConfigStore, default_input_dir
from mkv_hub.mux_core.core import MuxCore
from mkv_hub.mux_core.makemkv import (
    MAKEMKV_BETA_KEY_URL,
    ensure_makemkv_defaults,
    extract_makemkv_beta_key,
    refresh_makemkv_beta_key,
    set_makemkv_key,
)
from mkv_hub.mux_core.queue import MuxQueueManager

__all__ = [
    "BDInfoTrack",
    "ConfigStore",
    "DEFAULT_PRESETS",
    "FakeMuxBackend",
    "MAKEMKV_BETA_KEY_URL",
    "MkvmergeBackend",
    "MuxCore",
    "MuxQueueManager",
    "ParsedBDInfo",
    "build_mkvmerge_command",
    "default_input_dir",
    "detect_tools",
    "ensure_makemkv_defaults",
    "extract_makemkv_beta_key",
    "map_language_label",
    "normalize_audio_codec_label",
    "parse_bdinfo",
    "parse_mkvmerge_progress",
    "refresh_makemkv_beta_key",
    "set_makemkv_key",
]
