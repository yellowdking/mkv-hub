"""JSON persistence for application settings and reusable mux presets."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import uuid4

from mkv_hub.contracts import DEFAULT_PRIORITY_KEY, AppSettings, DuplicatePolicy, MuxPreset

_VALID_DUPLICATE_POLICIES: frozenset[str] = frozenset({"rename", "skip", "overwrite"})
_VALID_MAKEMKV_SOURCES: frozenset[str] = frozenset({"", "builtin", "beta", "registered"})

DEFAULT_PRESETS: tuple[MuxPreset, ...] = (
    MuxPreset(
        id="default",
        name="双语优先",
        keep_original_audio=True,
        keep_original_subs=False,
        attach_fonts=True,
        default_priority_key="双语优先",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=True,
    ),
    MuxPreset(
        id="chs",
        name="简体优先",
        keep_original_audio=True,
        keep_original_subs=False,
        attach_fonts=True,
        default_priority_key="简体优先",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=True,
    ),
    MuxPreset(
        id="cht",
        name="繁体优先",
        keep_original_audio=True,
        keep_original_subs=False,
        attach_fonts=True,
        default_priority_key="繁体优先",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=True,
    ),
    MuxPreset(
        id="chs-en",
        name="简英优先",
        keep_original_audio=True,
        keep_original_subs=False,
        attach_fonts=True,
        default_priority_key="简英优先",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=True,
    ),
    MuxPreset(
        id="chs-jp",
        name="简日优先",
        keep_original_audio=True,
        keep_original_subs=False,
        attach_fonts=True,
        default_priority_key="简日优先",
        duplicate_policy="rename",
        output_dir="",
        filename_template="{name}",
        drop_compat_audio=True,
    ),
)


def default_input_dir() -> str:
    """Resolve default media input directory from env vars or container /output mount."""
    for env_key in ("MKV_HUB_INPUT_DIR", "MKV_HUB_MEDIA_DIR"):
        val = os.environ.get(env_key, "").strip()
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


def _clone_preset(preset: MuxPreset) -> MuxPreset:
    return MuxPreset(
        id=preset.id,
        name=preset.name,
        keep_original_audio=bool(preset.keep_original_audio),
        keep_original_subs=bool(preset.keep_original_subs),
        attach_fonts=bool(preset.attach_fonts),
        default_priority_key=str(preset.default_priority_key or DEFAULT_PRIORITY_KEY),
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
    )


def _default_config_path() -> Path:
    env_path = os.environ.get("MKV_HUB_CONFIG", "").strip()
    if env_path:
        return Path(env_path)
    return Path.home() / ".mkv-hub" / "config.json"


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
            if not self._path.exists():
                self._settings = AppSettings(input_dir=default_input_dir())
                self._presets = [_clone_preset(p) for p in DEFAULT_PRESETS]
                return self.get_settings(), self.list_presets()

            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self._settings = AppSettings(input_dir=default_input_dir())
                self._presets = [_clone_preset(p) for p in DEFAULT_PRESETS]
                return self.get_settings(), self.list_presets()

            raw_settings = raw.get("settings") if isinstance(raw, dict) else None
            if isinstance(raw_settings, dict):
                raw_input_dir = str(raw_settings.get("input_dir", "") or "").strip()
                self._settings = AppSettings(
                    mkvmerge_path=str(raw_settings.get("mkvmerge_path", "")),
                    ffmpeg_path=str(raw_settings.get("ffmpeg_path", "")),
                    concurrency=_clamp_concurrency(raw_settings.get("concurrency", 1)),
                    default_preset_id=str(raw_settings.get("default_preset_id", "default") or "default"),
                    duplicate_policy=_normalize_duplicate_policy(
                        raw_settings.get("duplicate_policy", "rename")
                    ),
                    output_dir=str(raw_settings.get("output_dir", "")),
                    input_dir=raw_input_dir or default_input_dir(),
                    password_hash=str(raw_settings.get("password_hash", "") or ""),
                    auth_setup_done=bool(raw_settings.get("auth_setup_done", False)),
                    makemkv_key=str(raw_settings.get("makemkv_key", "") or ""),
                    makemkv_key_source=_normalize_makemkv_source(
                        raw_settings.get("makemkv_key_source", "")
                    ),
                )
            else:
                self._settings = AppSettings(input_dir=default_input_dir())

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
                    seen_ids.add(preset_id)
                    parsed_presets.append(
                        MuxPreset(
                            id=preset_id,
                            name=name,
                            keep_original_audio=bool(item.get("keep_original_audio", True)),
                            keep_original_subs=bool(item.get("keep_original_subs", False)),
                            attach_fonts=bool(item.get("attach_fonts", True)),
                            default_priority_key=str(
                                item.get("default_priority_key", DEFAULT_PRIORITY_KEY)
                                or DEFAULT_PRIORITY_KEY
                            ),
                            duplicate_policy=_normalize_duplicate_policy(
                                item.get("duplicate_policy", "rename")
                            ),
                            output_dir=str(item.get("output_dir", "")),
                            filename_template=str(item.get("filename_template", "{name}") or "{name}"),
                            drop_compat_audio=bool(item.get("drop_compat_audio", True)),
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
            self._settings = _clone_settings(settings)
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

    def _persist(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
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
