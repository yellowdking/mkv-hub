"""Application state, serialization, and orchestration for mkv-hub UI."""

from __future__ import annotations

import copy
import hashlib
import os
import re
import shutil
import sys
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

import mkv_hub.mux_core as _mux_core_mod
from mkv_hub.iso_reader import inspect_iso_error
from mkv_hub.contracts import (
    DEFAULT_PRIORITY_KEY,
    DEFAULT_PRIORITY_PRESETS,
    LANGUAGE_LABELS,
    MKV_LANGUAGE_CATALOG,
    VIDEO_EXTENSIONS,
    AppSettings,
    DuplicatePolicy,
    EpisodeMatchGroup,
    EpisodeOverride,
    EpisodePlan,
    MatchReport,
    MediaProbeResult,
    MuxBackend,
    MuxCorePort,
    MuxJob,
    MuxPreset,
    PlannedTrack,
    ScanInventory,
    SubtitleBinding,
    SubtitleEnginePort,
    ToolStatus,
    TrackOverride,
    VideoAsset,
    format_mkv_language_display,
    normalize_mkv_language_tag,
)
from mkv_hub.mux_core import (
    ConfigStore,
    FakeMuxBackend,
    MkvmergeBackend,
    MuxCore,
    MuxQueueManager,
    classify_makemkv_key,
    ensure_makemkv_defaults,
    parse_bdinfo,
    read_makemkv_key,
    refresh_makemkv_beta_key,
    set_makemkv_key,
    unlock_builtin_makemkv_key,
    validate_direct_makemkv_key,
)
from mkv_hub.sub_engine import SubtitleEngine
from mkv_hub.ui_app.auth import AuthManager, hash_password


def _is_container_mode() -> bool:
    fn = getattr(_mux_core_mod, "is_container_mode", None)
    if callable(fn):
        return bool(fn())
    return os.environ.get("MKV_HUB_CONTAINER", "").strip() == "1"


def _default_input_dir() -> str:
    fn = getattr(_mux_core_mod, "default_input_dir", None)
    if callable(fn):
        val = str(fn() or "").strip()
        if _is_container_mode() and (not val or val == "/output"):
            for env_key in ("MKV_HUB_INPUT_DIR", "MKV_HUB_MEDIA_DIR"):
                env_val = os.environ.get(env_key, "").strip()
                if env_val:
                    return env_val
            return "/media"
        return val
    for env_key in ("MKV_HUB_INPUT_DIR", "MKV_HUB_MEDIA_DIR"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    return "/media" if _is_container_mode() else ""


def _default_output_dir() -> str:
    fn = getattr(_mux_core_mod, "default_output_dir", None)
    if callable(fn):
        val = str(fn() or "").strip()
        if _is_container_mode() and not val:
            return os.environ.get("MKV_HUB_OUTPUT_DIR", "").strip() or "/output"
        return val
    val = os.environ.get("MKV_HUB_OUTPUT_DIR", "").strip()
    if val:
        return val
    return "/output" if _is_container_mode() else ""


def _clamp_concurrency(value: Any) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return 1
    return max(1, min(4, num))


def _valid_duplicate_policy(value: Any) -> DuplicatePolicy:
    if value in ("rename", "skip", "overwrite"):
        return value
    return "rename"


def _normalize_output_name(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"(?:\.mkv)+$", "", str(value).strip(), flags=re.IGNORECASE).strip()
    return cleaned or None


_LEGACY_PRIORITY_KEYS: dict[str, str] = {
    "简英优先": "双语优先",
    "简日优先": "双语优先",
    "繁日优先": "双语优先",
    "繁英优先": "双语优先",
}

_VALID_LANG_TAG_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


def _valid_priority_key(value: Any) -> str:
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned in _LEGACY_PRIORITY_KEYS:
            return _LEGACY_PRIORITY_KEYS[cleaned]
        if cleaned in DEFAULT_PRIORITY_PRESETS:
            return cleaned
    return DEFAULT_PRIORITY_KEY


def is_desktop_open_supported() -> bool:
    """Return False in containers or headless Linux environments without GUI/xdg-open."""
    if _is_container_mode():
        return False
    if sys.platform.startswith("linux"):
        has_display = bool(
            os.environ.get("DISPLAY", "").strip()
            or os.environ.get("WAYLAND_DISPLAY", "").strip()
        )
        if not has_display and shutil.which("xdg-open") is None:
            return False
    return True


def _source_id(path_obj: Path) -> str:
    norm = os.path.normcase(os.path.abspath(str(path_obj)))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


def _is_bdmv_root(dir_path: Path) -> bool:
    try:
        with os.scandir(dir_path) as it:
            bdmv_dir: Path | None = None
            for entry in it:
                if entry.name.lower() == "bdmv" and entry.is_dir():
                    bdmv_dir = Path(entry.path)
                    break
        if bdmv_dir is None:
            return False
        with os.scandir(bdmv_dir) as bdmv_it:
            for sub in bdmv_it:
                low = sub.name.lower()
                if low == "playlist" and sub.is_dir():
                    return True
                if low in ("index.bdmv", "movieobject.bdmv") and sub.is_file():
                    return True
    except OSError:
        return False
    return False


def _sum_bdmv_size_and_mtime(disc_dir: Path) -> tuple[int, float]:
    total_size = 0
    max_mtime = 0.0
    try:
        max_mtime = disc_dir.stat().st_mtime
    except OSError:
        pass
    stack: list[tuple[Path, bool]] = [(disc_dir, False)]
    while stack:
        curr, in_bdmv = stack.pop()
        try:
            with os.scandir(curr) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    low = name.lower()
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if in_bdmv and low == "backup":
                                continue
                            stack.append((Path(entry.path), low == "bdmv"))
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            total_size += st.st_size
                            if st.st_mtime > max_mtime:
                                max_mtime = st.st_mtime
                    except OSError:
                        continue
        except OSError:
            continue
    return total_size, max_mtime


def _scan_folder_videos(folder: Path) -> tuple[int, int, float]:
    video_count = 0
    total_size = 0
    max_mtime = 0.0
    try:
        max_mtime = folder.stat().st_mtime
    except OSError:
        pass
    stack: list[Path] = [folder]
    while stack:
        curr = stack.pop()
        try:
            with os.scandir(curr) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    low = name.lower()
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if low in ("bdmv", "certificate"):
                                continue
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            total_size += st.st_size
                            if st.st_mtime > max_mtime:
                                max_mtime = st.st_mtime
                            ext = Path(name).suffix.lower()
                            if ext in VIDEO_EXTENSIONS and ext != ".mpls":
                                video_count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return video_count, total_size, max_mtime


class AppService:
    """Thread-safe application state facade consumed by HTTP API and pywebview."""

    def __init__(
        self,
        *,
        sub_engine: SubtitleEnginePort | None = None,
        mux_core: MuxCorePort | None = None,
        backend: MuxBackend | None = None,
        config_store: ConfigStore | None = None,
        queue_manager: MuxQueueManager | None = None,
        auth_manager: AuthManager | None = None,
        use_mock: bool = False,
        config_path: str | Path | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._use_mock = use_mock
        self._auth = auth_manager or AuthManager()

        self._config_store = config_store or ConfigStore(config_path=config_path)
        self._settings = self._config_store.get_settings()
        self._extra_settings: dict[str, Any] = {
            "default_priority_key": _valid_priority_key(
                getattr(self._settings, "default_priority_key", DEFAULT_PRIORITY_KEY)
            ),
            "keep_original_audio": bool(
                getattr(self._settings, "keep_original_audio", True)
            ),
            "keep_original_subs": bool(
                getattr(self._settings, "keep_original_subs", True)
            ),
            "attach_fonts": bool(getattr(self._settings, "attach_fonts", False)),
            "drop_compat_audio": bool(
                getattr(self._settings, "drop_compat_audio", False)
            ),
        }

        if _is_container_mode():
            self._settings.input_dir = self.get_input_dir()
            self._settings.output_dir = self.get_output_dir()

        if backend is None:
            backend = FakeMuxBackend() if use_mock else MkvmergeBackend(self._settings)
        self._backend: MuxBackend = backend

        if sub_engine is None:
            sub_engine = SubtitleEngine()
        self._sub_engine: SubtitleEnginePort = sub_engine

        if mux_core is None:
            mux_core = MuxCore(
                backend=self._backend,
                settings=self._settings,
                config_store=self._config_store,
            )
        self._mux_core: MuxCorePort = mux_core

        self._queue: MuxQueueManager = queue_manager or MuxQueueManager(
            backend=self._backend,
            concurrency=self._settings.concurrency,
            duplicate_policy=self._settings.duplicate_policy,
        )

        self._tool_status = self._detect_tools_internal()

        self._imported_paths: list[str] = []
        self._inventory = ScanInventory()
        self._report = MatchReport(inventory=self._inventory)
        self._probes: dict[str, MediaProbeResult] = {}
        self._overrides_by_video: dict[str, EpisodeOverride] = {}
        self._subtitle_assignments: dict[str, tuple[str | None, bool]] = {}
        self._plans_by_video: dict[str, EpisodePlan] = {}
        self._pending_subtitles: list[SubtitleBinding] = []
        self._effective_bindings: dict[str, list[SubtitleBinding]] = {}

        if _is_container_mode() and not use_mock:
            try:
                sources = self.list_media_sources()
                muxable = [
                    s for s in sources if s.get("kind") in ("bdmv", "iso", "folder", "video")
                ]
                if muxable:
                    self.import_paths([muxable[0]["path"]], replace=True)
            except Exception:  # noqa: BLE001
                pass

    @property
    def auth(self) -> AuthManager:
        return self._auth

    def _setting_value(self, field_name: str, default: Any) -> Any:
        if hasattr(self._settings, field_name):
            return getattr(self._settings, field_name)
        return self._extra_settings.get(field_name, default)

    def _set_setting_value(self, field_name: str, value: Any) -> None:
        self._extra_settings[field_name] = value
        if hasattr(self._settings, field_name):
            setattr(self._settings, field_name, value)

    def get_auth_status(
        self, token: str | None = None, *, authenticated: bool | None = None
    ) -> dict[str, bool]:
        with self._lock:
            return self._auth.get_status(
                self._settings, token, authenticated=authenticated
            )

    def setup_auth(self, password: str, *, skip: bool = False) -> dict[str, bool]:
        with self._lock:
            if skip:
                self._settings.password_hash = ""
                self._settings.auth_setup_done = True
            else:
                if not password or not password.strip():
                    raise ValueError("请输入密码")
                self._settings.password_hash = hash_password(password)
                self._settings.auth_setup_done = True
            self._settings = self._config_store.save_settings(self._settings)
            return self._auth.get_status(self._settings, authenticated=True)

    def verify_login(self, password: str) -> bool:
        with self._lock:
            return self._auth.verify_active_password(password, self._settings)

    def is_auth_required(self) -> bool:
        with self._lock:
            return self._auth.is_auth_required(self._settings)

    def verify_session_token(self, token: str | None) -> bool:
        with self._lock:
            return self._auth.verify_session_token(token, self._settings)

    def build_set_cookie_header(self) -> str:
        with self._lock:
            return self._auth.build_set_cookie_header(self._settings)

    def get_input_dir(self) -> str:
        with self._lock:
            if _is_container_mode():
                return _default_input_dir() or "/media"
            return (self._settings.input_dir or "").strip() or _default_input_dir()

    def get_output_dir(self) -> str:
        with self._lock:
            if _is_container_mode():
                return _default_output_dir() or "/output"
            return (self._settings.output_dir or "").strip() or _default_output_dir()

    def list_media_sources(self) -> list[dict[str, Any]]:
        """Discover selectable BDMV, ISO, show folder, and video projects in input_dir."""
        with self._lock:
            in_dir = self.get_input_dir()
        if not in_dir:
            return []
        root = Path(in_dir)
        try:
            if not root.is_dir():
                return []
        except OSError:
            return []

        if _is_bdmv_root(root):
            size_bytes, mtime = _sum_bdmv_size_and_mtime(root)
            return [
                {
                    "id": _source_id(root),
                    "name": root.name or str(root),
                    "path": str(root),
                    "kind": "bdmv",
                    "video_count": 1,
                    "size_bytes": size_bytes,
                    "modified_at": mtime,
                }
            ]

        sources: list[dict[str, Any]] = []
        skip_names = {"$recycle.bin", "system volume information"}

        try:
            top_entries = sorted(
                (
                    e
                    for e in os.scandir(root)
                    if not e.name.startswith(".") and e.name.lower() not in skip_names
                ),
                key=lambda item: (item.name.lower(), item.name),
            )
        except OSError:
            return []

        for entry in top_entries:
            entry_path = Path(entry.path)
            try:
                if entry.is_file():
                    ext = Path(entry.name).suffix.lower()
                    st = entry.stat()
                    if ext == ".iso":
                        sources.append(
                            {
                                "id": _source_id(entry_path),
                                "name": Path(entry.name).stem,
                                "path": str(entry_path),
                                "kind": "iso",
                                "video_count": 1,
                                "size_bytes": st.st_size,
                                "modified_at": st.st_mtime,
                            }
                        )
                    elif ext in VIDEO_EXTENSIONS and ext != ".mpls":
                        sources.append(
                            {
                                "id": _source_id(entry_path),
                                "name": entry.name,
                                "path": str(entry_path),
                                "kind": "video",
                                "video_count": 1,
                                "size_bytes": st.st_size,
                                "modified_at": st.st_mtime,
                            }
                        )
                elif entry.is_dir():
                    if _is_bdmv_root(entry_path):
                        size_bytes, mtime = _sum_bdmv_size_and_mtime(entry_path)
                        sources.append(
                            {
                                "id": _source_id(entry_path),
                                "name": entry.name,
                                "path": str(entry_path),
                                "kind": "bdmv",
                                "video_count": 1,
                                "size_bytes": size_bytes,
                                "modified_at": mtime,
                            }
                        )
                        continue

                    # Check depth-2 children for BDMV or ISO inside category folders.
                    try:
                        sub_entries = sorted(
                            (
                                s
                                for s in os.scandir(entry_path)
                                if not s.name.startswith(".")
                                and s.name.lower() not in skip_names
                            ),
                            key=lambda item: (item.name.lower(), item.name),
                        )
                    except OSError:
                        sub_entries = []

                    has_depth2_disc = False
                    for sub in sub_entries:
                        try:
                            if sub.is_dir() and _is_bdmv_root(Path(sub.path)):
                                has_depth2_disc = True
                                break
                            if sub.is_file() and Path(sub.name).suffix.lower() == ".iso":
                                has_depth2_disc = True
                                break
                        except OSError:
                            continue

                    if has_depth2_disc:
                        for sub in sub_entries:
                            sub_path = Path(sub.path)
                            try:
                                if sub.is_dir():
                                    if _is_bdmv_root(sub_path):
                                        sz, mt = _sum_bdmv_size_and_mtime(sub_path)
                                        sources.append(
                                            {
                                                "id": _source_id(sub_path),
                                                "name": sub.name,
                                                "path": str(sub_path),
                                                "kind": "bdmv",
                                                "video_count": 1,
                                                "size_bytes": sz,
                                                "modified_at": mt,
                                            }
                                        )
                                    else:
                                        vc, sz, mt = _scan_folder_videos(sub_path)
                                        if vc > 0:
                                            sources.append(
                                                {
                                                    "id": _source_id(sub_path),
                                                    "name": sub.name,
                                                    "path": str(sub_path),
                                                    "kind": "folder",
                                                    "video_count": vc,
                                                    "size_bytes": sz,
                                                    "modified_at": mt,
                                                }
                                            )
                                elif sub.is_file():
                                    sub_ext = Path(sub.name).suffix.lower()
                                    st = sub.stat()
                                    if sub_ext == ".iso":
                                        sources.append(
                                            {
                                                "id": _source_id(sub_path),
                                                "name": Path(sub.name).stem,
                                                "path": str(sub_path),
                                                "kind": "iso",
                                                "video_count": 1,
                                                "size_bytes": st.st_size,
                                                "modified_at": st.st_mtime,
                                            }
                                        )
                                    elif (
                                        sub_ext in VIDEO_EXTENSIONS
                                        and sub_ext != ".mpls"
                                    ):
                                        sources.append(
                                            {
                                                "id": _source_id(sub_path),
                                                "name": sub.name,
                                                "path": str(sub_path),
                                                "kind": "video",
                                                "video_count": 1,
                                                "size_bytes": st.st_size,
                                                "modified_at": st.st_mtime,
                                            }
                                        )
                            except OSError:
                                continue
                    else:
                        vc, sz, mt = _scan_folder_videos(entry_path)
                        if vc > 0:
                            sources.append(
                                {
                                    "id": _source_id(entry_path),
                                    "name": entry.name,
                                    "path": str(entry_path),
                                    "kind": "folder",
                                    "video_count": vc,
                                    "size_bytes": sz,
                                    "modified_at": mt,
                                }
                            )
            except OSError:
                continue

        return sources

    def scan_media_sources(self) -> dict[str, Any]:
        with self._lock:
            return self.get_state(authenticated=True)

    def _makemkv_settings_conf_path(self) -> Path:
        return self._config_store.path.parent / "settings.conf"

    def _effective_makemkv_key(self) -> str:
        return self._settings.makemkv_key.strip() or read_makemkv_key(
            self._makemkv_settings_conf_path()
        )

    def _detect_tools_internal(self) -> ToolStatus:
        try:
            return self._backend.detect_tools(self._settings)
        except TypeError:
            return self._mux_core.detect_tools()

    def detect_tools(self) -> dict[str, Any]:
        with self._lock:
            self._tool_status = self._detect_tools_internal()
            return self._serialize_tool_status(self._tool_status)

    def _effective_preset(self) -> MuxPreset:
        priority_key = _valid_priority_key(
            self._setting_value("default_priority_key", DEFAULT_PRIORITY_KEY)
        )
        return MuxPreset(
            id="default",
            name=priority_key,
            keep_original_audio=bool(
                self._setting_value("keep_original_audio", True)
            ),
            keep_original_subs=bool(
                self._setting_value("keep_original_subs", True)
            ),
            attach_fonts=bool(self._setting_value("attach_fonts", False)),
            default_priority_key=priority_key,
            duplicate_policy=self._settings.duplicate_policy,
            output_dir=self.get_output_dir(),
            filename_template="{name}",
            drop_compat_audio=bool(self._setting_value("drop_compat_audio", False)),
        )

    def import_paths(
        self, raw_paths: list[str], *, replace: bool = True
    ) -> dict[str, Any]:
        with self._lock:
            cleaned = [
                os.path.normpath(p.strip())
                for p in raw_paths
                if isinstance(p, str) and p.strip()
            ]
            if not cleaned:
                raise ValueError("请输入有效路径")
            existing = [p for p in cleaned if os.path.exists(p)]
            if not existing:
                raise ValueError("路径不存在")

            prev_imported = list(self._imported_paths)
            if replace:
                self._imported_paths = list(dict.fromkeys(existing))
                self._probes.clear()
                self._overrides_by_video.clear()
                self._subtitle_assignments.clear()
                self._plans_by_video.clear()
                self._pending_subtitles.clear()
                self._effective_bindings.clear()
            else:
                for p in existing:
                    if p not in self._imported_paths:
                        self._imported_paths.append(p)

            self._rebuild_match_and_plans()
            if len(existing) == 1 and Path(existing[0]).suffix.lower() == ".iso":
                single_iso = existing[0]
                if not self._inventory.videos:
                    if replace:
                        self._imported_paths.clear()
                        self._rebuild_match_and_plans()
                    else:
                        self._imported_paths = prev_imported
                        self._rebuild_match_and_plans()
                    raise ValueError(inspect_iso_error(single_iso))
                if not self._use_mock and len(self._inventory.videos) == 1:
                    iso_vid = self._inventory.videos[0]
                    iso_probe = self._probes.get(iso_vid.id)
                    if (
                        getattr(iso_vid, "source_type", "") == "iso"
                        and (iso_probe is None or not iso_probe.tracks)
                    ):
                        iso_err = inspect_iso_error(single_iso)
                        if "加密" in iso_err:
                            if replace:
                                self._imported_paths.clear()
                            else:
                                self._imported_paths = prev_imported
                            self._probes.clear()
                            self._plans_by_video.clear()
                            self._rebuild_match_and_plans()
                            raise ValueError(iso_err)
            return self.get_state()

    def rematch(self) -> dict[str, Any]:
        with self._lock:
            if self._imported_paths:
                self._rebuild_match_and_plans()
            return self.get_state()

    def clear_workbench(self) -> dict[str, Any]:
        with self._lock:
            self._imported_paths.clear()
            self._inventory = ScanInventory()
            self._report = MatchReport(inventory=self._inventory)
            self._probes.clear()
            self._overrides_by_video.clear()
            self._subtitle_assignments.clear()
            self._plans_by_video.clear()
            self._pending_subtitles.clear()
            self._effective_bindings.clear()
            return self.get_state()

    def _apply_saved_playlist_overrides(self) -> None:
        for video in self._inventory.videos:
            if getattr(video, "source_type", "file") not in ("bdmv", "iso"):
                continue
            ov = self._overrides_by_video.get(video.id)
            pl_name = getattr(ov, "playlist_name", None) if ov is not None else None
            if not pl_name:
                continue
            playlists = getattr(video, "playlists", None) or []
            matched = next(
                (
                    p
                    for p in playlists
                    if p.playlist_name.lower() == pl_name.lower()
                ),
                None,
            )
            if matched is not None:
                video.path = matched.playlist_path
                if hasattr(video, "playlist_name"):
                    video.playlist_name = matched.playlist_name
                if hasattr(video, "duration_seconds"):
                    video.duration_seconds = matched.duration_seconds
                if hasattr(video, "size_bytes"):
                    video.size_bytes = matched.size_bytes
                if hasattr(video, "chapter_count"):
                    video.chapter_count = matched.chapter_count

    def _rebuild_match_and_plans(self) -> None:
        self._inventory = self._sub_engine.scan_sources(list(self._imported_paths))
        self._apply_saved_playlist_overrides()
        self._report = self._sub_engine.match_episodes(self._inventory)
        self._apply_assignments_and_build_plans()

    def _collect_all_bindings(self) -> dict[str, SubtitleBinding]:
        by_sub_id: dict[str, SubtitleBinding] = {}
        for group in self._report.groups:
            for bindings in group.bindings_by_video.values():
                for b in bindings:
                    by_sub_id[b.subtitle_id] = copy.deepcopy(b)
            for b in group.pending_subtitles:
                by_sub_id[b.subtitle_id] = copy.deepcopy(b)
        for b in self._report.unassigned_subtitles:
            by_sub_id[b.subtitle_id] = copy.deepcopy(b)
        return by_sub_id

    def _apply_assignments_and_build_plans(self) -> None:
        all_videos: dict[str, VideoAsset] = {v.id: v for v in self._inventory.videos}
        all_bindings = self._collect_all_bindings()

        effective_bindings: dict[str, list[SubtitleBinding]] = {
            vid: [] for vid in all_videos
        }
        pending_list: list[SubtitleBinding] = []

        for sub_id, binding in all_bindings.items():
            if sub_id in self._subtitle_assignments:
                target_vid, confirmed = self._subtitle_assignments[sub_id]
                binding.video_id = target_vid if target_vid in all_videos else None
                if binding.video_id is None:
                    binding.status = "unmatched"
                elif confirmed:
                    binding.status = "confirmed"
                else:
                    binding.status = "ambiguous"

            if binding.video_id and binding.video_id in all_videos:
                effective_bindings[binding.video_id].append(binding)
                if binding.status != "confirmed":
                    pending_list.append(binding)
            else:
                binding.video_id = None
                binding.status = "unmatched"
                pending_list.append(binding)

        self._effective_bindings = effective_bindings
        self._pending_subtitles = pending_list

        for group in self._report.groups:
            group_bindings: dict[str, list[SubtitleBinding]] = {}
            group_pending: list[SubtitleBinding] = []
            matched_videos = 0
            ambiguous_count = 0
            for video in group.videos:
                v_bindings = effective_bindings.get(video.id, [])
                group_bindings[video.id] = v_bindings
                has_confirmed = any(b.status == "confirmed" for b in v_bindings)
                has_ambiguous = any(b.status == "ambiguous" for b in v_bindings)
                if has_confirmed:
                    matched_videos += 1
                if has_ambiguous:
                    ambiguous_count += 1
                for b in v_bindings:
                    if b.status != "confirmed":
                        group_pending.append(b)
            group.bindings_by_video = group_bindings
            group.pending_subtitles = group_pending
            group.matched_count = matched_videos
            group.total_videos = len(group.videos)
            group.ambiguous_count = ambiguous_count

        self._rebuild_all_plans()

    def _safe_probe_video(self, video_path: str) -> MediaProbeResult:
        try:
            return self._mux_core.probe_video(video_path)
        except (RuntimeError, OSError):
            return MediaProbeResult(path=video_path)

    def _rebuild_all_plans(self) -> None:
        preset = self._effective_preset()
        new_plans: dict[str, EpisodePlan] = {}
        for video in self._inventory.videos:
            probe = self._probes.get(video.id)
            if probe is None or probe.path != video.path:
                probe = self._safe_probe_video(video.path)
                self._probes[video.id] = probe
            bindings = self._effective_bindings.get(video.id, [])
            override = self._overrides_by_video.get(video.id)
            plan = self._mux_core.build_episode_plan(
                video=video,
                probe=probe,
                bindings=bindings,
                inventory=self._inventory,
                preset=preset,
                override=override,
                sub_engine=self._sub_engine,
            )
            new_plans[video.id] = plan
        self._plans_by_video = new_plans

    def _rebuild_single_plan(self, video_id: str) -> EpisodePlan:
        video = next((v for v in self._inventory.videos if v.id == video_id), None)
        if video is None:
            raise KeyError("未找到视频")
        probe = self._probes.get(video_id)
        if probe is None or probe.path != video.path:
            probe = self._safe_probe_video(video.path)
            self._probes[video_id] = probe
        plan = self._mux_core.build_episode_plan(
            video=video,
            probe=probe,
            bindings=self._effective_bindings.get(video_id, []),
            inventory=self._inventory,
            preset=self._effective_preset(),
            override=self._overrides_by_video.get(video_id),
            sub_engine=self._sub_engine,
        )
        self._plans_by_video[video_id] = plan
        return plan

    def assign_pending_subtitle(
        self,
        subtitle_id: str,
        video_id: str | None,
        *,
        confirm: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            all_bindings = self._collect_all_bindings()
            if subtitle_id not in all_bindings:
                raise KeyError("未找到字幕")
            if video_id is not None and not any(
                v.id == video_id for v in self._inventory.videos
            ):
                raise KeyError("未找到视频")

            prev_assignment = self._subtitle_assignments.get(subtitle_id)
            prev_vid = (
                prev_assignment[0]
                if prev_assignment
                else all_bindings[subtitle_id].video_id
            )
            if prev_vid and prev_vid in self._overrides_by_video:
                self._overrides_by_video[prev_vid].subtitle_video_overrides.pop(
                    subtitle_id, None
                )

            self._subtitle_assignments[subtitle_id] = (
                video_id,
                confirm and video_id is not None,
            )
            if video_id is not None:
                override = self._overrides_by_video.setdefault(
                    video_id, EpisodeOverride(video_id=video_id)
                )
                override.subtitle_video_overrides[subtitle_id] = video_id

            self._apply_assignments_and_build_plans()
            return self.get_state()

    def update_episode_override(
        self, video_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        with self._lock:
            video = next((v for v in self._inventory.videos if v.id == video_id), None)
            if video is None:
                raise KeyError("未找到视频")
            override = self._overrides_by_video.setdefault(
                video_id, EpisodeOverride(video_id=video_id)
            )

            if "playlist_name" in payload and payload["playlist_name"] is not None:
                req_pl = str(payload["playlist_name"]).strip()
                if req_pl and getattr(video, "source_type", "file") in ("bdmv", "iso"):
                    playlists = getattr(video, "playlists", None) or []
                    matched_pl = next(
                        (
                            p
                            for p in playlists
                            if p.playlist_name.lower() == req_pl.lower()
                        ),
                        None,
                    )
                    if matched_pl is None:
                        raise ValueError("未找到播放列表")
                    old_path = video.path
                    if hasattr(override, "playlist_name"):
                        override.playlist_name = matched_pl.playlist_name
                    video.path = matched_pl.playlist_path
                    if hasattr(video, "playlist_name"):
                        video.playlist_name = matched_pl.playlist_name
                    if hasattr(video, "duration_seconds"):
                        video.duration_seconds = matched_pl.duration_seconds
                    if hasattr(video, "size_bytes"):
                        video.size_bytes = matched_pl.size_bytes
                    if hasattr(video, "chapter_count"):
                        video.chapter_count = matched_pl.chapter_count
                    if old_path != matched_pl.playlist_path:
                        for emb_key in [
                            k
                            for k in override.track_overrides
                            if k.startswith("emb:")
                        ]:
                            override.track_overrides.pop(emb_key, None)
                        override.track_order = [
                            k
                            for k in override.track_order
                            if not k.startswith("emb:")
                        ]
                    self._probes[video_id] = self._safe_probe_video(
                        matched_pl.playlist_path
                    )

            if "output_name" in payload:
                override.output_name = _normalize_output_name(payload["output_name"])
            if "keep_original_audio" in payload:
                val = payload["keep_original_audio"]
                override.keep_original_audio = None if val is None else bool(val)
            if "keep_original_subs" in payload:
                val = payload["keep_original_subs"]
                override.keep_original_subs = None if val is None else bool(val)
            if "attach_fonts" in payload:
                val = payload["attach_fonts"]
                override.attach_fonts = None if val is None else bool(val)
            if "track_order" in payload:
                raw_order = payload["track_order"]
                if raw_order is None:
                    override.track_order = []
                elif isinstance(raw_order, list):
                    override.track_order = [
                        str(k).strip() for k in raw_order if str(k).strip()
                    ]
                else:
                    raise ValueError("轨道顺序格式无效")

            track_patch = payload.get("track")
            if isinstance(track_patch, dict):
                track_key = str(track_patch.get("track_key", ""))
                if not track_key:
                    raise ValueError("缺少轨道标识")
                current_plan = self._plans_by_video.get(video_id)
                target_track = (
                    next((t for t in current_plan.tracks if t.track_key == track_key), None)
                    if current_plan is not None
                    else None
                )
                t_ov = override.track_overrides.setdefault(track_key, TrackOverride())
                if "enabled" in track_patch:
                    t_ov.enabled = (
                        None
                        if track_patch["enabled"] is None
                        else bool(track_patch["enabled"])
                    )
                if "language" in track_patch:
                    raw_lang = track_patch["language"]
                    if raw_lang is None:
                        t_ov.language = None
                    else:
                        cleaned_lang = str(raw_lang).replace("_", "-").strip()
                        if not cleaned_lang or not _VALID_LANG_TAG_RE.match(cleaned_lang):
                            raise ValueError("无效语言")
                        t_ov.language = normalize_mkv_language_tag(cleaned_lang)
                        t_ov.language_label = None
                if "language_label" in track_patch:
                    lang = track_patch["language_label"]
                    if lang is not None and lang not in LANGUAGE_LABELS:
                        raise ValueError("无效语言")
                    t_ov.language_label = lang
                    if lang is not None:
                        t_ov.language = None
                if "track_name" in track_patch:
                    name = track_patch["track_name"]
                    t_ov.track_name = None if name is None else str(name)
                if "is_forced" in track_patch:
                    forced = track_patch["is_forced"]
                    t_ov.is_forced = None if forced is None else bool(forced)
                if "is_default" in track_patch:
                    is_def = track_patch["is_default"]
                    t_ov.is_default = None if is_def is None else bool(is_def)
                    if (
                        is_def is True
                        and current_plan is not None
                        and target_track is not None
                    ):
                        for peer in current_plan.tracks:
                            if (
                                peer.track_key != track_key
                                and peer.track_type == target_track.track_type
                            ):
                                peer_ov = override.track_overrides.setdefault(
                                    peer.track_key, TrackOverride()
                                )
                                peer_ov.is_default = False

            self._rebuild_single_plan(video_id)
            return self.get_state()

    def apply_bdinfo(self, video_id: str, raw_text: str) -> dict[str, Any]:
        with self._lock:
            if not raw_text or not raw_text.strip():
                raise ValueError("请输入 BDInfo 内容")
            video = next((v for v in self._inventory.videos if v.id == video_id), None)
            if video is None:
                raise KeyError("未找到视频")

            probe = self._probes.get(video_id)
            if probe is None:
                probe = self._safe_probe_video(video.path)
                self._probes[video_id] = probe

            parsed = parse_bdinfo(raw_text)
            if (
                not parsed.audio_tracks
                and not parsed.subtitle_tracks
                and not parsed.disc_title
            ):
                raise ValueError("未能解析到 BDInfo 信息")

            override = self._overrides_by_video.setdefault(
                video_id, EpisodeOverride(video_id=video_id)
            )

            emb_audio = [t for t in probe.tracks if t.track_type == "audio"]
            for bd_track, emb_track in zip(parsed.audio_tracks, emb_audio):
                key = f"emb:audio:{emb_track.track_id}"
                t_ov = override.track_overrides.setdefault(key, TrackOverride())
                bd_code = getattr(bd_track, "language_code", "und") or "und"
                if bd_code != "und" or normalize_mkv_language_tag(emb_track.language) == "und":
                    t_ov.language = bd_code
                if bd_track.language_label in LANGUAGE_LABELS and (
                    bd_track.language_label != "未知"
                    or emb_track.language_label == "未知"
                ):
                    t_ov.language_label = bd_track.language_label
                t_ov.track_name = bd_track.track_name if bd_track.track_name else None

            emb_subs = [t for t in probe.tracks if t.track_type == "subtitle"]
            for bd_track, emb_track in zip(parsed.subtitle_tracks, emb_subs):
                key = f"emb:subtitle:{emb_track.track_id}"
                t_ov = override.track_overrides.setdefault(key, TrackOverride())
                bd_code = getattr(bd_track, "language_code", "und") or "und"
                if bd_code != "und" or normalize_mkv_language_tag(emb_track.language) == "und":
                    t_ov.language = bd_code
                if bd_track.language_label in LANGUAGE_LABELS and (
                    bd_track.language_label != "未知"
                    or emb_track.language_label == "未知"
                ):
                    t_ov.language_label = bd_track.language_label
                t_ov.track_name = bd_track.track_name if bd_track.track_name else None

            if parsed.disc_title and override.output_name is None:
                clean_title = re.sub(r'[\\/:*?"<>|\r\n]+', " ", parsed.disc_title)
                clean_title = re.sub(r"\s{2,}", " ", clean_title).strip(" .")
                normalized = _normalize_output_name(clean_title)
                if normalized:
                    override.output_name = normalized

            self._rebuild_single_plan(video_id)
            return self.get_state()

    def update_makemkv_key(
        self,
        *,
        action: str | None = None,
        key: str | None = None,
        passcode: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            config_dir = self._config_store.path.parent
            settings_conf, _ = ensure_makemkv_defaults(config_dir)
            if action == "refresh":
                resolved_key = refresh_makemkv_beta_key(settings_conf)
                key_kind = "beta"
            elif action == "unlock":
                raw_pass = str(passcode if passcode is not None else (key or "")).strip()
                if not raw_pass:
                    raise ValueError("请输入口令")
                resolved_key = unlock_builtin_makemkv_key(raw_pass)
                if resolved_key is None:
                    raise ValueError("口令错误")
                set_makemkv_key(resolved_key, settings_conf)
                key_kind = "builtin"
            elif action in (None, "", "set"):
                resolved_key, key_kind = validate_direct_makemkv_key(str(key or ""))
                set_makemkv_key(resolved_key, settings_conf)
            else:
                raise ValueError("无效操作")

            self._settings.makemkv_key = resolved_key
            self._settings.makemkv_key_source = key_kind
            self._settings = self._config_store.save_settings(self._settings)
            return {
                "ok": True,
                "key_kind": key_kind,
                "state": self.get_state(authenticated=True),
            }

    def reset_episode_override(self, video_id: str) -> dict[str, Any]:
        with self._lock:
            video = next((v for v in self._inventory.videos if v.id == video_id), None)
            if video is None:
                raise KeyError("未找到视频")
            self._overrides_by_video.pop(video_id, None)
            if getattr(video, "source_type", "file") in ("bdmv", "iso"):
                playlists = getattr(video, "playlists", None) or []
                if playlists:
                    main_pl = next(
                        (
                            p
                            for p in playlists
                            if getattr(p, "is_main_feature", False)
                        ),
                        playlists[0],
                    )
                    if video.path != main_pl.playlist_path:
                        video.path = main_pl.playlist_path
                        if hasattr(video, "playlist_name"):
                            video.playlist_name = main_pl.playlist_name
                        if hasattr(video, "duration_seconds"):
                            video.duration_seconds = main_pl.duration_seconds
                        if hasattr(video, "size_bytes"):
                            video.size_bytes = main_pl.size_bytes
                        if hasattr(video, "chapter_count"):
                            video.chapter_count = main_pl.chapter_count
                        self._probes[video_id] = self._safe_probe_video(
                            main_pl.playlist_path
                        )
            to_drop = [
                sub_id
                for sub_id, (assigned_vid, _) in self._subtitle_assignments.items()
                if assigned_vid == video_id
            ]
            for sub_id in to_drop:
                self._subtitle_assignments.pop(sub_id, None)
            self._apply_assignments_and_build_plans()
            return self.get_state()

    def sync_group_policy(self, group_key: str, source_video_id: str) -> dict[str, Any]:
        with self._lock:
            group = next((g for g in self._report.groups if g.group_key == group_key), None)
            if group is None:
                raise KeyError("未找到分组")
            source_plan = self._plans_by_video.get(source_video_id)
            if source_plan is None:
                raise KeyError("未找到视频")

            target_plans = [
                self._plans_by_video[v.id]
                for v in group.videos
                if v.id != source_video_id and v.id in self._plans_by_video
            ]
            if not target_plans:
                return self.get_state()

            source_ov = self._overrides_by_video.get(source_video_id)
            source_has_lang_tag = bool(
                source_ov
                and any(ov.language is not None for ov in source_ov.track_overrides.values())
            )
            if source_ov is not None:
                for target_plan in target_plans:
                    t_ov = self._overrides_by_video.setdefault(
                        target_plan.video.id, EpisodeOverride(video_id=target_plan.video.id)
                    )
                    if (
                        t_ov.keep_original_audio is None
                        and source_ov.keep_original_audio is not None
                    ):
                        t_ov.keep_original_audio = source_ov.keep_original_audio
                    if (
                        t_ov.keep_original_subs is None
                        and source_ov.keep_original_subs is not None
                    ):
                        t_ov.keep_original_subs = source_ov.keep_original_subs
                    if t_ov.attach_fonts is None and source_ov.attach_fonts is not None:
                        t_ov.attach_fonts = source_ov.attach_fonts

            updated = self._mux_core.apply_group_policy(
                source_plan, target_plans, self._overrides_by_video
            )
            for synced_plan in updated:
                vid = synced_plan.video.id
                old_plan = self._plans_by_video.get(vid)
                old_tracks = (
                    {t.track_key: t for t in old_plan.tracks} if old_plan else {}
                )
                ep_ov = self._overrides_by_video.setdefault(
                    vid, EpisodeOverride(video_id=vid)
                )
                for track in synced_plan.tracks:
                    old_track = old_tracks.get(track.track_key)
                    existing_ov = ep_ov.track_overrides.get(track.track_key)
                    t_ov = existing_ov or TrackOverride()
                    changed = False

                    if t_ov.enabled is None and (
                        old_track is None or old_track.enabled != track.enabled
                    ):
                        if old_track is not None and old_track.enabled != track.enabled:
                            t_ov.enabled = track.enabled
                            changed = True
                    if t_ov.language is None and t_ov.language_label is None and (
                        old_track is not None
                        and (
                            old_track.bcp47 != track.bcp47
                            or old_track.language_label != track.language_label
                        )
                    ):
                        if source_has_lang_tag and old_track.bcp47 != track.bcp47:
                            t_ov.language = normalize_mkv_language_tag(
                                track.iso639_2, track.bcp47
                            )
                        else:
                            t_ov.language_label = track.language_label
                        changed = True
                    if t_ov.track_name is None and (
                        old_track is not None and old_track.track_name != track.track_name
                    ):
                        t_ov.track_name = track.track_name
                        changed = True
                    if t_ov.is_default is None and (
                        old_track is not None and old_track.is_default != track.is_default
                    ):
                        t_ov.is_default = track.is_default
                        changed = True
                    if t_ov.is_forced is None and (
                        old_track is not None and old_track.is_forced != track.is_forced
                    ):
                        t_ov.is_forced = track.is_forced
                        changed = True

                    if changed and existing_ov is None:
                        ep_ov.track_overrides[track.track_key] = t_ov

                self._rebuild_single_plan(vid)
            return self.get_state()

    def get_episode_preview(self, video_id: str) -> dict[str, Any]:
        with self._lock:
            plan = self._plans_by_video.get(video_id)
            if plan is None:
                raise KeyError("未找到视频")
            command = self._build_command(plan)
            return {
                "video_id": video_id,
                "output_dir": plan.output_dir,
                "output_filename": plan.output_filename,
                "output_path": plan.output_path,
                "duplicate_conflict": plan.duplicate_conflict,
                "tracks": [self._serialize_track(t) for t in plan.tracks],
                "attached_fonts": list(plan.attached_fonts),
                "missing_fonts": list(plan.missing_fonts),
                "command": command,
            }

    def _build_command(self, plan: EpisodePlan) -> list[str]:
        preview_fn = getattr(self._mux_core, "preview_command", None)
        if callable(preview_fn):
            cmd = preview_fn(plan)
            if isinstance(cmd, list):
                return [str(x) for x in cmd]
        from mkv_hub.mux_core import build_mkvmerge_command

        exe = self._tool_status.mkvmerge_path or self._settings.mkvmerge_path or "mkvmerge"
        return build_mkvmerge_command(plan, mkvmerge_bin=exe)

    def start_queue(
        self,
        video_ids: list[str] | None = None,
        *,
        confirmed_overwrite: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if not self._tool_status.mkvmerge_available and not self._use_mock:
                self._tool_status = self._detect_tools_internal()
                if not self._tool_status.mkvmerge_available:
                    raise RuntimeError("缺少 mkvmerge")

            target_ids = (
                list(video_ids)
                if video_ids
                else [v.id for v in self._inventory.videos if v.id in self._plans_by_video]
            )
            if not target_ids:
                raise ValueError("没有可混流的任务")

            selected_plans: list[EpisodePlan] = []
            conflicts: list[str] = []
            for vid in target_ids:
                plan = self._plans_by_video.get(vid)
                if plan is None:
                    continue
                has_conflict = plan.duplicate_conflict or os.path.exists(plan.output_path)
                if has_conflict:
                    conflicts.append(plan.output_path)
                selected_plans.append(copy.deepcopy(plan))

            if not selected_plans:
                raise ValueError("没有可混流的任务")

            if (
                self._settings.duplicate_policy == "overwrite"
                and conflicts
                and not confirmed_overwrite
            ):
                return {
                    "needs_confirm": True,
                    "conflicts": conflicts,
                    "state": self.get_state(),
                }

            self._queue.set_concurrency(self._settings.concurrency)
            self._queue.set_duplicate_policy(self._settings.duplicate_policy)
            self._queue.enqueue_many(
                selected_plans, duplicate_policy=self._settings.duplicate_policy
            )
            self._queue.start()
            return {
                "needs_confirm": False,
                "conflicts": [],
                "state": self.get_state(),
            }

    def cancel_queue(self, job_id: str | None = None) -> dict[str, Any]:
        if job_id:
            self._queue.cancel_job(job_id)
        else:
            for job in self._queue.list_jobs():
                if job.status in ("waiting", "running"):
                    self._queue.cancel_job(job.job_id)
        return self.get_state()

    def retry_queue(
        self, job_id: str | None = None, *, failed_only: bool = False
    ) -> dict[str, Any]:
        if job_id:
            self._queue.retry_job(job_id)
        elif failed_only:
            self._queue.retry_failed()
        self._queue.start()
        return self.get_state()

    def clear_done_queue(self) -> dict[str, Any]:
        self._queue.clear_completed()
        return self.get_state()

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "mkvmerge_path" in payload:
                self._settings.mkvmerge_path = str(payload["mkvmerge_path"] or "").strip()
            if "ffmpeg_path" in payload:
                self._settings.ffmpeg_path = str(payload["ffmpeg_path"] or "").strip()
            if "concurrency" in payload:
                self._settings.concurrency = _clamp_concurrency(payload["concurrency"])
            if "duplicate_policy" in payload:
                self._settings.duplicate_policy = _valid_duplicate_policy(
                    payload["duplicate_policy"]
                )

            if _is_container_mode():
                self._settings.input_dir = self.get_input_dir()
                self._settings.output_dir = self.get_output_dir()
            else:
                if "output_dir" in payload:
                    self._settings.output_dir = str(payload["output_dir"] or "").strip()
                if "input_dir" in payload:
                    self._settings.input_dir = str(payload["input_dir"] or "").strip()

            if "default_priority_key" in payload:
                self._set_setting_value(
                    "default_priority_key",
                    _valid_priority_key(payload["default_priority_key"]),
                )
            if "keep_original_audio" in payload:
                self._set_setting_value(
                    "keep_original_audio", bool(payload["keep_original_audio"])
                )
            if "keep_original_subs" in payload:
                self._set_setting_value(
                    "keep_original_subs", bool(payload["keep_original_subs"])
                )
            if "attach_fonts" in payload:
                self._set_setting_value("attach_fonts", bool(payload["attach_fonts"]))
            if "drop_compat_audio" in payload:
                self._set_setting_value(
                    "drop_compat_audio", bool(payload["drop_compat_audio"])
                )

            if "makemkv_key" in payload:
                raw_mk = str(payload["makemkv_key"] or "").strip()
                if raw_mk:
                    resolved_key, key_kind = validate_direct_makemkv_key(raw_mk)
                    settings_conf, _ = ensure_makemkv_defaults(
                        self._config_store.path.parent
                    )
                    set_makemkv_key(resolved_key, settings_conf)
                    self._settings.makemkv_key = resolved_key
                    self._settings.makemkv_key_source = key_kind
            if bool(payload.get("clear_password")):
                self._settings.password_hash = ""
                self._settings.auth_setup_done = True
            elif "password" in payload:
                raw_pw = str(payload["password"] or "")
                if raw_pw.strip():
                    self._settings.password_hash = hash_password(raw_pw)
                    self._settings.auth_setup_done = True

            saved = self._config_store.save_settings(self._settings)
            self._settings = saved
            for key, val in self._extra_settings.items():
                if hasattr(self._settings, key):
                    setattr(self._settings, key, val)
            if _is_container_mode():
                self._settings.input_dir = self.get_input_dir()
                self._settings.output_dir = self.get_output_dir()

            self._sync_settings_to_core()
            self._tool_status = self._detect_tools_internal()
            if self._inventory.videos:
                self._rebuild_all_plans()
            return self.get_state(authenticated=True)

    def _sync_settings_to_core(self) -> None:
        update_fn = getattr(self._mux_core, "update_settings", None)
        if callable(update_fn):
            update_fn(self._settings)
        self._queue.set_concurrency(self._settings.concurrency)
        self._queue.set_duplicate_policy(self._settings.duplicate_policy)

    def get_queue(self) -> list[dict[str, Any]]:
        return [self._serialize_job(job) for job in self._queue.list_jobs()]

    def get_state(self, *, authenticated: bool | None = None) -> dict[str, Any]:
        with self._lock:
            sub_assets = {s.id: s for s in self._inventory.subtitles}
            videos_summary = [
                {
                    "id": v.id,
                    "filename": v.filename,
                    "clean_title": v.clean_title,
                    "source_type": getattr(v, "source_type", "file") or "file",
                    "project_name": getattr(v, "project_name", "") or v.clean_title,
                    "playlist_name": getattr(v, "playlist_name", "") or "",
                }
                for v in self._inventory.videos
            ]
            settings_dict = asdict(self._settings)
            settings_dict.pop("password_hash", None)
            settings_dict.pop("makemkv_key", None)
            settings_dict.pop("makemkv_key_source", None)
            settings_dict["input_dir"] = self.get_input_dir()
            settings_dict["output_dir"] = self.get_output_dir()
            for key, default in (
                ("default_priority_key", DEFAULT_PRIORITY_KEY),
                ("keep_original_audio", True),
                ("keep_original_subs", True),
                ("attach_fonts", False),
                ("drop_compat_audio", False),
            ):
                settings_dict[key] = self._setting_value(key, default)

            eff_key = self._effective_makemkv_key()
            eff_source = (
                self._settings.makemkv_key_source
                if self._settings.makemkv_key.strip()
                else ""
            )
            return {
                "imported_paths": list(self._imported_paths),
                "fixed_dirs": _is_container_mode(),
                "media_sources": self.list_media_sources(),
                "tools": self._serialize_tool_status(self._tool_status),
                "settings": settings_dict,
                "auth": self._auth.get_status(
                    self._settings, authenticated=authenticated
                ),
                "makemkv_key_configured": bool(eff_key),
                "makemkv_key_kind": classify_makemkv_key(eff_key, source=eff_source),
                "priority_keys": list(DEFAULT_PRIORITY_PRESETS.keys()),
                "language_labels": list(LANGUAGE_LABELS),
                "mkv_languages": [
                    {"code": code, "label": label}
                    for code, label in MKV_LANGUAGE_CATALOG
                ],
                "videos": videos_summary,
                "groups": [self._serialize_group(g) for g in self._report.groups],
                "pending_subtitles": [
                    self._serialize_binding(b, sub_assets.get(b.subtitle_id))
                    for b in self._pending_subtitles
                ],
                "plans_by_video": {
                    vid: self._serialize_plan(plan)
                    for vid, plan in self._plans_by_video.items()
                },
                "overrides_by_video": {
                    vid: self._serialize_override(ov)
                    for vid, ov in self._overrides_by_video.items()
                },
                "queue": self.get_queue(),
            }

    @staticmethod
    def _serialize_tool_status(status: ToolStatus) -> dict[str, Any]:
        return {
            "mkvmerge_available": status.mkvmerge_available,
            "mkvmerge_path": status.mkvmerge_path,
            "ffmpeg_available": status.ffmpeg_available,
            "ffmpeg_path": status.ffmpeg_path,
            "udfread_available": bool(getattr(status, "udfread_available", False)),
            "makemkvcon_available": bool(getattr(status, "makemkvcon_available", False)),
            "desktop_open_supported": is_desktop_open_supported(),
            "status_text": "就绪" if status.mkvmerge_available else "缺少 mkvmerge",
        }

    @staticmethod
    def _serialize_playlists(video: VideoAsset) -> list[dict[str, Any]]:
        playlists = getattr(video, "playlists", None) or []
        return [
            {
                "playlist_name": pl.playlist_name,
                "duration_seconds": float(getattr(pl, "duration_seconds", 0.0) or 0.0),
                "size_bytes": int(getattr(pl, "size_bytes", 0) or 0),
                "chapter_count": int(getattr(pl, "chapter_count", 0) or 0),
                "is_main_feature": bool(getattr(pl, "is_main_feature", False)),
            }
            for pl in playlists
        ]

    def _video_media_meta(self, video: VideoAsset) -> dict[str, Any]:
        probe = self._probes.get(video.id)
        source_type = getattr(video, "source_type", "file") or "file"
        project_name = (
            getattr(video, "project_name", "")
            or video.clean_title
            or Path(video.filename).stem
        )
        playlist_name = getattr(video, "playlist_name", "") or ""
        duration_ms = probe.duration_ms if probe is not None else None
        duration_seconds = float(getattr(video, "duration_seconds", 0.0) or 0.0)
        if duration_seconds <= 0.0 and duration_ms:
            duration_seconds = duration_ms / 1000.0
        size_bytes = int(getattr(video, "size_bytes", 0) or 0)
        if size_bytes <= 0 and source_type == "file":
            try:
                size_bytes = os.path.getsize(video.path)
            except OSError:
                size_bytes = 0
        chapter_count = int(getattr(video, "chapter_count", 0) or 0)
        resolution = (probe.resolution if probe is not None else "") or ""
        video_codec = (probe.video_codec if probe is not None else "") or ""
        if not video_codec and probe is not None:
            v_track = next(
                (t for t in probe.tracks if t.track_type == "video"), None
            )
            if v_track is not None:
                video_codec = v_track.codec_label or v_track.codec or ""
        hdr_type = (probe.hdr_type if probe is not None else "") or ""
        container = (probe.container if probe is not None else "") or ""
        return {
            "source_type": source_type,
            "project_name": project_name,
            "playlist_name": playlist_name,
            "duration_seconds": duration_seconds,
            "duration_ms": duration_ms,
            "size_bytes": size_bytes,
            "chapter_count": chapter_count,
            "resolution": resolution,
            "video_codec": video_codec,
            "hdr_type": hdr_type,
            "container": container,
            "playlists": self._serialize_playlists(video),
        }

    def _serialize_group(self, group: EpisodeMatchGroup) -> dict[str, Any]:
        videos_out: list[dict[str, Any]] = []
        for v in group.videos:
            meta = self._video_media_meta(v)
            videos_out.append(
                {
                    "id": v.id,
                    "filename": v.filename,
                    "path": v.path,
                    "clean_title": v.clean_title,
                    "episode": v.episode_key.episode,
                    "kind": v.episode_key.kind,
                    **meta,
                    "bindings": [
                        self._serialize_binding(b)
                        for b in group.bindings_by_video.get(v.id, [])
                    ],
                }
            )
        return {
            "group_key": group.group_key,
            "group_name": group.group_name,
            "matched_count": group.matched_count,
            "total_videos": group.total_videos,
            "ambiguous_count": group.ambiguous_count,
            "videos": videos_out,
        }

    @staticmethod
    def _serialize_binding(
        binding: SubtitleBinding, sub_asset: Any | None = None
    ) -> dict[str, Any]:
        lang_tag = normalize_mkv_language_tag(
            binding.analysis.iso639_2, binding.analysis.bcp47
        )
        return {
            "subtitle_id": binding.subtitle_id,
            "video_id": binding.video_id,
            "status": binding.status,
            "score": binding.score,
            "recommended_enabled": binding.recommended_enabled,
            "filename": (
                sub_asset.filename
                if sub_asset is not None
                else os.path.basename(binding.analysis.path)
            ),
            "path": binding.analysis.path,
            "language_label": binding.analysis.language_label,
            "language_tag": lang_tag,
            "language_display": format_mkv_language_display(lang_tag),
            "candidates": [
                {"video_id": c.video_id, "score": c.score}
                for c in binding.candidates
            ],
        }

    @staticmethod
    def _serialize_track(track: PlannedTrack) -> dict[str, Any]:
        lang_tag = normalize_mkv_language_tag(track.iso639_2, track.bcp47)
        return {
            "track_key": track.track_key,
            "source": track.source,
            "track_type": track.track_type,
            "source_path": track.source_path,
            "filename": os.path.basename(track.source_path),
            "source_track_id": track.source_track_id,
            "enabled": track.enabled,
            "language_label": track.language_label,
            "language_tag": lang_tag,
            "language_display": format_mkv_language_display(lang_tag),
            "track_name": track.track_name,
            "is_default": track.is_default,
            "is_forced": track.is_forced,
            "disabled_reason": track.disabled_reason,
            "codec_label": track.codec_label,
        }

    def _serialize_plan(self, plan: EpisodePlan) -> dict[str, Any]:
        meta = self._video_media_meta(plan.video)
        display_title = (
            meta["project_name"]
            if meta["source_type"] in ("bdmv", "iso")
            else plan.video.filename
        )
        return {
            "video_id": plan.video.id,
            "video_filename": plan.video.filename,
            "display_title": display_title,
            **meta,
            "output_dir": plan.output_dir,
            "output_filename": plan.output_filename,
            "output_path": plan.output_path,
            "duplicate_conflict": plan.duplicate_conflict,
            "tracks": [self._serialize_track(t) for t in plan.tracks],
            "attached_fonts": list(plan.attached_fonts),
            "missing_fonts": list(plan.missing_fonts),
        }

    @staticmethod
    def _serialize_override(override: EpisodeOverride) -> dict[str, Any]:
        return {
            "video_id": override.video_id,
            "output_name": override.output_name,
            "playlist_name": getattr(override, "playlist_name", None),
            "keep_original_audio": override.keep_original_audio,
            "keep_original_subs": override.keep_original_subs,
            "attach_fonts": override.attach_fonts,
            "track_order": list(override.track_order),
        }

    @staticmethod
    def _serialize_job(job: MuxJob) -> dict[str, Any]:
        out_filename = job.plan.output_filename or (
            os.path.basename(job.output_path) if job.output_path else ""
        )
        out_stem = (
            out_filename[:-4]
            if out_filename.lower().endswith(".mkv")
            else out_filename
        )
        video = job.plan.video
        project_name = getattr(video, "project_name", "") or ""
        playlist_name = getattr(video, "playlist_name", "") or ""
        source_type = getattr(video, "source_type", "file") or "file"

        raw_title = (job.title or "").strip()
        if raw_title.lower().endswith(".mkv"):
            raw_title = raw_title[:-4]

        if (
            not raw_title
            or raw_title.lower().endswith(".mpls")
            or re.fullmatch(r"\d{5}", raw_title)
        ):
            clean_title = (
                out_stem
                if out_stem and not re.fullmatch(r"\d{5}", out_stem)
                else (project_name or video.clean_title or out_stem or video.filename)
            )
        else:
            clean_title = raw_title

        return {
            "job_id": job.job_id,
            "group_key": job.group_key,
            "video_id": job.video_id,
            "title": clean_title,
            "output_filename": out_filename,
            "playlist_name": playlist_name,
            "source_type": source_type,
            "status": job.status,
            "progress": job.progress,
            "output_path": job.output_path or job.plan.output_path,
            "error_message": job.error_message,
        }

    def shutdown(self) -> None:
        self._queue.stop(cancel_running=True, wait=False)
