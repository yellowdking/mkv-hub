"""Shared domain contracts, constants, and cross-module interfaces for mkv-hub."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal, Protocol, runtime_checkable

MediaKind = Literal[
    "episode",
    "special",
    "movie",
    "ncop",
    "nced",
    "pv",
    "menu",
    "unknown",
]

MatchStatus = Literal["confirmed", "ambiguous", "unmatched"]
TrackType = Literal["video", "audio", "subtitle"]
TrackSource = Literal["embedded", "external"]
DuplicatePolicy = Literal["rename", "skip", "overwrite"]
JobStatus = Literal["waiting", "running", "done", "failed", "cancelled"]

LANGUAGE_LABELS: tuple[str, ...] = (
    "双语",
    "简英",
    "繁英",
    "简日",
    "繁日",
    "简体",
    "繁体",
    "英语",
    "日语",
    "韩语",
    "特效",
    "未知",
)

# Maps minimalist UI language label -> (BCP-47, ISO-639-2).
LANGUAGE_MAPPINGS: dict[str, tuple[str, str]] = {
    "双语": ("zh", "chi"),
    "简英": ("zh-Hans", "chi"),
    "繁英": ("zh-Hant", "chi"),
    "简日": ("zh-Hans", "chi"),
    "繁日": ("zh-Hant", "chi"),
    "简体": ("zh-Hans", "chi"),
    "繁体": ("zh-Hant", "chi"),
    "英语": ("en", "eng"),
    "日语": ("ja", "jpn"),
    "韩语": ("ko", "kor"),
    "特效": ("und", "und"),
    "未知": ("und", "und"),
}

BILINGUAL_LABELS: frozenset[str] = frozenset({"双语", "简英", "繁英", "简日", "繁日"})
DEFAULT_PRIORITY_KEY = "双语优先"

DEFAULT_PRIORITY_PRESETS: dict[str, list[str]] = {
    "双语优先": [
        "双语",
        "简英",
        "简日",
        "繁英",
        "繁日",
        "简体",
        "繁体",
        "英语",
        "日语",
        "韩语",
        "特效",
        "未知",
    ],
    "简体优先": [
        "简体",
        "简英",
        "简日",
        "双语",
        "繁体",
        "繁英",
        "繁日",
        "日语",
        "英语",
        "韩语",
        "特效",
        "未知",
    ],
    "繁体优先": [
        "繁体",
        "繁英",
        "繁日",
        "双语",
        "简体",
        "简英",
        "简日",
        "日语",
        "英语",
        "韩语",
        "特效",
        "未知",
    ],
    "简英优先": [
        "简英",
        "双语",
        "简体",
        "繁英",
        "简日",
        "繁日",
        "繁体",
        "英语",
        "日语",
        "韩语",
        "特效",
        "未知",
    ],
    "简日优先": [
        "简日",
        "简体",
        "简英",
        "繁日",
        "繁体",
        "繁英",
        "双语",
        "日语",
        "英语",
        "韩语",
        "特效",
        "未知",
    ],
    "繁日优先": [
        "繁日",
        "繁体",
        "繁英",
        "简日",
        "简体",
        "简英",
        "双语",
        "日语",
        "英语",
        "韩语",
        "特效",
        "未知",
    ],
}

SUBTITLE_FORMAT_PRIORITY: tuple[str, ...] = (
    ".ass",
    ".ssa",
    ".srt",
    ".vtt",
    ".sup",
    ".idx",
)

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".flv", ".webm", ".mpls"}
)
SUBTITLE_EXTENSIONS: frozenset[str] = frozenset(
    {".ass", ".ssa", ".srt", ".vtt", ".sup", ".idx"}
)
FONT_EXTENSIONS: frozenset[str] = frozenset({".ttf", ".otf", ".ttc"})


@dataclass(slots=True)
class EpisodeKey:
    """Normalized structural identity extracted from a media or subtitle filename."""

    kind: MediaKind = "unknown"
    season: int | None = None
    episode: str | None = None
    episode_end: str | None = None
    version: int | None = None


@dataclass(slots=True)
class BdmvPlaylistInfo:
    """Parsed Blu-ray MPLS playlist metadata for main-feature ranking and selection."""

    playlist_name: str
    playlist_path: str
    duration_seconds: float = 0.0
    size_bytes: int = 0
    chapter_count: int = 0
    clip_names: list[str] = field(default_factory=list)
    feature_score: int = 0
    is_main_feature: bool = False


@dataclass(slots=True)
class VideoAsset:
    """Discovered video file or collapsed BDMV disc ready for grouping and muxing."""

    id: str
    path: str
    filename: str
    dir_path: str
    group_key: str
    clean_title: str
    episode_key: EpisodeKey = field(default_factory=EpisodeKey)
    source_type: str = "file"
    project_name: str = ""
    disc_root: str = ""
    playlist_name: str = ""
    duration_seconds: float = 0.0
    size_bytes: int = 0
    chapter_count: int = 0
    playlists: list[BdmvPlaylistInfo] = field(default_factory=list)


@dataclass(slots=True)
class SubtitleAsset:
    """Discovered subtitle file (including companion .sub binding for .idx)."""

    id: str
    path: str
    filename: str
    ext: str
    dir_path: str
    clean_title: str
    episode_key: EpisodeKey = field(default_factory=EpisodeKey)
    companion_path: str | None = None
    companion_missing: bool = False


@dataclass(slots=True)
class FontAsset:
    """Discovered font file with parsed SFNT family names."""

    path: str
    filename: str
    family_names: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ScanInventory:
    """Raw scanned media, subtitle, and font assets."""

    videos: list[VideoAsset] = field(default_factory=list)
    subtitles: list[SubtitleAsset] = field(default_factory=list)
    font_dirs: list[str] = field(default_factory=list)
    fonts: list[FontAsset] = field(default_factory=list)


@dataclass(slots=True)
class EncodingResult:
    """Detected text encoding for a subtitle file."""

    encoding: str
    has_bom: bool = False
    confidence: float = 1.0
    needs_transcode: bool = False


@dataclass(slots=True)
class SubtitleAnalysis:
    """Combined filename + dialogue content analysis result for one subtitle."""

    path: str
    ext: str
    encoding: EncodingResult
    language_label: str = "未知"
    bcp47: str = "und"
    iso639_2: str = "und"
    is_bilingual: bool = False
    is_effects_only: bool = False
    referenced_fonts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MatchCandidate:
    """Ranked candidate pairing between a subtitle and a video."""

    video_id: str | None
    subtitle_id: str
    score: float
    reason: str = ""


@dataclass(slots=True)
class SubtitleBinding:
    """Pairing decision and candidate list for a single subtitle."""

    subtitle_id: str
    video_id: str | None
    status: MatchStatus
    score: float
    recommended_enabled: bool
    analysis: SubtitleAnalysis
    candidates: list[MatchCandidate] = field(default_factory=list)


@dataclass(slots=True)
class EpisodeMatchGroup:
    """Grouped match output for one anime/series folder or title cluster."""

    group_key: str
    group_name: str
    videos: list[VideoAsset] = field(default_factory=list)
    bindings_by_video: dict[str, list[SubtitleBinding]] = field(default_factory=dict)
    pending_subtitles: list[SubtitleBinding] = field(default_factory=list)
    matched_count: int = 0
    total_videos: int = 0
    ambiguous_count: int = 0


@dataclass(slots=True)
class FontResolution:
    """Resolved font files to attach and missing font families for retained ASS tracks."""

    attached_fonts: list[str] = field(default_factory=list)
    missing_fonts: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MatchReport:
    """Complete output of scanning and matching a set of imported paths."""

    inventory: ScanInventory
    groups: list[EpisodeMatchGroup] = field(default_factory=list)
    unassigned_subtitles: list[SubtitleBinding] = field(default_factory=list)


@dataclass(slots=True)
class EmbeddedTrack:
    """Track discovered inside a source video container via mkvmerge -J."""

    track_id: int
    track_type: TrackType
    codec: str = ""
    language: str = "und"
    language_label: str = "未知"
    track_name: str = ""
    is_default: bool = False
    is_forced: bool = False
    channels: int = 0
    channel_layout: str = ""
    codec_label: str = ""
    tag_source_id: str = ""
    is_compat_core: bool = False
    is_duplicate_sub: bool = False


@dataclass(slots=True)
class MediaProbeResult:
    """Container probe metadata returned by MuxBackend."""

    path: str
    container: str = ""
    duration_ms: int | None = None
    tracks: list[EmbeddedTrack] = field(default_factory=list)
    resolution: str = ""
    video_codec: str = ""
    hdr_type: str = ""


@dataclass(slots=True)
class TrackOverride:
    """Field-level user overrides for a single planned track."""

    enabled: bool | None = None
    language_label: str | None = None
    track_name: str | None = None
    is_default: bool | None = None
    is_forced: bool | None = None


@dataclass(slots=True)
class EpisodeOverride:
    """Field-level user overrides preserved across re-scans and group sync."""

    video_id: str
    output_name: str | None = None
    keep_original_audio: bool | None = None
    keep_original_subs: bool | None = None
    attach_fonts: bool | None = None
    subtitle_video_overrides: dict[str, str | None] = field(default_factory=dict)
    track_overrides: dict[str, TrackOverride] = field(default_factory=dict)
    track_order: list[str] = field(default_factory=list)
    playlist_name: str | None = None


@dataclass(slots=True)
class PlannedTrack:
    """Concrete track entry in a non-destructive remux preview/plan."""

    track_key: str
    source: TrackSource
    track_type: TrackType
    source_path: str
    source_track_id: int | None
    enabled: bool
    language_label: str
    bcp47: str
    iso639_2: str
    track_name: str = ""
    is_default: bool = False
    is_forced: bool = False
    source_encoding: str | None = None
    needs_transcode: bool = False
    disabled_reason: str | None = None
    codec_label: str = ""


@dataclass(slots=True)
class EpisodePlan:
    """Non-destructive remux plan and preview for one episode."""

    video: VideoAsset
    output_dir: str
    output_filename: str
    output_path: str
    duplicate_conflict: bool = False
    tracks: list[PlannedTrack] = field(default_factory=list)
    attached_fonts: list[str] = field(default_factory=list)
    missing_fonts: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MuxPreset:
    """Reusable muxing preset configuration."""

    id: str
    name: str
    keep_original_audio: bool = True
    keep_original_subs: bool = False
    attach_fonts: bool = True
    default_priority_key: str = "双语优先"
    duplicate_policy: DuplicatePolicy = "rename"
    output_dir: str = ""
    filename_template: str = "{name}"
    drop_compat_audio: bool = True


@dataclass(slots=True)
class AppSettings:
    """Global persisted application settings."""

    mkvmerge_path: str = ""
    ffmpeg_path: str = ""
    concurrency: int = 1
    default_preset_id: str = "default"
    duplicate_policy: DuplicatePolicy = "rename"
    output_dir: str = ""
    input_dir: str = ""
    password_hash: str = ""
    auth_setup_done: bool = False
    makemkv_key: str = ""
    makemkv_key_source: str = ""
    default_priority_key: str = "双语优先"
    keep_original_audio: bool = True
    keep_original_subs: bool = False
    attach_fonts: bool = True
    drop_compat_audio: bool = True


@dataclass(slots=True)
class ToolStatus:
    """Detected availability of external CLI binaries."""

    mkvmerge_available: bool = False
    mkvmerge_path: str = ""
    mkvmerge_version: str = ""
    ffmpeg_available: bool = False
    ffmpeg_path: str = ""


@dataclass(slots=True)
class MuxResult:
    """Execution outcome of a single episode remux operation."""

    success: bool
    output_path: str
    skipped: bool = False
    error_message: str = ""
    command: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MuxJob:
    """Queued remux task with live status and progress."""

    job_id: str
    group_key: str
    video_id: str
    title: str
    plan: EpisodePlan
    status: JobStatus = "waiting"
    progress: int = 0
    output_path: str = ""
    error_message: str = ""


@runtime_checkable
class SubtitleEnginePort(Protocol):
    """Contract implemented by sub_engine and consumed by ui_app / mux_core."""

    def scan_sources(self, paths: list[str]) -> ScanInventory:
        """Scan files and directories into videos, subtitles, and fonts."""

    def detect_encoding(self, file_path: str) -> EncodingResult:
        """Detect character encoding of a subtitle file."""

    def analyze_subtitle(
        self, file_path: str, *, encoding: str | None = None
    ) -> SubtitleAnalysis:
        """Analyze subtitle language, bilingual status, effects, and ASS fonts."""

    def match_episodes(self, inventory: ScanInventory) -> MatchReport:
        """Group videos, pair subtitles, and return ranked ambiguous candidates."""

    def resolve_font_dependencies(
        self, sub_paths: list[str], font_dirs: list[str]
    ) -> FontResolution:
        """Resolve attached and missing fonts for currently retained ASS files."""


@runtime_checkable
class MuxBackend(Protocol):
    """Abstract subprocess adapter for mkvmerge (real binary or CI mock)."""

    def detect_tools(self, settings: AppSettings | None = None) -> ToolStatus:
        """Detect mkvmerge (required) and ffmpeg (optional)."""

    def probe(self, video_path: str) -> MediaProbeResult:
        """Inspect container tracks of a media file."""

    def mux(
        self,
        plan: EpisodePlan,
        *,
        duplicate_policy: DuplicatePolicy = "rename",
        on_progress: Callable[[int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> MuxResult:
        """Execute non-destructive remux to target output path."""


@runtime_checkable
class MuxCorePort(Protocol):
    """Contract implemented by mux_core and consumed by ui_app."""

    def detect_tools(self) -> ToolStatus:
        """Check availability of mkvmerge and optional tools."""

    def probe_video(self, video_path: str) -> MediaProbeResult:
        """Probe embedded tracks of a source video."""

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
        """Build a non-destructive remux plan honoring overrides and default rules."""

    def apply_group_policy(
        self,
        source_plan: EpisodePlan,
        target_plans: list[EpisodePlan],
        overrides_by_video: dict[str, EpisodeOverride],
    ) -> list[EpisodePlan]:
        """Propagate semantic track rules from source episode to target group episodes."""
