"""JSON persistence for application settings and reusable mux presets."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import uuid4

from mkv_hub.contracts import (
    DEFAULT_PRIORITY_KEY,
    DEFAULT_PRIORITY_PRESETS,
    AppSettings,
    DuplicatePolicy,
    MuxPreset,
)

CONFIG_SCHEMA_VERSION = 2

_VALID_DUPLICATE_POLICIES: frozenset[str] = frozenset({"rename", "skip", "overwrite"})
_VALID_MAKEMKV_SOURCES: frozenset[str] = frozenset({"", "builtin", "beta", "registered"})
_LEGACY_PRESET_PRIORITY_MAP: dict[str, str] = {
    "default": "双语优先",
    "chs": "简体优先",
    "cht": "繁体优先",
    "keep": "原样保留",
    "chs-en": "双语优先",
    "chs-jp": "双语优先",
}
_LEGACY_PRIORITY_KEY_MAP: dict[str, str] = {
    "简英优先": "双语优先",
    "简日优先": "双语优先",
    "繁日优先": "双语优先",
    "繁英优先": "双语优先",
}

DEFAULT_PRESETS: tuple[MuxPreset, ...] = (
    MuxPreset(
        id="default",
        name="双语优先",
        keep_original_audio=True,
        keep_original_subs=True,
        attach_fonts=False,
        default_priority_key="双语优先",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=False,
    ),
    MuxPreset(
        id="chs",
        name="简体优先",
        keep_original_audio=True,
        keep_original_subs=True,
        attach_fonts=False,
        default_priority_key="简体优先",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=False,
    ),
    MuxPreset(
        id="cht",
        name="繁体优先",
        keep_original_audio=True,
        keep_original_subs=True,
        attach_fonts=False,
        default_priority_key="繁体优先",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=False,
    ),
    MuxPreset(
        id="keep",
        name="原样保留",
        keep_original_audio=True,
        keep_original_subs=True,
        attach_fonts=False,
        default_priority_key="原样保留",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=False,
    ),
)


def is_container_mode() -> bool:
    """Return True when running inside the official mkv-hub container."""
    return os.environ.get("MKV_HUB_CONTAINER", "").strip() == "1"


def default_input_dir() -> str:
    """Resolve default media search directory from env vars or container /media mount."""
    for env_key in ("MKV_HUB_MEDIA_DIR", "MKV_HUB_INPUT_DIR"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    if os.name != "nt" and Path("/media").is_dir():
        return "/media"
    return ""


def default_output_dir() -> str:
    """Resolve default remux output directory from env var or container /output mount."""
    val = os.environ.get("MKV_HUB_OUTPUT_DIR", "").strip()
    if val:
        return val
    if os.name != "nt" and Path("/output").is_dir():
        return "/output"
    return ""


def _clamp_concurrency(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 1
    return max(1, min(4, parsed))


def _normalize_duplicate_policy(value: Any) -> DuplicatePolicy:
    if isinstance(value, str) and value in _VALID_DUPLICATE_POLICIES:
        return value  # type: ignore[return-value]
    return "rename"


def _normalize_makemkv_source(value: Any) -> str:
    if isinstance(value, str) and value in _VALID_MAKEMKV_SOURCES:
        return value
    return ""


def _normalize_priority_key(value: Any, fallback: str = DEFAULT_PRIORITY_KEY) -> str:
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned in _LEGACY_PRIORITY_KEY_MAP:
            return _LEGACY_PRIORITY_KEY_MAP[cleaned]
        if cleaned in DEFAULT_PRIORITY_PRESETS:
            return cleaned
    if fallback in _LEGACY_PRIORITY_KEY_MAP:
        return _LEGACY_PRIORITY_KEY_MAP[fallback]
    if fallback in DEFAULT_PRIORITY_PRESETS:
        return fallback
    return DEFAULT_PRIORITY_KEY


def _clone_preset(preset: MuxPreset) -> MuxPreset:
    return MuxPreset(
        id=preset.id,
        name=preset.name,
        keep_original_audio=bool(preset.keep_original_audio),
        keep_original_subs=bool(preset.keep_original_subs),
        attach_fonts=bool(preset.attach_fonts),
        default_priority_key=_normalize_priority_key(
            preset.default_priority_key or DEFAULT_PRIORITY_KEY
        ),
        duplicate_policy=_normalize_duplicate_policy(preset.duplicate_policy),
        output_dir=str(preset.output_dir or ""),
        filename_template=str(preset.filename_template or "{name}"),
        drop_compat_audio=bool(preset.drop_compat_audio),
    )


def _clone_settings(settings: AppSettings) -> AppSettings:
    return AppSettings(
        mkvmerge_path=str(settings.mkvmerge_path or ""),
        ffmpeg_path=str(settings.ffmpeg_path or ""),
        concurrency=_clamp_concurrency(settings.concurrency),
        default_preset_id=str(settings.default_preset_id or "default"),
        duplicate_policy=_normalize_duplicate_policy(settings.duplicate_policy),
        output_dir=str(settings.output_dir or ""),
        input_dir=str(settings.input_dir or ""),
        password_hash=str(settings.password_hash or ""),
        auth_setup_done=bool(settings.auth_setup_done),
        makemkv_key=str(settings.makemkv_key or ""),
        makemkv_key_source=_normalize_makemkv_source(settings.makemkv_key_source),
        default_priority_key=_normalize_priority_key(settings.default_priority_key),
        keep_original_audio=bool(settings.keep_original_audio),
        keep_original_subs=bool(settings.keep_original_subs),
        attach_fonts=bool(settings.attach_fonts),
        drop_compat_audio=bool(settings.drop_compat_audio),
    )


def _default_config_path() -> Path:
    env_path = os.environ.get("MKV_HUB_CONFIG", "").strip()
    if env_path:
        return Path(env_path)
    return Path.home() / ".mkv-hub" / "config.json"


def _seed_default_dirs() -> tuple[str, str]:
    if is_container_mode():
        return default_input_dir() or "/media", default_output_dir() or "/output"
    return default_input_dir(), default_output_dir()


class ConfigStore:
    """Thread-safe JSON store for global AppSettings and MuxPreset records."""

    def __init__(self, config_path: str | Path | None = None) -> None:
        self._path = Path(config_path) if config_path is not None else _default_config_path()
        self._lock = threading.RLock()
        self._settings: AppSettings = AppSettings()
        self._presets: list[MuxPreset] = [_clone_preset(p) for p in DEFAULT_PRESETS]
        self.load()

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> tuple[AppSettings, list[MuxPreset]]:
        """Load settings and presets from disk, seeding defaults when absent."""
        with self._lock:
            seed_in, seed_out = _seed_default_dirs()
            if not self._path.exists():
                self._settings = AppSettings(input_dir=seed_in, output_dir=seed_out)
                self._presets = [_clone_preset(p) for p in DEFAULT_PRESETS]
                return self.get_settings(), self.list_presets()

            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self._settings = AppSettings(input_dir=seed_in, output_dir=seed_out)
                self._presets = [_clone_preset(p) for p in DEFAULT_PRESETS]
                return self.get_settings(), self.list_presets()

            is_v2 = (
                isinstance(raw, dict)
                and raw.get("schema_version") == CONFIG_SCHEMA_VERSION
            )
            raw_settings = raw.get("settings") if isinstance(raw, dict) else None
            if isinstance(raw_settings, dict):
                raw_input_dir = str(raw_settings.get("input_dir", "") or "").strip()
                raw_output_dir = str(raw_settings.get("output_dir", "") or "").strip()
                default_preset_id = str(
                    raw_settings.get("default_preset_id", "default") or "default"
                )
                if (
                    "default_priority_key" in raw_settings
                    and str(raw_settings.get("default_priority_key") or "").strip()
                ):
                    priority_key = _normalize_priority_key(
                        raw_settings.get("default_priority_key")
                    )
                else:
                    priority_key = _normalize_priority_key(
                        _LEGACY_PRESET_PRIORITY_MAP.get(
                            default_preset_id, DEFAULT_PRIORITY_KEY
                        )
                    )

                if is_container_mode():
                    eff_input_dir = default_input_dir() or "/media"
                    eff_output_dir = default_output_dir() or "/output"
                else:
                    eff_input_dir = raw_input_dir or default_input_dir()
                    eff_output_dir = raw_output_dir or default_output_dir()

                if is_v2:
                    keep_subs = bool(raw_settings.get("keep_original_subs", True))
                    attach_fonts = bool(raw_settings.get("attach_fonts", False))
                    drop_compat = bool(raw_settings.get("drop_compat_audio", False))
                else:
                    keep_subs = True
                    attach_fonts = False
                    drop_compat = False

                self._settings = AppSettings(
                    mkvmerge_path=str(raw_settings.get("mkvmerge_path", "")),
                    ffmpeg_path=str(raw_settings.get("ffmpeg_path", "")),
                    concurrency=_clamp_concurrency(raw_settings.get("concurrency", 1)),
                    default_preset_id=default_preset_id,
                    duplicate_policy=_normalize_duplicate_policy(
                        raw_settings.get("duplicate_policy", "rename")
                    ),
                    output_dir=eff_output_dir,
                    input_dir=eff_input_dir,
                    password_hash=str(raw_settings.get("password_hash", "") or ""),
                    auth_setup_done=bool(raw_settings.get("auth_setup_done", False)),
                    makemkv_key=str(raw_settings.get("makemkv_key", "") or ""),
                    makemkv_key_source=_normalize_makemkv_source(
                        raw_settings.get("makemkv_key_source", "")
                    ),
                    default_priority_key=priority_key,
                    keep_original_audio=bool(raw_settings.get("keep_original_audio", True)),
                    keep_original_subs=keep_subs,
                    attach_fonts=attach_fonts,
                    drop_compat_audio=drop_compat,
                )
            else:
                self._settings = AppSettings(input_dir=seed_in, output_dir=seed_out)

            raw_presets = raw.get("presets") if isinstance(raw, dict) else None
            parsed_presets: list[MuxPreset] = []
            seen_ids: set[str] = set()
            if isinstance(raw_presets, list):
                for item in raw_presets:
                    if not isinstance(item, dict):
                        continue
                    preset_id = str(item.get("id", "")).strip()
                    name = str(item.get("name", "")).strip()
                    if not preset_id or not name or preset_id in seen_ids:
                        continue
                    if not is_v2 and preset_id in ("chs-en", "chs-jp"):
                        continue
                    seen_ids.add(preset_id)
                    if is_v2:
                        p_keep_subs = bool(item.get("keep_original_subs", True))
                        p_attach_fonts = bool(item.get("attach_fonts", False))
                        p_drop_compat = bool(item.get("drop_compat_audio", False))
                    else:
                        p_keep_subs = True
                        p_attach_fonts = False
                        p_drop_compat = False
                    parsed_presets.append(
                        MuxPreset(
                            id=preset_id,
                            name=name,
                            keep_original_audio=bool(item.get("keep_original_audio", True)),
                            keep_original_subs=p_keep_subs,
                            attach_fonts=p_attach_fonts,
                            default_priority_key=_normalize_priority_key(
                                item.get("default_priority_key", DEFAULT_PRIORITY_KEY)
                                or DEFAULT_PRIORITY_KEY
                            ),
                            duplicate_policy=_normalize_duplicate_policy(
                                item.get("duplicate_policy", "rename")
                            ),
                            output_dir=str(item.get("output_dir", "")),
                            filename_template=str(item.get("filename_template", "{name}") or "{name}"),
                            drop_compat_audio=p_drop_compat,
                        )
                    )

            if not parsed_presets:
                parsed_presets = [_clone_preset(p) for p in DEFAULT_PRESETS]
            elif "default" not in seen_ids:
                parsed_presets.insert(0, _clone_preset(DEFAULT_PRESETS[0]))

            self._presets = parsed_presets
            return self.get_settings(), self.list_presets()

    def get_settings(self) -> AppSettings:
        with self._lock:
            return _clone_settings(self._settings)

    def save_settings(self, settings: AppSettings) -> AppSettings:
        with self._lock:
            cloned = _clone_settings(settings)
            if is_container_mode():
                cloned.input_dir = default_input_dir() or "/media"
                cloned.output_dir = default_output_dir() or "/output"
            self._settings = cloned
            self._persist()
            return self.get_settings()

    def list_presets(self) -> list[MuxPreset]:
        with self._lock:
            return [_clone_preset(p) for p in self._presets]

    def get_preset(self, preset_id: str) -> MuxPreset | None:
        with self._lock:
            for preset in self._presets:
                if preset.id == preset_id:
                    return _clone_preset(preset)
            return None

    def save_preset(self, preset: MuxPreset) -> MuxPreset:
        with self._lock:
            normalized = _clone_preset(preset)
            for idx, existing in enumerate(self._presets):
                if existing.id == normalized.id:
                    self._presets[idx] = normalized
                    break
            else:
                self._presets.append(normalized)
            self._persist()
            return _clone_preset(normalized)

    def delete_preset(self, preset_id: str) -> bool:
        with self._lock:
            if preset_id == "default":
                return False
            before = len(self._presets)
            self._presets = [p for p in self._presets if p.id != preset_id]
            if len(self._presets) == before:
                return False
            if self._settings.default_preset_id == preset_id:
                self._settings.default_preset_id = "default"
            self._persist()
            return True

    def save(self) -> None:
        """Persist current settings and presets to disk with schema_version = 2."""
        with self._lock:
            self._persist()

    def _persist(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": CONFIG_SCHEMA_VERSION,
            "settings": asdict(self._settings),
            "presets": [asdict(p) for p in self._presets],
        }
        tmp_path = self._path.with_name(f"{self._path.name}.{uuid4().hex[:8]}.tmp")
        try:
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp_path, self._path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
