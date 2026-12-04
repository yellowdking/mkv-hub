"""Application state, serialization, and orchestration for mkv-hub UI."""

from __future__ import annotations

import copy
import os
import re
import shutil
import sys
import threading
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from mkv_hub.contracts import (
    DEFAULT_PRIORITY_KEY,
    DEFAULT_PRIORITY_PRESETS,
    LANGUAGE_LABELS,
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
)
from mkv_hub.mux_core import (
    ConfigStore,
    FakeMuxBackend,
    MkvmergeBackend,
    MuxCore,
    MuxQueueManager,
    classify_makemkv_key,
    default_input_dir,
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

DEFAULT_PRESET_ID = "default"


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


def _valid_priority_key(value: Any) -> str:
    if isinstance(value, str) and value in DEFAULT_PRIORITY_PRESETS:
        return value
    return DEFAULT_PRIORITY_KEY


def is_desktop_open_supported() -> bool:
    """Return False in containers or headless Linux environments without GUI/xdg-open."""
    if os.environ.get("MKV_HUB_CONTAINER", "").strip() == "1":
        return False
    if sys.platform.startswith("linux"):
        has_display = bool(
            os.environ.get("DISPLAY", "").strip()
            or os.environ.get("WAYLAND_DISPLAY", "").strip()
        )
        if not has_display and shutil.which("xdg-open") is None:
            return False
    return True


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
        self._presets = self._config_store.list_presets()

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

        self._active_preset_id = self._pick_initial_preset_id()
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

    @property
    def auth(self) -> AuthManager:
        return self._auth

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
            return (self._settings.input_dir or "").strip() or default_input_dir()

    def _makemkv_settings_conf_path(self) -> Path:
        return self._config_store.path.parent / "settings.conf"

    def _effective_makemkv_key(self) -> str:
        return self._settings.makemkv_key.strip() or read_makemkv_key(
            self._makemkv_settings_conf_path()
        )

    def _pick_initial_preset_id(self) -> str:
        ids = {p.id for p in self._presets}
        if self._settings.default_preset_id in ids:
            return self._settings.default_preset_id
        return self._presets[0].id

    def _detect_tools_internal(self) -> ToolStatus:
        try:
            return self._backend.detect_tools(self._settings)
        except TypeError:
            return self._mux_core.detect_tools()

    def detect_tools(self) -> dict[str, Any]:
        with self._lock:
            self._tool_status = self._detect_tools_internal()
            return self._serialize_tool_status(self._tool_status)

    def get_active_preset(self) -> MuxPreset:
        for preset in self._presets:
            if preset.id == self._active_preset_id:
                return preset
        return self._presets[0]

    def _effective_preset(self) -> MuxPreset:
        base = copy.deepcopy(self.get_active_preset())
        if not base.output_dir and self._settings.output_dir:
            base.output_dir = self._settings.output_dir
        base.duplicate_policy = self._settings.duplicate_policy
        return base

    def import_paths(self, raw_paths: list[str]) -> dict[str, Any]:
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
            for p in existing:
                if p not in self._imported_paths:
                    self._imported_paths.append(p)
            self._rebuild_match_and_plans()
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

    def _rebuild_match_and_plans(self) -> None:
        self._inventory = self._sub_engine.scan_sources(list(self._imported_paths))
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

    def _rebuild_all_plans(self) -> None:
        preset = self._effective_preset()
        new_plans: dict[str, EpisodePlan] = {}
        for video in self._inventory.videos:
            probe = self._probes.get(video.id)
            if probe is None:
                probe = self._mux_core.probe_video(video.path)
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
        if probe is None:
            probe = self._mux_core.probe_video(video.path)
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
            if not any(v.id == video_id for v in self._inventory.videos):
                raise KeyError("未找到视频")
            override = self._overrides_by_video.setdefault(
                video_id, EpisodeOverride(video_id=video_id)
            )

            if "output_name" in payload:
                val = payload["output_name"]
                override.output_name = (
                    str(val).strip()
                    if val is not None and str(val).strip()
                    else None
                )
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
                if "language_label" in track_patch:
                    lang = track_patch["language_label"]
                    if lang is not None and lang not in LANGUAGE_LABELS:
                        raise ValueError("无效语言")
                    t_ov.language_label = lang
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
                probe = self._mux_core.probe_video(video.path)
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
                if bd_track.language_label in LANGUAGE_LABELS and (
                    bd_track.language_label != "未知"
                    or emb_track.language_label == "未知"
                ):
                    t_ov.language_label = bd_track.language_label
                if bd_track.track_name:
                    t_ov.track_name = bd_track.track_name

            emb_subs = [t for t in probe.tracks if t.track_type == "subtitle"]
            for bd_track, emb_track in zip(parsed.subtitle_tracks, emb_subs):
                key = f"emb:subtitle:{emb_track.track_id}"
                t_ov = override.track_overrides.setdefault(key, TrackOverride())
                if bd_track.language_label in LANGUAGE_LABELS and (
                    bd_track.language_label != "未知"
                    or emb_track.language_label == "未知"
                ):
                    t_ov.language_label = bd_track.language_label
                if bd_track.track_name:
                    t_ov.track_name = bd_track.track_name

            if parsed.disc_title and override.output_name is None:
                clean_title = re.sub(r'[\\/:*?"<>|\r\n]+', " ", parsed.disc_title)
                clean_title = re.sub(r"\s{2,}", " ", clean_title).strip(" .")
                if clean_title:
                    override.output_name = clean_title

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
            if not any(v.id == video_id for v in self._inventory.videos):
                raise KeyError("未找到视频")
            self._overrides_by_video.pop(video_id, None)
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
                    if t_ov.language_label is None and (
                        old_track is not None
                        and old_track.language_label != track.language_label
                    ):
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

    def select_preset(self, preset_id: str) -> dict[str, Any]:
        with self._lock:
            preset = next((p for p in self._presets if p.id == preset_id), None)
            if preset is None:
                raise KeyError("未找到预设")
            self._active_preset_id = preset.id
            self._settings.default_preset_id = preset.id
            self._settings.duplicate_policy = preset.duplicate_policy
            if preset.output_dir:
                self._settings.output_dir = preset.output_dir
            self._settings = self._config_store.save_settings(self._settings)
            self._sync_settings_to_core()
            if self._inventory.videos:
                self._rebuild_all_plans()
            return self.get_state()

    def save_preset(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            name = str(payload.get("name", "")).strip()
            if not name:
                raise ValueError("请输入预设名称")
            preset_id = str(payload.get("id", "")).strip() or uuid.uuid4().hex[:8]
            preset = MuxPreset(
                id=preset_id,
                name=name,
                keep_original_audio=bool(payload.get("keep_original_audio", True)),
                keep_original_subs=bool(payload.get("keep_original_subs", False)),
                attach_fonts=bool(payload.get("attach_fonts", True)),
                default_priority_key=_valid_priority_key(
                    payload.get("default_priority_key", DEFAULT_PRIORITY_KEY)
                ),
                duplicate_policy=_valid_duplicate_policy(
                    payload.get("duplicate_policy", "rename")
                ),
                output_dir=str(payload.get("output_dir", "")).strip(),
                filename_template=str(payload.get("filename_template", "{name}")).strip()
                or "{name}",
                drop_compat_audio=bool(payload.get("drop_compat_audio", True)),
            )
            self._config_store.save_preset(preset)
            self._presets = self._config_store.list_presets()
            if preset_id == self._active_preset_id and self._inventory.videos:
                self._rebuild_all_plans()
            return self.get_state()

    def delete_preset(self, preset_id: str) -> dict[str, Any]:
        with self._lock:
            if preset_id == DEFAULT_PRESET_ID:
                raise ValueError("默认预设不可删除")
            deleted = self._config_store.delete_preset(preset_id)
            if not deleted:
                raise KeyError("未找到预设")
            self._presets = self._config_store.list_presets()
            self._settings = self._config_store.get_settings()
            if self._active_preset_id == preset_id:
                self._active_preset_id = self._presets[0].id
                self._settings.default_preset_id = self._active_preset_id
                self._settings = self._config_store.save_settings(self._settings)
            if self._inventory.videos:
                self._rebuild_all_plans()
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
            if "output_dir" in payload:
                self._settings.output_dir = str(payload["output_dir"] or "").strip()
            if "input_dir" in payload:
                self._settings.input_dir = str(payload["input_dir"] or "").strip()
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
            if "default_preset_id" in payload:
                pid = str(payload["default_preset_id"] or "")
                if any(p.id == pid for p in self._presets):
                    self._settings.default_preset_id = pid

            self._settings = self._config_store.save_settings(self._settings)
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
                {"id": v.id, "filename": v.filename, "clean_title": v.clean_title}
                for v in self._inventory.videos
            ]
            settings_dict = asdict(self._settings)
            settings_dict.pop("password_hash", None)
            settings_dict.pop("makemkv_key", None)
            settings_dict.pop("makemkv_key_source", None)
            eff_key = self._effective_makemkv_key()
            eff_source = (
                self._settings.makemkv_key_source
                if self._settings.makemkv_key.strip()
                else ""
            )
            return {
                "imported_paths": list(self._imported_paths),
                "tools": self._serialize_tool_status(self._tool_status),
                "settings": settings_dict,
                "auth": self._auth.get_status(
                    self._settings, authenticated=authenticated
                ),
                "makemkv_key_configured": bool(eff_key),
                "makemkv_key_kind": classify_makemkv_key(eff_key, source=eff_source),
                "presets": [asdict(p) for p in self._presets],
                "active_preset_id": self._active_preset_id,
                "priority_keys": list(DEFAULT_PRIORITY_PRESETS.keys()),
                "language_labels": list(LANGUAGE_LABELS),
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
            "desktop_open_supported": is_desktop_open_supported(),
            "status_text": "已就绪" if status.mkvmerge_available else "缺少 mkvmerge",
        }

    def _serialize_group(self, group: EpisodeMatchGroup) -> dict[str, Any]:
        return {
            "group_key": group.group_key,
            "group_name": group.group_name,
            "matched_count": group.matched_count,
            "total_videos": group.total_videos,
            "ambiguous_count": group.ambiguous_count,
            "videos": [
                {
                    "id": v.id,
                    "filename": v.filename,
                    "path": v.path,
                    "clean_title": v.clean_title,
                    "episode": v.episode_key.episode,
                    "kind": v.episode_key.kind,
                    "bindings": [
                        self._serialize_binding(b)
                        for b in group.bindings_by_video.get(v.id, [])
                    ],
                }
                for v in group.videos
            ],
        }

    @staticmethod
    def _serialize_binding(
        binding: SubtitleBinding, sub_asset: Any | None = None
    ) -> dict[str, Any]:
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
            "candidates": [
                {"video_id": c.video_id, "score": c.score}
                for c in binding.candidates
            ],
        }

    @staticmethod
    def _serialize_track(track: PlannedTrack) -> dict[str, Any]:
        return {
            "track_key": track.track_key,
            "source": track.source,
            "track_type": track.track_type,
            "source_path": track.source_path,
            "filename": os.path.basename(track.source_path),
            "source_track_id": track.source_track_id,
            "enabled": track.enabled,
            "language_label": track.language_label,
            "track_name": track.track_name,
            "is_default": track.is_default,
            "is_forced": track.is_forced,
            "disabled_reason": track.disabled_reason,
            "codec_label": track.codec_label,
        }

    def _serialize_plan(self, plan: EpisodePlan) -> dict[str, Any]:
        return {
            "video_id": plan.video.id,
            "video_filename": plan.video.filename,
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
            "keep_original_audio": override.keep_original_audio,
            "keep_original_subs": override.keep_original_subs,
            "attach_fonts": override.attach_fonts,
            "track_order": list(override.track_order),
        }

    @staticmethod
    def _serialize_job(job: MuxJob) -> dict[str, Any]:
        return {
            "job_id": job.job_id,
            "group_key": job.group_key,
            "video_id": job.video_id,
            "title": job.title,
            "status": job.status,
            "progress": job.progress,
            "output_path": job.output_path,
            "error_message": job.error_message,
        }

    def shutdown(self) -> None:
        self._queue.stop(cancel_running=True, wait=False)
