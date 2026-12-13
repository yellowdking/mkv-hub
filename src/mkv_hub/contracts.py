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
    "简体",
    "繁体",
    "英语",
    "日语",
    "韩语",
    "粤语",
    "西班牙语",
    "法语",
    "德语",
    "俄语",
    "特效",
    "未知",
)

# Maps minimalist UI language label -> (BCP-47, ISO-639-2).
LANGUAGE_MAPPINGS: dict[str, tuple[str, str]] = {
    "双语": ("zh", "chi"),
    "简体": ("zh-Hans", "chi"),
    "繁体": ("zh-Hant", "chi"),
    "英语": ("en", "eng"),
    "日语": ("ja", "jpn"),
    "韩语": ("ko", "kor"),
    "粤语": ("yue", "chi"),
    "西班牙语": ("es", "spa"),
    "法语": ("fr", "fra"),
    "德语": ("de", "deu"),
    "俄语": ("ru", "rus"),
    "特效": ("und", "und"),
    "未知": ("und", "und"),
}

BILINGUAL_LABELS: frozenset[str] = frozenset({"双语"})
DEFAULT_PRIORITY_KEY = "双语优先"

MKV_LANGUAGE_CATALOG: tuple[tuple[str, str], ...] = (
    ("und", "未定义 (und)"),
    ("chi", "中文 (chi)"),
    ("zh-Hans", "中文 (简体) (zh-Hans)"),
    ("zh-Hant", "中文 (繁体) (zh-Hant)"),
    ("zh-CN", "中文 (中国) (zh-CN)"),
    ("zh-TW", "中文 (台湾) (zh-TW)"),
    ("zh-HK", "中文 (香港) (zh-HK)"),
    ("yue", "粤语 (yue)"),
    ("cmn", "普通话 (cmn)"),
    ("nan", "闽南语 (nan)"),
    ("eng", "英语 (eng)"),
    ("en-US", "英语 (美国) (en-US)"),
    ("en-GB", "英语 (英国) (en-GB)"),
    ("jpn", "日语 (jpn)"),
    ("kor", "韩语 (kor)"),
    ("fra", "法语 (fra)"),
    ("deu", "德语 (deu)"),
    ("spa", "西班牙语 (spa)"),
    ("es-419", "西班牙语 (拉美) (es-419)"),
    ("rus", "俄语 (rus)"),
    ("ita", "意大利语 (ita)"),
    ("por", "葡萄牙语 (por)"),
    ("pt-BR", "葡萄牙语 (巴西) (pt-BR)"),
    ("tha", "泰语 (tha)"),
    ("vie", "越南语 (vie)"),
    ("ind", "印尼语 (ind)"),
    ("msa", "马来语 (msa)"),
    ("tgl", "他加禄语 (tgl)"),
    ("mya", "缅甸语 (mya)"),
    ("khm", "高棉语 (khm)"),
    ("hin", "印地语 (hin)"),
    ("tam", "泰米尔语 (tam)"),
    ("tel", "泰卢固语 (tel)"),
    ("ben", "孟加拉语 (ben)"),
    ("ara", "阿拉伯语 (ara)"),
    ("fas", "波斯语 (fas)"),
    ("heb", "希伯来语 (heb)"),
    ("tur", "土耳其语 (tur)"),
    ("nld", "荷兰语 (nld)"),
    ("pol", "波兰语 (pol)"),
    ("swe", "瑞典语 (swe)"),
    ("dan", "丹麦语 (dan)"),
    ("nor", "挪威语 (nor)"),
    ("fin", "芬兰语 (fin)"),
    ("isl", "冰岛语 (isl)"),
    ("ces", "捷克语 (ces)"),
    ("hun", "匈牙利语 (hun)"),
    ("ron", "罗马尼亚语 (ron)"),
    ("ell", "希腊语 (ell)"),
    ("ukr", "乌克兰语 (ukr)"),
    ("bul", "保加利亚语 (bul)"),
    ("hrv", "克罗地亚语 (hrv)"),
    ("srp", "塞尔维亚语 (srp)"),
    ("slk", "斯洛伐克语 (slk)"),
    ("cat", "加泰罗尼亚语 (cat)"),
    ("lat", "拉丁语 (lat)"),
    ("zxx", "无语言内容 (zxx)"),
    ("mul", "多语言 (mul)"),
)

MKV_LANGUAGE_DISPLAY_MAP: dict[str, str] = dict(MKV_LANGUAGE_CATALOG)

_ISO639_1_TO_2: dict[str, str] = {
    "zh": "chi",
    "en": "eng",
    "ja": "jpn",
    "ko": "kor",
    "fr": "fra",
    "de": "deu",
    "es": "spa",
    "ru": "rus",
    "it": "ita",
    "pt": "por",
    "th": "tha",
    "vi": "vie",
    "id": "ind",
    "ms": "msa",
    "tl": "tgl",
    "my": "mya",
    "km": "khm",
    "hi": "hin",
    "ta": "tam",
    "te": "tel",
    "bn": "ben",
    "ar": "ara",
    "fa": "fas",
    "he": "heb",
    "tr": "tur",
    "nl": "nld",
    "pl": "pol",
    "sv": "swe",
    "da": "dan",
    "no": "nor",
    "nb": "nob",
    "nn": "nno",
    "fi": "fin",
    "is": "isl",
    "cs": "ces",
    "hu": "hun",
    "ro": "ron",
    "el": "ell",
    "uk": "ukr",
    "bg": "bul",
    "hr": "hrv",
    "sr": "srp",
    "sk": "slk",
    "ca": "cat",
    "la": "lat",
}

_ISO639_2_ALIASES: dict[str, str] = {
    "zho": "chi",
    "fre": "fra",
    "ger": "deu",
    "dut": "nld",
    "cze": "ces",
    "gre": "ell",
    "rum": "ron",
    "may": "msa",
    "per": "fas",
    "bur": "mya",
    "ice": "isl",
}

_BASE_LANGUAGE_NAMES: dict[str, str] = {
    code: label.rsplit(" (", 1)[0]
    for code, label in MKV_LANGUAGE_CATALOG
    if "-" not in code and code not in ("und", "zxx", "mul")
}


def _canonical_bcp47_casing(tag: str) -> str:
    parts = [p for p in tag.replace("_", "-").strip().split("-") if p]
    if not parts:
        return "und"
    out = [parts[0].lower()]
    for sub in parts[1:]:
        if len(sub) == 4 and sub.isalpha():
            out.append(sub.capitalize())
        elif len(sub) == 2 and sub.isalpha():
            out.append(sub.upper())
        else:
            out.append(sub)
    return "-".join(out)


def _normalize_single_code(code: str) -> str:
    cleaned = code.replace("_", "-").strip()
    if not cleaned:
        return "und"
    if "-" in cleaned:
        return _canonical_bcp47_casing(cleaned)
    low = cleaned.lower()
    if low == "und":
        return "und"
    if low in _ISO639_1_TO_2:
        return _ISO639_1_TO_2[low]
    if low in _ISO639_2_ALIASES:
        return _ISO639_2_ALIASES[low]
    return low


def normalize_mkv_language_tag(language: str, language_ietf: str = "") -> str:
    """Normalize probed or user-supplied ISO 639 / BCP 47 tag while preserving subtags verbatim."""
    ietf = (language_ietf or "").replace("_", "-").strip()
    iso = (language or "").replace("_", "-").strip()

    if ietf and ietf.lower() != "und":
        if "-" in ietf:
            return _canonical_bcp47_casing(ietf)
        ietf_low = ietf.lower()
        if len(ietf_low) == 3 and ietf_low != iso.lower():
            return _ISO639_2_ALIASES.get(ietf_low, ietf_low)

    if iso and iso.lower() != "und":
        return _normalize_single_code(iso)

    if ietf and ietf.lower() != "und":
        return _normalize_single_code(ietf)

    return "und"


def mkv_tag_to_iso639_2(tag: str) -> str:
    """Derive a 3-letter ISO 639-2 code for a normalized MKV language tag."""
    norm = _normalize_single_code(tag)
    if norm in ("yue", "cmn", "nan", "wuu"):
        return "chi"
    base = norm.split("-", 1)[0].lower()
    if base in _ISO639_1_TO_2:
        return _ISO639_1_TO_2[base]
    if base in _ISO639_2_ALIASES:
        return _ISO639_2_ALIASES[base]
    if len(base) == 3:
        return base
    return "und"


def format_mkv_language_display(tag: str) -> str:
    """Format an MKV language tag in MKVToolNix display style, preserving unknown tags verbatim."""
    norm = normalize_mkv_language_tag(tag)
    if norm in MKV_LANGUAGE_DISPLAY_MAP:
        return MKV_LANGUAGE_DISPLAY_MAP[norm]
    if "-" in norm:
        base_iso = mkv_tag_to_iso639_2(norm)
        base_name = _BASE_LANGUAGE_NAMES.get(base_iso)
        if base_name:
            return f"{base_name} ({norm})"
    return norm

DEFAULT_PRIORITY_PRESETS: dict[str, list[str]] = {
    "双语优先": [
        "双语",
        "简体",
        "繁体",
        "粤语",
        "英语",
        "日语",
        "韩语",
        "西班牙语",
        "法语",
        "德语",
        "俄语",
        "特效",
        "未知",
    ],
    "简体优先": [
        "简体",
        "双语",
        "繁体",
        "粤语",
        "英语",
        "日语",
        "韩语",
        "西班牙语",
        "法语",
        "德语",
        "俄语",
        "特效",
        "未知",
    ],
    "繁体优先": [
        "繁体",
        "双语",
        "简体",
        "粤语",
        "英语",
        "日语",
        "韩语",
        "西班牙语",
        "法语",
        "德语",
        "俄语",
        "特效",
        "未知",
    ],
    "原样保留": [],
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
    language: str | None = None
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
    keep_original_subs: bool = True
    attach_fonts: bool = False
    default_priority_key: str = "双语优先"
    duplicate_policy: DuplicatePolicy = "rename"
    output_dir: str = ""
    filename_template: str = "{name}"
    drop_compat_audio: bool = False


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
    keep_original_subs: bool = True
    attach_fonts: bool = False
    drop_compat_audio: bool = False


@dataclass(slots=True)
class ToolStatus:
    """Detected availability of external CLI binaries and native libraries."""

    mkvmerge_available: bool = False
    mkvmerge_path: str = ""
    mkvmerge_version: str = ""
    ffmpeg_available: bool = False
    ffmpeg_path: str = ""
    makemkvcon_available: bool = False
    makemkvcon_path: str = ""
    udfread_available: bool = False
    udfread_path: str = ""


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
