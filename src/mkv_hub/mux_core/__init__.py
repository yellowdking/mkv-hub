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
    BUILTIN_ENCRYPTED_MAKEMKV_KEY,
    MAKEMKV_BETA_KEY_URL,
    classify_makemkv_key,
    encrypt_passcode_secret,
    ensure_makemkv_defaults,
    extract_makemkv_beta_key,
    is_builtin_makemkv_key,
    is_direct_makemkv_key,
    mask_makemkv_key,
    read_makemkv_key,
    refresh_makemkv_beta_key,
    resolve_makemkv_key_input,
    set_makemkv_key,
    unlock_builtin_makemkv_key,
    unlock_passcode_secret,
    validate_direct_makemkv_key,
)
from mkv_hub.mux_core.queue import MuxQueueManager

__all__ = [
    "BDInfoTrack",
    "BUILTIN_ENCRYPTED_MAKEMKV_KEY",
    "ConfigStore",
    "DEFAULT_PRESETS",
    "FakeMuxBackend",
    "MAKEMKV_BETA_KEY_URL",
    "MkvmergeBackend",
    "MuxCore",
    "MuxQueueManager",
    "ParsedBDInfo",
    "build_mkvmerge_command",
    "classify_makemkv_key",
    "default_input_dir",
    "detect_tools",
    "encrypt_passcode_secret",
    "ensure_makemkv_defaults",
    "extract_makemkv_beta_key",
    "is_builtin_makemkv_key",
    "is_direct_makemkv_key",
    "map_language_label",
    "mask_makemkv_key",
    "normalize_audio_codec_label",
    "parse_bdinfo",
    "parse_mkvmerge_progress",
    "read_makemkv_key",
    "refresh_makemkv_beta_key",
    "resolve_makemkv_key_input",
    "set_makemkv_key",
    "unlock_builtin_makemkv_key",
    "unlock_passcode_secret",
    "validate_direct_makemkv_key",
]
