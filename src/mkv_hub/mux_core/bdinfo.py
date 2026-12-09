"""BDInfo report parser for Blu-ray playlist metadata, audio, and subtitle tracks."""

from __future__ import annotations

from dataclasses import dataclass, field
import re

from mkv_hub.contracts import normalize_mkv_language_tag
from mkv_hub.mux_core.backend import map_language_label, normalize_audio_codec_label

_BDINFO_LANG_MAP: dict[str, tuple[str, str]] = {
    "chinese (simplified)": ("zh-Hans", "简体"),
    "simplified chinese": ("zh-Hans", "简体"),
    "chinese (traditional)": ("zh-Hant", "繁体"),
    "traditional chinese": ("zh-Hant", "繁体"),
    "chinese": ("chi", "简体"),
    "mandarin": ("zh-Hans", "简体"),
    "cantonese": ("yue", "粤语"),
    "japanese": ("jpn", "日语"),
    "english": ("eng", "英语"),
    "korean": ("kor", "韩语"),
    "spanish": ("spa", "西班牙语"),
    "french": ("fra", "法语"),
    "german": ("deu", "德语"),
    "russian": ("rus", "俄语"),
    "italian": ("ita", "未知"),
    "portuguese": ("por", "未知"),
    "thai": ("tha", "未知"),
    "vietnamese": ("vie", "未知"),
    "arabic": ("ara", "未知"),
    "hindi": ("hin", "未知"),
    "undetermined": ("und", "未知"),
}

_SECTION_HEADERS: frozenset[str] = frozenset(
    {
        "DISC INFO",
        "PLAYLIST REPORT",
        "VIDEO",
        "AUDIO",
        "SUBTITLES",
        "FILES",
        "CHAPTERS",
    }
)

_RES_RE = re.compile(r"\b(2160p|1080p|1080i|720p|576p|576i|480p|480i)\b", re.I)
_CHANNEL_RE = re.compile(r"\b(7\.1|6\.1|5\.1|5\.0|4\.0|2\.1|2\.0|1\.0)\b")
_BITRATE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(?:kbps|mbps)$", re.I)
_INLINE_BITRATE_RE = re.compile(r"\b(\d+(?:\.\d+)?\s*(?:kbps|mbps))\b", re.I)


@dataclass(slots=True)
class BDInfoTrack:
    """Single audio or subtitle entry parsed from a BDInfo report."""

    codec: str
    language: str
    language_label: str
    track_name: str
    language_code: str = "und"
    description: str = ""
    bitrate: str = ""
    channels: str = ""
    is_forced: bool = False
    has_compat_core: bool = False


@dataclass(slots=True)
class ParsedBDInfo:
    """Structured Blu-ray metadata parsed from a BDInfo report."""

    disc_title: str = ""
    playlist_name: str = ""
    resolution: str = ""
    video_codec: str = ""
    hdr_type: str = ""
    audio_tracks: list[BDInfoTrack] = field(default_factory=list)
    subtitle_tracks: list[BDInfoTrack] = field(default_factory=list)


def _resolve_bdinfo_language(raw_lang: str, description: str = "") -> tuple[str, str]:
    lang_clean = raw_lang.strip()
    desc_low = description.lower()
    key = lang_clean.lower()
    lookup_key = key
    if lookup_key not in _BDINFO_LANG_MAP and "(" in lookup_key:
        base_key = lookup_key.split("(", 1)[0].strip()
        if base_key in _BDINFO_LANG_MAP:
            lookup_key = base_key

    if lookup_key in _BDINFO_LANG_MAP:
        iso, default_label = _BDINFO_LANG_MAP[lookup_key]
        if lookup_key == "chinese":
            if any(tok in desc_low for tok in ("traditional", "hant", "cht", "big5", "繁")):
                return "zh-Hant", "繁体"
            if any(tok in desc_low for tok in ("simplified", "hans", "chs", "简")):
                return "zh-Hans", "简体"
        mapped = map_language_label(iso, "", description)
        return iso, (mapped if mapped != "未知" else default_label)

    norm_code = normalize_mkv_language_tag(lang_clean) if len(lang_clean) <= 8 else "und"
    mapped = map_language_label(lang_clean, "", description)
    return norm_code, mapped


def _parse_video_line(line: str) -> tuple[str, str, str]:
    low = line.lower()
    vcodec = ""
    if "hevc" in low or "h.265" in low:
        vcodec = "HEVC"
    elif "avc" in low or "h.264" in low:
        vcodec = "AVC"
    elif "av1" in low:
        vcodec = "AV1"
    elif "vc-1" in low:
        vcodec = "VC-1"
    elif "mpeg-2" in low:
        vcodec = "MPEG-2"

    m_res = _RES_RE.search(line)
    res = m_res.group(1).lower() if m_res else ""

    hdr = ""
    if "dolby vision" in low or "dovi" in low:
        hdr = "DV"
    elif "hdr10+" in low or "hdr10" in low or "hdr" in low or "bt.2020" in low and ("10 bits" in low or "pq" in low or "hlg" in low):
        hdr = "HDR"

    return vcodec, res, hdr


def _split_bdinfo_columns(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("*"):
        stripped = stripped.lstrip("* ").strip()
    # Quick summary format: "Codec / Language / Bitrate / Description"
    if " / " in stripped and not re.search(r"\s{2,}", stripped.split(" / ", 1)[0]):
        parts = [p.strip() for p in stripped.split(" / ") if p.strip()]
        if len(parts) >= 2:
            # Handle optional "Audio: ..." or "Subtitle: ..." prefix
            if ":" in parts[0] and parts[0].split(":", 1)[0].strip().lower() in (
                "audio",
                "subtitle",
                "subtitles",
            ):
                parts[0] = parts[0].split(":", 1)[1].strip()
            return parts
    return [p.strip() for p in re.split(r"\s{2,}|\t+", stripped) if p.strip()]


def _parse_audio_line(line: str) -> BDInfoTrack | None:
    cols = _split_bdinfo_columns(line)
    if len(cols) < 2:
        return None
    low_first = cols[0].lower()
    if low_first in ("codec", "-----") or set(cols[0]) <= {"-"}:
        return None

    codec = cols[0]
    language = cols[1] if len(cols) >= 2 else ""
    bitrate = ""
    desc_parts: list[str] = []

    for col in cols[2:]:
        if not bitrate and _BITRATE_RE.match(col):
            bitrate = col
        else:
            desc_parts.append(col)
    description = " / ".join(desc_parts)
    if not bitrate and description:
        m_br = _INLINE_BITRATE_RE.search(description)
        if m_br:
            bitrate = m_br.group(1)

    m_ch = _CHANNEL_RE.search(description) or _CHANNEL_RE.search(line)
    channels = m_ch.group(1) if m_ch else ""
    lang_code, lang_label = _resolve_bdinfo_language(language, description)
    codec_label = normalize_audio_codec_label(codec, channel_layout=channels)
    track_name = codec_label or codec
    desc_low = description.lower()
    has_compat_core = (
        "ac3 embedded" in desc_low
        or "dts core" in desc_low
        or "core:" in desc_low
    )

    return BDInfoTrack(
        codec=codec,
        language=language,
        language_label=lang_label,
        track_name=track_name,
        language_code=lang_code,
        description=description,
        bitrate=bitrate,
        channels=channels,
        has_compat_core=has_compat_core,
    )


def _parse_subtitle_line(line: str) -> BDInfoTrack | None:
    cols = _split_bdinfo_columns(line)
    if len(cols) < 2:
        return None
    low_first = cols[0].lower()
    if low_first in ("codec", "-----") or set(cols[0]) <= {"-"}:
        return None

    codec = cols[0]
    language = cols[1] if len(cols) >= 2 else ""
    bitrate = ""
    desc_parts: list[str] = []

    for col in cols[2:]:
        if not bitrate and _BITRATE_RE.match(col):
            bitrate = col
        else:
            desc_parts.append(col)
    description = " / ".join(desc_parts)
    is_forced = "forced" in description.lower() or "forced" in language.lower()
    lang_code, lang_label = _resolve_bdinfo_language(language, description)
    track_name = description.strip()

    return BDInfoTrack(
        codec=codec,
        language=language,
        language_label=lang_label,
        track_name=track_name,
        language_code=lang_code,
        description=description,
        bitrate=bitrate,
        is_forced=is_forced,
    )


def parse_bdinfo(raw_text: str) -> ParsedBDInfo:
    """Parse a BDInfo report text into structured disc, video, audio, and subtitle metadata."""
    result = ParsedBDInfo()
    if not raw_text or not raw_text.strip():
        return result

    section = ""
    disc_label = ""

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        upper_header = line.rstrip(":").strip().upper()
        if line.endswith(":") and upper_header in _SECTION_HEADERS:
            section = upper_header
            continue

        if re.match(r"^[-=\s]+$", line):
            continue

        m_title = re.match(r"^Disc\s+Title\s*:\s*(.+)$", line, re.I)
        if m_title:
            result.disc_title = m_title.group(1).strip()
            continue

        m_label = re.match(r"^Disc\s+Label\s*:\s*(.+)$", line, re.I)
        if m_label:
            disc_label = m_label.group(1).strip()
            continue

        m_name = re.match(r"^(?:Name|Playlist)\s*:\s*(\S+\.mpls)\b", line, re.I)
        if m_name:
            result.playlist_name = m_name.group(1).strip()
            continue

        if section == "VIDEO":
            if line.lower().startswith("codec"):
                continue
            vcodec, res, hdr = _parse_video_line(line)
            if vcodec and not result.video_codec:
                result.video_codec = vcodec
            if res and not result.resolution:
                result.resolution = res
            if hdr == "DV" or (hdr == "HDR" and not result.hdr_type):
                result.hdr_type = hdr
        elif section == "AUDIO":
            if line.lower().startswith("codec"):
                continue
            track = _parse_audio_line(raw_line)
            if track is not None:
                result.audio_tracks.append(track)
        elif section == "SUBTITLES":
            if line.lower().startswith("codec"):
                continue
            track = _parse_subtitle_line(raw_line)
            if track is not None:
                result.subtitle_tracks.append(track)

    if not result.disc_title and disc_label:
        result.disc_title = disc_label

    return result
