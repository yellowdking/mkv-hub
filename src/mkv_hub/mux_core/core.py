"""MuxCore planning, default-track resolution, and group policy synchronization."""

from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Callable

from mkv_hub.contracts import (
    DEFAULT_PRIORITY_KEY,
    DEFAULT_PRIORITY_PRESETS,
    LANGUAGE_MAPPINGS,
    SUBTITLE_FORMAT_PRIORITY,
    VIDEO_EXTENSIONS,
    AppSettings,
    DuplicatePolicy,
    EmbeddedTrack,
    EpisodeOverride,
    EpisodePlan,
    MediaProbeResult,
    MuxBackend,
    MuxPreset,
    MuxResult,
    PlannedTrack,
    ScanInventory,
    SubtitleAsset,
    SubtitleBinding,
    SubtitleEnginePort,
    ToolStatus,
    TrackOverride,
    VideoAsset,
    mkv_tag_to_iso639_2,
    normalize_mkv_language_tag,
)
from mkv_hub.mux_core.backend import (
    MkvmergeBackend,
    build_mkvmerge_command,
    map_language_label,
    normalize_audio_codec_label,
)
from mkv_hub.mux_core.config import ConfigStore, default_output_dir

_UTF8_EQUIVALENTS: frozenset[str] = frozenset(
    {"utf-8", "utf8", "utf_8", "utf-8-sig", "utf_8_sig", "ascii", "us-ascii"}
)
_ASS_EXTENSIONS: frozenset[str] = frozenset({".ass", ".ssa"})
_BINARY_SUB_EXTENSIONS: frozenset[str] = frozenset({".sup", ".idx"})


def _same_path(left: str, right: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(left)) == os.path.normcase(
            os.path.abspath(right)
        )
    except OSError:
        return left == right


def _is_utf8_encoding(encoding: str | None) -> bool:
    if not encoding:
        return True
    return encoding.strip().lower() in _UTF8_EQUIVALENTS


def _resolve_language_codes(
    language_label: str,
    fallback_bcp47: str = "und",
    fallback_iso: str = "und",
) -> tuple[str, str]:
    if language_label in LANGUAGE_MAPPINGS:
        if language_label == "未知" and fallback_bcp47 not in ("", "und"):
            return fallback_bcp47, fallback_iso or fallback_bcp47
        if language_label == "双语":
            fb_low = (fallback_bcp47 or "").strip().lower().replace("_", "-")
            if fb_low == "zh-hant" or fb_low.startswith("zh-hant-"):
                return ("zh-Hant", "chi")
            if fb_low == "zh-hans" or fb_low.startswith("zh-hans-"):
                return ("zh-Hans", "chi")
        return LANGUAGE_MAPPINGS[language_label]
    return fallback_bcp47 or "und", fallback_iso or "und"


def _primary_audio_codec_label(
    tracks: list[PlannedTrack] | None,
    probe: MediaProbeResult | None,
) -> str:
    if tracks:
        audio_tracks = [t for t in tracks if t.track_type == "audio" and t.enabled]
        if audio_tracks:
            default_audio = next((t for t in audio_tracks if t.is_default), None)
            chosen = default_audio or audio_tracks[0]
            if chosen.codec_label:
                return chosen.codec_label
    if probe is not None:
        emb_audio = [t for t in probe.tracks if t.track_type == "audio"]
        if emb_audio:
            default_emb = next((t for t in emb_audio if t.is_default), None)
            chosen_emb = default_emb or emb_audio[0]
            return chosen_emb.codec_label or normalize_audio_codec_label(
                chosen_emb.codec, chosen_emb.channels, chosen_emb.channel_layout
            )
    return ""


def _format_output_filename(
    video: VideoAsset,
    preset: MuxPreset,
    override: EpisodeOverride | None,
    probe: MediaProbeResult | None = None,
    tracks: list[PlannedTrack] | None = None,
) -> str:
    if override and override.output_name:
        name = Path(override.output_name.strip()).name
    else:
        template = (preset.filename_template or "{name}").strip() or "{name}"
        raw_filename = video.filename.strip()
        p_name = Path(raw_filename)
        if video.source_type not in ("bdmv", "iso") and p_name.suffix.lower() in VIDEO_EXTENSIONS:
            stem = p_name.stem
        else:
            stem = raw_filename
        season_str = (
            f"{video.episode_key.season:02d}"
            if video.episode_key.season is not None
            else ""
        )
        acodec = _primary_audio_codec_label(tracks, probe)
        group_token = (
            (video.project_name or stem)
            if video.group_key.startswith(("bdmv::", "iso::"))
            else (video.group_key or "")
        )
        replacements = {
            "{name}": stem,
            "{title}": video.clean_title or stem,
            "{group}": group_token,
            "{episode}": video.episode_key.episode or "",
            "{season}": season_str,
            "{resolution}": probe.resolution if probe else "",
            "{vcodec}": probe.video_codec if probe else "",
            "{hdr}": probe.hdr_type if probe else "",
            "{acodec}": acodec,
        }
        name = template
        for token, value in replacements.items():
            name = name.replace(token, value)
        name = re.sub(r"\.{2,}", ".", name)
        name = re.sub(r" {2,}", " ", name)
        name = re.sub(r"\s+\.", ".", name)
        name = name.strip(" .")
        name = Path(name or stem).name

    if not name.lower().endswith(".mkv"):
        name = f"{name}.mkv"
    return name


def _strip_bdmv_ancestors(path_obj: Path) -> Path:
    parts = path_obj.parts
    for idx, part in enumerate(parts):
        if part.casefold() == "bdmv":
            if idx > 0:
                disc_dir = Path(*parts[:idx])
                return disc_dir.parent if disc_dir.parent != disc_dir else disc_dir
            return path_obj.parent if path_obj.parent != path_obj else path_obj
    return path_obj


def _resolve_output_dir(
    video: VideoAsset,
    preset: MuxPreset,
    settings: AppSettings,
) -> str:
    explicit = (
        preset.output_dir.strip()
        or settings.output_dir.strip()
        or default_output_dir()
    )
    if explicit:
        return explicit

    v_path = Path(video.path)
    if video.source_type == "iso":
        if video.dir_path:
            return video.dir_path
        if video.disc_root:
            disc_parent = Path(video.disc_root).parent
            return str(disc_parent)
        return str(v_path.parent)

    path_parts_low = [p.casefold() for p in v_path.parts]
    dir_parts_low = (
        [p.casefold() for p in Path(video.dir_path).parts] if video.dir_path else []
    )
    if (
        video.source_type == "bdmv"
        or "bdmv" in path_parts_low
        or "bdmv" in dir_parts_low
    ):
        if video.disc_root:
            disc_path = Path(video.disc_root)
            if any(p.casefold() == "bdmv" for p in disc_path.parts):
                return str(_strip_bdmv_ancestors(disc_path))
            parent = disc_path.parent
            return str(parent if str(parent) and parent != disc_path else disc_path)
        if "bdmv" in path_parts_low:
            return str(_strip_bdmv_ancestors(v_path))
        if video.dir_path and "bdmv" in dir_parts_low:
            return str(_strip_bdmv_ancestors(Path(video.dir_path)))
        if video.dir_path:
            p_dir = Path(video.dir_path)
            return str(p_dir.parent if p_dir.parent != p_dir else p_dir)

    return video.dir_path or str(v_path.parent)


def _embedded_track_key(emb: EmbeddedTrack) -> str:
    return f"emb:{emb.track_type}:{emb.track_id}"


def _external_track_key(binding: SubtitleBinding) -> str:
    return f"ext:{binding.subtitle_id}"


def _resolve_fonts_fallback(
    retained_bindings: list[SubtitleBinding],
    inventory: ScanInventory,
) -> tuple[list[str], list[str]]:
    family_to_paths: dict[str, list[str]] = {}
    for font in inventory.fonts:
        for fam in font.family_names:
            key = fam.strip().lower()
            if key:
                family_to_paths.setdefault(key, []).append(font.path)

    attached: list[str] = []
    missing: list[str] = []
    seen_attached: set[str] = set()
    seen_missing: set[str] = set()

    for binding in retained_bindings:
        for font_name in binding.analysis.referenced_fonts:
            normalized = font_name.strip().lstrip("@")
            if not normalized:
                continue
            matched_paths = family_to_paths.get(normalized.lower())
            if matched_paths:
                for p in matched_paths:
                    if p not in seen_attached:
                        seen_attached.add(p)
                        attached.append(p)
            else:
                if normalized.lower() not in seen_missing:
                    seen_missing.add(normalized.lower())
                    missing.append(normalized)

    return attached, missing


def _normalize_primary_track_flags(
    tracks: list[PlannedTrack],
    track_type: str,
    track_overrides: dict[str, TrackOverride],
) -> None:
    """Enforce single-default invariant (and fallback default on stream #1) for video/audio."""
    typed_tracks = [t for t in tracks if t.track_type == track_type]
    for track in typed_tracks:
        if not track.enabled:
            track.is_default = False

    enabled_typed = [t for t in typed_tracks if t.enabled]
    if not enabled_typed:
        return

    explicit_defaults = [
        t
        for t in enabled_typed
        if (ovr := track_overrides.get(t.track_key)) is not None
        and ovr.is_default is True
    ]
    if explicit_defaults:
        winner_key = explicit_defaults[0].track_key
        for t in enabled_typed:
            t.is_default = t.track_key == winner_key
        return

    unblocked = [
        t
        for t in enabled_typed
        if not (
            (ovr := track_overrides.get(t.track_key)) is not None
            and ovr.is_default is False
        )
    ]
    unblocked_keys = {t.track_key for t in unblocked}
    for t in enabled_typed:
        if t.track_key not in unblocked_keys:
            t.is_default = False
    if not unblocked:
        return

    existing_defaults = [t for t in unblocked if t.is_default]
    winner_key = (
        existing_defaults[0].track_key
        if existing_defaults
        else unblocked[0].track_key
    )
    for t in unblocked:
        t.is_default = t.track_key == winner_key


def _normalize_subtitle_flags(
    tracks: list[PlannedTrack],
    default_priority_key: str,
    effects_keys: set[str],
    track_overrides: dict[str, TrackOverride],
    binding_scores: dict[str, float],
) -> None:
    """Enforce single-default and effects-forced invariants across subtitle tracks."""
    sub_tracks = [t for t in tracks if t.track_type == "subtitle"]
    for track in sub_tracks:
        if not track.enabled:
            track.is_default = False

    enabled_subs = [t for t in sub_tracks if t.enabled]
    if not enabled_subs:
        return

    # 1. Explicit user override is_default=True wins (converged to <= 1).
    explicit_defaults = [
        t
        for t in enabled_subs
        if (ovr := track_overrides.get(t.track_key)) is not None
        and ovr.is_default is True
    ]
    if explicit_defaults:
        ext_explicit = [t for t in explicit_defaults if t.source == "external"]
        winner = ext_explicit[0] if ext_explicit else explicit_defaults[0]
        for t in enabled_subs:
            t.is_default = t.track_key == winner.track_key
        return

    def _is_effects(t: PlannedTrack) -> bool:
        return t.language_label == "特效" or t.track_key in effects_keys

    def _default_not_blocked(t: PlannedTrack) -> bool:
        ovr = track_overrides.get(t.track_key)
        return not (ovr is not None and ovr.is_default is False)

    # 2. Single enabled effects-only subtitle in the episode -> Forced=True, Default=True.
    if len(enabled_subs) == 1 and _is_effects(enabled_subs[0]):
        only = enabled_subs[0]
        ovr = track_overrides.get(only.track_key)
        if ovr is None or ovr.is_forced is None:
            only.is_forced = True
        only.is_default = _default_not_blocked(only)
        return

    enabled_ext = [t for t in enabled_subs if t.source == "external"]
    enabled_emb = [t for t in enabled_subs if t.source == "embedded"]

    priority_order = DEFAULT_PRIORITY_PRESETS.get(
        default_priority_key,
        DEFAULT_PRIORITY_PRESETS[DEFAULT_PRIORITY_KEY],
    )

    if not priority_order:
        candidates = [
            t
            for t in enabled_subs
            if not _is_effects(t) and _default_not_blocked(t)
        ]
        if candidates:
            existing_def = [t for t in candidates if t.is_default]
            winner = existing_def[0] if existing_def else candidates[0]
            for t in enabled_subs:
                t.is_default = t.track_key == winner.track_key
        else:
            for t in enabled_subs:
                t.is_default = False
        return

    def _emb_rank(idx_track: tuple[int, PlannedTrack]) -> tuple[int, int, int]:
        idx, track = idx_track
        lang_rank = (
            priority_order.index(track.language_label)
            if track.language_label in priority_order
            else len(priority_order)
        )
        return (lang_rank, 0 if track.is_default else 1, idx)

    if enabled_ext:
        non_effects_ext = [
            t
            for t in enabled_ext
            if not _is_effects(t) and _default_not_blocked(t)
        ]
        if non_effects_ext:

            def _rank(idx_track: tuple[int, PlannedTrack]) -> tuple[int, int, float, int]:
                idx, track = idx_track
                lang_rank = (
                    priority_order.index(track.language_label)
                    if track.language_label in priority_order
                    else len(priority_order)
                )
                ext = Path(track.source_path).suffix.lower()
                fmt_rank = (
                    SUBTITLE_FORMAT_PRIORITY.index(ext)
                    if ext in SUBTITLE_FORMAT_PRIORITY
                    else len(SUBTITLE_FORMAT_PRIORITY)
                )
                score = binding_scores.get(track.track_key, 0.0)
                return (lang_rank, fmt_rank, -score, idx)

            _, winner = min(enumerate(non_effects_ext), key=_rank)
            for t in enabled_subs:
                t.is_default = t.track_key == winner.track_key
            return

        # Only effects external tracks are enabled alongside embedded subtitles.
        for t in enabled_ext:
            t.is_default = False
        emb_dialogue = [
            t for t in enabled_emb if not _is_effects(t) and _default_not_blocked(t)
        ]
        if len(emb_dialogue) > 1:
            _, winner = min(enumerate(emb_dialogue), key=_emb_rank)
            for t in enabled_emb:
                t.is_default = t.track_key == winner.track_key
        else:
            kept_default = False
            for t in enabled_emb:
                if t in emb_dialogue and t.is_default and not kept_default:
                    kept_default = True
                else:
                    t.is_default = False
        return

    # 3. No external subtitles enabled: rank multiple embedded subs by language priority,
    #    or preserve single embedded default converged to <= 1.
    non_effects_emb = [
        t for t in enabled_emb if not _is_effects(t) and _default_not_blocked(t)
    ]
    if len(enabled_emb) > 1 and non_effects_emb:
        _, winner = min(enumerate(non_effects_emb), key=_emb_rank)
        for t in enabled_emb:
            t.is_default = t.track_key == winner.track_key
        return

    kept_default = False
    for t in enabled_emb:
        if t.is_default and _default_not_blocked(t) and not kept_default:
            kept_default = True
        else:
            t.is_default = False


class MuxCore:
    """Core remux planner and facade implementing contracts.MuxCorePort."""

    def __init__(
        self,
        backend: MuxBackend | None = None,
        settings: AppSettings | None = None,
        config_store: ConfigStore | None = None,
    ) -> None:
        self.config_store = config_store
        if settings is not None:
            self.settings = settings
        elif config_store is not None:
            self.settings = config_store.get_settings()
        else:
            self.settings = AppSettings()

        self.backend: MuxBackend = backend or MkvmergeBackend(self.settings)

    def update_settings(self, settings: AppSettings) -> None:
        self.settings = settings
        if isinstance(self.backend, MkvmergeBackend):
            self.backend.update_settings(settings)

    def detect_tools(self) -> ToolStatus:
        return self.backend.detect_tools(self.settings)

    def probe_video(self, video_path: str) -> MediaProbeResult:
        return self.backend.probe(video_path)

    def preview_command(self, plan: EpisodePlan) -> list[str]:
        status = self.detect_tools()
        mkvmerge_bin = status.mkvmerge_path or "mkvmerge"
        return build_mkvmerge_command(plan, mkvmerge_bin=mkvmerge_bin)

    def mux_plan(
        self,
        plan: EpisodePlan,
        *,
        duplicate_policy: DuplicatePolicy | None = None,
        on_progress: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> MuxResult:
        policy = duplicate_policy or self.settings.duplicate_policy
        return self.backend.mux(
            plan,
            duplicate_policy=policy,
            on_progress=on_progress,
            cancel_check=cancel_check,
        )

    def build_episode_plan(
        self,
        video: VideoAsset,
        probe: MediaProbeResult,
        bindings: list[SubtitleBinding],
        inventory: ScanInventory,
        preset: MuxPreset,
        override: EpisodeOverride | None = None,
        sub_engine: SubtitleEnginePort | None = None,
    ) -> EpisodePlan:
        keep_audio = (
            override.keep_original_audio
            if override and override.keep_original_audio is not None
            else preset.keep_original_audio
        )
        attach_fonts = (
            override.attach_fonts
            if override and override.attach_fonts is not None
            else preset.attach_fonts
        )
        track_overrides = override.track_overrides if override else {}
        sub_video_overrides = override.subtitle_video_overrides if override else {}

        sub_assets_by_id: dict[str, SubtitleAsset] = {
            sub.id: sub for sub in inventory.subtitles
        }

        if override and override.keep_original_subs is not None:
            keep_subs = override.keep_original_subs
        elif video.source_type in ("bdmv", "iso"):
            has_recommended_ext = False
            for b in bindings:
                sub_chk = sub_assets_by_id.get(b.subtitle_id)
                if sub_chk and sub_chk.companion_missing:
                    continue
                if b.subtitle_id in sub_video_overrides:
                    if sub_video_overrides[b.subtitle_id] == video.id:
                        has_recommended_ext = True
                        break
                elif (b.video_id == video.id or b.video_id is None) and b.recommended_enabled:
                    has_recommended_ext = True
                    break
            keep_subs = True if not has_recommended_ext else preset.keep_original_subs
        else:
            keep_subs = preset.keep_original_subs

        output_dir = _resolve_output_dir(video, preset, self.settings)

        tracks: list[PlannedTrack] = []
        effects_keys: set[str] = set()
        binding_scores: dict[str, float] = {}
        retained_ass_bindings: list[SubtitleBinding] = []

        # 1. Embedded tracks from source container.
        for emb in probe.tracks:
            key = _embedded_track_key(emb)
            t_ovr = track_overrides.get(key)
            emb_disabled_reason: str | None = None

            if emb.track_type == "video":
                default_enabled = True
            elif emb.track_type == "audio":
                if preset.drop_compat_audio and emb.is_compat_core:
                    default_enabled = False
                    if keep_audio:
                        emb_disabled_reason = "兼容核心"
                else:
                    default_enabled = keep_audio
            else:
                if emb.is_duplicate_sub:
                    default_enabled = False
                    if keep_subs:
                        emb_disabled_reason = "重复字幕"
                else:
                    default_enabled = keep_subs

            if t_ovr and t_ovr.enabled is not None:
                enabled = t_ovr.enabled
                emb_disabled_reason = None
            else:
                enabled = default_enabled

            if t_ovr and t_ovr.language is not None:
                bcp47 = normalize_mkv_language_tag(t_ovr.language)
                iso639_2 = mkv_tag_to_iso639_2(bcp47)
                language_label = map_language_label(iso639_2, bcp47, "")
            elif t_ovr and t_ovr.language_label is not None:
                language_label = t_ovr.language_label
                bcp47, iso639_2 = _resolve_language_codes(
                    language_label, emb.language, emb.language
                )
            else:
                bcp47 = normalize_mkv_language_tag(emb.language)
                iso639_2 = mkv_tag_to_iso639_2(bcp47)
                language_label = emb.language_label
            track_name = (
                t_ovr.track_name
                if t_ovr and t_ovr.track_name is not None
                else ""
            )
            is_default = (
                t_ovr.is_default
                if t_ovr and t_ovr.is_default is not None
                else emb.is_default
            )
            is_forced = (
                t_ovr.is_forced
                if t_ovr and t_ovr.is_forced is not None
                else emb.is_forced
            )

            if emb.track_type == "subtitle" and language_label == "特效":
                effects_keys.add(key)

            codec_label = emb.codec_label
            if not codec_label and emb.codec:
                if emb.track_type == "audio":
                    codec_label = normalize_audio_codec_label(
                        emb.codec, emb.channels, emb.channel_layout
                    )
                else:
                    codec_label = emb.codec

            tracks.append(
                PlannedTrack(
                    track_key=key,
                    source="embedded",
                    track_type=emb.track_type,
                    source_path=video.path,
                    source_track_id=emb.track_id,
                    enabled=enabled,
                    language_label=language_label,
                    bcp47=bcp47,
                    iso639_2=iso639_2,
                    track_name=track_name,
                    is_default=is_default,
                    is_forced=is_forced,
                    disabled_reason=emb_disabled_reason,
                    codec_label=codec_label,
                )
            )

        # 2. External subtitle tracks bound to this video (honoring subtitle_video_overrides).
        sub_video_overrides = override.subtitle_video_overrides if override else {}
        for binding in bindings:
            if binding.subtitle_id in sub_video_overrides:
                if sub_video_overrides[binding.subtitle_id] != video.id:
                    continue
                explicitly_assigned = True
            else:
                if binding.video_id != video.id:
                    continue
                explicitly_assigned = False

            key = _external_track_key(binding)
            t_ovr = track_overrides.get(key)
            sub_asset = sub_assets_by_id.get(binding.subtitle_id)
            source_path = sub_asset.path if sub_asset else binding.analysis.path
            ext = (sub_asset.ext if sub_asset else binding.analysis.ext).lower()

            companion_missing = bool(sub_asset and sub_asset.companion_missing)
            if companion_missing:
                enabled = False
                disabled_reason: str | None = "缺少 .sub"
            else:
                disabled_reason = None
                if t_ovr and t_ovr.enabled is not None:
                    enabled = t_ovr.enabled
                elif explicitly_assigned:
                    enabled = True
                else:
                    enabled = binding.recommended_enabled

            if t_ovr and t_ovr.language is not None:
                bcp47 = normalize_mkv_language_tag(t_ovr.language)
                iso639_2 = mkv_tag_to_iso639_2(bcp47)
                language_label = map_language_label(iso639_2, bcp47, "")
            elif t_ovr and t_ovr.language_label is not None:
                language_label = t_ovr.language_label
                bcp47, iso639_2 = _resolve_language_codes(
                    language_label,
                    binding.analysis.bcp47,
                    binding.analysis.iso639_2,
                )
            else:
                language_label = binding.analysis.language_label
                bcp47, iso639_2 = _resolve_language_codes(
                    language_label,
                    binding.analysis.bcp47,
                    binding.analysis.iso639_2,
                )
            track_name = (
                t_ovr.track_name if t_ovr and t_ovr.track_name is not None else ""
            )

            is_effects = language_label == "特效" or binding.analysis.is_effects_only
            if is_effects:
                effects_keys.add(key)

            is_forced = (
                t_ovr.is_forced
                if t_ovr and t_ovr.is_forced is not None
                else is_effects
            )
            is_default = (
                t_ovr.is_default
                if t_ovr and t_ovr.is_default is not None
                else False
            )

            if ext in _BINARY_SUB_EXTENSIONS:
                source_encoding: str | None = None
                needs_transcode = False
            else:
                enc = binding.analysis.encoding
                source_encoding = enc.encoding
                needs_transcode = bool(
                    enc.needs_transcode or not _is_utf8_encoding(enc.encoding)
                )

            binding_scores[key] = binding.score
            if enabled and ext in _ASS_EXTENSIONS:
                retained_ass_bindings.append(binding)

            tracks.append(
                PlannedTrack(
                    track_key=key,
                    source="external",
                    track_type="subtitle",
                    source_path=source_path,
                    source_track_id=None,
                    enabled=enabled,
                    language_label=language_label,
                    bcp47=bcp47,
                    iso639_2=iso639_2,
                    track_name=track_name,
                    is_default=is_default,
                    is_forced=is_forced,
                    source_encoding=source_encoding,
                    needs_transcode=needs_transcode,
                    disabled_reason=disabled_reason,
                    codec_label=ext.lstrip(".").upper(),
                )
            )

        # 3. Enforce subtitle Default / Forced exclusivity.
        _normalize_subtitle_flags(
            tracks,
            preset.default_priority_key,
            effects_keys,
            track_overrides,
            binding_scores,
        )

        # 3b. Apply explicit track_order or place default external subtitle first among externals.
        if override and override.track_order:
            order_map = {k: i for i, k in enumerate(override.track_order)}
            tracks = [
                t
                for _, t in sorted(
                    enumerate(tracks),
                    key=lambda item: (
                        0 if item[1].track_key in order_map else 1,
                        order_map.get(item[1].track_key, item[0]),
                    ),
                )
            ]
        elif preset.default_priority_key != "原样保留":
            ext_indices = [i for i, t in enumerate(tracks) if t.source == "external"]
            if len(ext_indices) > 1:
                ext_tracks = [tracks[i] for i in ext_indices]
                ext_tracks.sort(key=lambda t: 0 if t.is_default else 1)
                for idx, t in zip(ext_indices, ext_tracks):
                    tracks[idx] = t

        # 3c. Enforce primary default flag on video and audio streams (including MPLS/TS).
        _normalize_primary_track_flags(tracks, "video", track_overrides)
        _normalize_primary_track_flags(tracks, "audio", track_overrides)

        output_filename = _format_output_filename(
            video, preset, override, probe=probe, tracks=tracks
        )
        output_path = str(Path(output_dir) / output_filename)
        duplicate_conflict = Path(output_path).exists() or _same_path(
            output_path, video.disc_root or video.path
        )

        # 4. Resolve font attachments strictly for currently enabled ASS tracks.
        attached_fonts: list[str] = []
        missing_fonts: list[str] = []
        if attach_fonts and retained_ass_bindings:
            retained_paths = [
                sub_assets_by_id[b.subtitle_id].path
                if b.subtitle_id in sub_assets_by_id
                else b.analysis.path
                for b in retained_ass_bindings
            ]
            if sub_engine is not None:
                font_res = sub_engine.resolve_font_dependencies(
                    retained_paths, inventory.font_dirs
                )
                attached_fonts = list(dict.fromkeys(font_res.attached_fonts))
                missing_fonts = list(dict.fromkeys(font_res.missing_fonts))
            else:
                attached_fonts, missing_fonts = _resolve_fonts_fallback(
                    retained_ass_bindings, inventory
                )

        return EpisodePlan(
            video=video,
            output_dir=output_dir,
            output_filename=output_filename,
            output_path=output_path,
            duplicate_conflict=duplicate_conflict,
            tracks=tracks,
            attached_fonts=attached_fonts,
            missing_fonts=missing_fonts,
        )

    def apply_group_policy(
        self,
        source_plan: EpisodePlan,
        target_plans: list[EpisodePlan],
        overrides_by_video: dict[str, EpisodeOverride],
    ) -> list[EpisodePlan]:
        source_emb_map, source_ext_exact, source_ext_lang = _index_semantic_tracks(
            source_plan.tracks
        )

        updated_plans: list[EpisodePlan] = []
        for target_plan in target_plans:
            if target_plan.video.id == source_plan.video.id:
                updated_plans.append(
                    replace(
                        target_plan,
                        tracks=[replace(t) for t in target_plan.tracks],
                        attached_fonts=list(target_plan.attached_fonts),
                        missing_fonts=list(target_plan.missing_fonts),
                    )
                )
                continue

            target_ovr = overrides_by_video.get(target_plan.video.id)
            track_overrides = target_ovr.track_overrides if target_ovr else {}

            emb_counters: dict[str, int] = {}
            ext_exact_counters: dict[tuple[str, str], int] = {}
            ext_lang_counters: dict[str, int] = {}

            new_tracks: list[PlannedTrack] = []
            effects_keys: set[str] = set()

            for t in target_plan.tracks:
                cloned = replace(t)
                src_match: PlannedTrack | None = None

                if cloned.source == "embedded":
                    idx = emb_counters.get(cloned.track_type, 0)
                    emb_counters[cloned.track_type] = idx + 1
                    src_match = source_emb_map.get((cloned.track_type, idx))
                else:
                    ext = Path(cloned.source_path).suffix.lower()
                    exact_bucket = (cloned.language_label, ext)
                    exact_idx = ext_exact_counters.get(exact_bucket, 0)
                    ext_exact_counters[exact_bucket] = exact_idx + 1

                    lang_idx = ext_lang_counters.get(cloned.language_label, 0)
                    ext_lang_counters[cloned.language_label] = lang_idx + 1

                    src_match = source_ext_exact.get(
                        (cloned.language_label, ext, exact_idx)
                    )
                    if src_match is None:
                        src_match = source_ext_lang.get(
                            (cloned.language_label, lang_idx)
                        )

                t_ovr = track_overrides.get(cloned.track_key)
                if src_match is not None:
                    if cloned.disabled_reason == "缺少 .sub":
                        cloned.enabled = False
                    elif t_ovr is None or t_ovr.enabled is None:
                        cloned.enabled = src_match.enabled

                    if t_ovr is None or (
                        t_ovr.language is None and t_ovr.language_label is None
                    ):
                        cloned.language_label = src_match.language_label
                        cloned.bcp47 = src_match.bcp47
                        cloned.iso639_2 = src_match.iso639_2

                    if t_ovr is None or t_ovr.track_name is None:
                        cloned.track_name = src_match.track_name

                    if t_ovr is None or t_ovr.is_forced is None:
                        cloned.is_forced = src_match.is_forced

                    if t_ovr is None or t_ovr.is_default is None:
                        cloned.is_default = (
                            src_match.is_default if cloned.enabled else False
                        )

                if t_ovr is not None:
                    if t_ovr.enabled is not None and cloned.disabled_reason != "缺少 .sub":
                        cloned.enabled = t_ovr.enabled
                    if t_ovr.language is not None:
                        cloned.bcp47 = normalize_mkv_language_tag(t_ovr.language)
                        cloned.iso639_2 = mkv_tag_to_iso639_2(cloned.bcp47)
                        cloned.language_label = map_language_label(
                            cloned.iso639_2, cloned.bcp47, ""
                        )
                    elif t_ovr.language_label is not None:
                        cloned.language_label = t_ovr.language_label
                        cloned.bcp47, cloned.iso639_2 = _resolve_language_codes(
                            t_ovr.language_label,
                            cloned.bcp47,
                            cloned.iso639_2,
                        )
                    if t_ovr.track_name is not None:
                        cloned.track_name = t_ovr.track_name
                    if t_ovr.is_forced is not None:
                        cloned.is_forced = t_ovr.is_forced
                    if t_ovr.is_default is not None:
                        cloned.is_default = t_ovr.is_default if cloned.enabled else False

                if cloned.track_type == "subtitle" and cloned.language_label == "特效":
                    effects_keys.add(cloned.track_key)
                new_tracks.append(cloned)

            _normalize_primary_track_flags(new_tracks, "video", track_overrides)
            _normalize_primary_track_flags(new_tracks, "audio", track_overrides)
            _normalize_default_after_sync(new_tracks, effects_keys, track_overrides)

            has_enabled_ass = any(
                t.enabled
                and t.source == "external"
                and Path(t.source_path).suffix.lower() in _ASS_EXTENSIONS
                for t in new_tracks
            )
            attached_fonts = list(target_plan.attached_fonts) if has_enabled_ass else []
            missing_fonts = list(target_plan.missing_fonts) if has_enabled_ass else []

            updated_plans.append(
                replace(
                    target_plan,
                    tracks=new_tracks,
                    attached_fonts=attached_fonts,
                    missing_fonts=missing_fonts,
                )
            )

        return updated_plans


def _index_semantic_tracks(
    tracks: list[PlannedTrack],
) -> tuple[
    dict[tuple[str, int], PlannedTrack],
    dict[tuple[str, str, int], PlannedTrack],
    dict[tuple[str, int], PlannedTrack],
]:
    emb_map: dict[tuple[str, int], PlannedTrack] = {}
    ext_exact: dict[tuple[str, str, int], PlannedTrack] = {}
    ext_lang: dict[tuple[str, int], PlannedTrack] = {}

    emb_counters: dict[str, int] = {}
    ext_exact_counters: dict[tuple[str, str], int] = {}
    ext_lang_counters: dict[str, int] = {}

    for track in tracks:
        if track.source == "embedded":
            idx = emb_counters.get(track.track_type, 0)
            emb_counters[track.track_type] = idx + 1
            emb_map[(track.track_type, idx)] = track
        else:
            ext = Path(track.source_path).suffix.lower()
            exact_bucket = (track.language_label, ext)
            exact_idx = ext_exact_counters.get(exact_bucket, 0)
            ext_exact_counters[exact_bucket] = exact_idx + 1
            ext_exact[(track.language_label, ext, exact_idx)] = track

            lang_idx = ext_lang_counters.get(track.language_label, 0)
            ext_lang_counters[track.language_label] = lang_idx + 1
            ext_lang[(track.language_label, lang_idx)] = track

    return emb_map, ext_exact, ext_lang


def _normalize_default_after_sync(
    tracks: list[PlannedTrack],
    effects_keys: set[str],
    track_overrides: dict[str, TrackOverride],
) -> None:
    sub_tracks = [t for t in tracks if t.track_type == "subtitle"]
    for t in sub_tracks:
        if not t.enabled:
            t.is_default = False

    enabled_subs = [t for t in sub_tracks if t.enabled]
    if not enabled_subs:
        return

    explicit_defaults = [
        t
        for t in enabled_subs
        if (ovr := track_overrides.get(t.track_key)) is not None
        and ovr.is_default is True
    ]
    if explicit_defaults:
        winner = explicit_defaults[0]
        for t in enabled_subs:
            t.is_default = t.track_key == winner.track_key
        return

    if len(enabled_subs) == 1 and (
        enabled_subs[0].language_label == "特效"
        or enabled_subs[0].track_key in effects_keys
    ):
        only = enabled_subs[0]
        ovr = track_overrides.get(only.track_key)
        if ovr is None or ovr.is_forced is None:
            only.is_forced = True
        if ovr is None or ovr.is_default is None:
            only.is_default = True
        return

    kept = False
    for t in enabled_subs:
        if t.is_default and not kept:
            kept = True
        else:
            t.is_default = False
