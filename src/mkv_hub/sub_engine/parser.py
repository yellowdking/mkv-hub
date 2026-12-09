"""Filename cleaning, language hint extraction, and EpisodeKey parsing."""

from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath
import re

from mkv_hub.contracts import EpisodeKey, MediaKind

# Language / track suffixes often placed before the file extension or in brackets.
_FILENAME_LANG_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?<![a-z0-9])(scjp|chs[._&+\-]?jpn?|sc[._&+\-]?jpn?|cn[._&+\-]?jpn?|chsjp|jpsc|gb[._&+\-]?jp|简日|簡日|中日)(?![a-z0-9])", re.I), "双语"),
    (re.compile(r"(?<![a-z0-9])(tcjp|cht[._&+\-]?jpn?|tc[._&+\-]?jpn?|chtjp|jptc|big5[._&+\-]?jp|繁日)(?![a-z0-9])", re.I), "双语"),
    (re.compile(r"(?<![a-z0-9])(scen|chs[._&+\-]?eng?|sc[._&+\-]?eng?|cn[._&+\-]?eng?|简英|簡英|中英)(?![a-z0-9])", re.I), "双语"),
    (re.compile(r"(?<![a-z0-9])(tcen|cht[._&+\-]?eng?|tc[._&+\-]?eng?|繁英)(?![a-z0-9])", re.I), "双语"),
    (re.compile(r"(?<![a-z0-9])(中韩|中韓|简韩|簡韓|繁韩|繁韓|chs[._&+\-]?kor?|cht[._&+\-]?kor?|sc[._&+\-]?kor?|tc[._&+\-]?kor?)(?![a-z0-9])", re.I), "双语"),
    (re.compile(r"(?<![a-z0-9])(bilingual|dual|双语|雙語)(?![a-z0-9])", re.I), "双语"),
    (re.compile(r"(?<![a-z0-9])(cantonese|yue|粤语|粵語)(?![a-z0-9])", re.I), "粤语"),
    (re.compile(r"(?<![a-z0-9])(zh[-_]?hans|chs|sc|gb|gbk|simp|simplified|简体|简中|簡體)(?![a-z0-9])", re.I), "简体"),
    (re.compile(r"(?<![a-z0-9])(zh[-_]?hant|cht|tc|big5|trad|traditional|繁体|繁體|繁中)(?![a-z0-9])", re.I), "繁体"),
    (re.compile(r"(?<![a-z0-9])(jpn|jap|ja|jp|japanese|日语|日語|日文|日字)(?![a-z0-9])", re.I), "日语"),
    (re.compile(r"(?<![a-z0-9])(eng|en|english|英语|英語|英文)(?![a-z0-9])", re.I), "英语"),
    (re.compile(r"(?<![a-z0-9])(kor|ko|korean|韩语|韓語|韩文|韓文)(?![a-z0-9])", re.I), "韩语"),
    (re.compile(r"(?<![a-z0-9])(spanish|spa|esp|西班牙语|西班牙語|西语|西語)(?![a-z0-9])", re.I), "西班牙语"),
    (re.compile(r"(?<![a-z0-9])(french|fra|fre|法语|法語|法文)(?![a-z0-9])", re.I), "法语"),
    (re.compile(r"(?<![a-z0-9])(german|deu|ger|德语|德語|德文)(?![a-z0-9])", re.I), "德语"),
    (re.compile(r"(?<![a-z0-9])(russian|rus|俄语|俄語|俄文)(?![a-z0-9])", re.I), "俄语"),
    (re.compile(r"(?<![a-z0-9])(signs?(?:[_\-\s]*&?[_\-\s]*songs?)?|sfx|fx|effects?|屏幕字|特效)(?![a-z0-9])", re.I), "特效"),
]

# CRC32 hex tags like [A1B2C3D4] or (A1B2C3D4)
_CRC32_RE = re.compile(r"[\[\(][0-9A-Fa-f]{8}[\]\)]")

# Common technical / encoding / source tags to strip for clean title matching.
_TECH_TAG_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"2160p|1080p|1080i|720p|576p|480p|4k|8k|"
    r"(?:1920|1280|3840|720)x(?:1080|720|2160|480)|"
    r"x264|x265|h\.?264|h\.?265|hevc|avc|av1|vp9|xvid|"
    r"10bit|8bit|hi10p|ma10p|ma10|yuv420p10|yuv420p8|"
    r"hdr10\+?|hdr|dovi|dolby\s*vision|sdr|"
    r"bdrip|bd-rip|blu-?ray|bdremux|remux|bd|"
    r"web-?dl|webrip|hdtv|dvdrip|dvd|raw|raws|"
    r"flacx?\d*|aacx?\d*|2aac|ac3|eac3|dts(?:-?hd)?|truehd|opus|mp3|lpcm|pcm|"
    r"multi-?sub|ass|ssa|srt|vtt|pgs|sub|dub|dual-?audio|"
    r"repack|proper|fin|complete|uncensored|directors?\.?cut"
    r")(?![A-Za-z0-9])",
    re.I,
)

# Leading release group in square brackets: e.g. [VCB-Studio] Title ...
_LEADING_GROUP_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*")
# Trailing release group after dash (when not pure digits): e.g. -Moozzi2, -SubsPlease
_TRAILING_GROUP_RE = re.compile(r"(?:^|\s|\.)\-([A-Za-z][A-Za-z0-9_]{1,24})\s*$")

# Chinese numerals for season parsing
_CN_NUMERALS: dict[str, int] = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

# Season patterns
_SEASON_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?<![A-Za-z0-9])S(\d{1,2})E\d", re.I),
    re.compile(r"(?<![A-Za-z0-9])S(\d{1,2})(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z])Season\s*(\d{1,2})(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(\d{1,2})(?:st|nd|rd|th)\s+Season(?![A-Za-z])", re.I),
    re.compile(r"第\s*(\d{1,2})\s*[季期部]"),
    re.compile(r"第\s*([一二三四五六七八九十])\s*[季期部]"),
]

# Non-episode media kind patterns (checked with word/token boundaries before episode extraction)
_KIND_PATTERNS: list[tuple[MediaKind, re.Pattern[str]]] = [
    ("ncop", re.compile(r"(?<![A-Za-z])(?:ncop|creditless\s*op|clean\s*op|op(?=\s*\d|\s*v\d|\s*$))(?:\s*0*(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?(?![A-Za-z])", re.I)),
    ("nced", re.compile(r"(?<![A-Za-z])(?:nced|creditless\s*ed|clean\s*ed|ed(?=\s*\d|\s*v\d|\s*$))(?:\s*0*(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?(?![A-Za-z])", re.I)),
    ("menu", re.compile(r"(?<![A-Za-z])(?:bd\s*menu|dvd\s*menu|menu)(?:\s*0*(\d{1,3}))?(?:v(\d+))?(?![A-Za-z])", re.I)),
    ("pv", re.compile(r"(?<![A-Za-z])(?:pv|cm|teaser|trailer|preview|预告)(?:\s*0*(\d{1,3}))?(?:v(\d+))?(?![A-Za-z])", re.I)),
    ("special", re.compile(r"(?<![A-Za-z])(?:ova|oad|sp|specials?|extras?|bonus|omake|tokuten|picture\s*drama|特典|番外篇?|特别篇)(?:[\s._\-]*0*(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?(?![A-Za-z])", re.I)),
    ("movie", re.compile(r"(?<![A-Za-z])(?:the\s+movie|movie|gekijouban|film|剧场版|劇場版)(?:[\s._\-]*0*(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?(?![A-Za-z])", re.I)),
]

# Episode extraction patterns ordered from most explicit to weakest.
_SXXEXX_RE = re.compile(
    r"(?<![A-Za-z0-9])S(\d{1,2})\s*E(\d{1,3}(?:\.\d+)?)"
    r"(?:\s*[-~]\s*E?(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?(?![A-Za-z0-9])",
    re.I,
)
_EP_PREFIX_RE = re.compile(
    r"(?<![A-Za-z])(?:EP|E)(\d{1,3}(?:\.\d+)?)"
    r"(?:\s*[-~]\s*(?:EP|E)?(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?(?![A-Za-z0-9])",
    re.I,
)
_CN_EP_RE = re.compile(
    r"第\s*(\d{1,3}(?:\.\d+)?)\s*(?:[-~]\s*(\d{1,3}(?:\.\d+)?))?\s*[话話集回]"
    r"(?:\s*v(\d+))?",
    re.I,
)
_BRACKET_EP_RE = re.compile(
    r"[\[\(]\s*(\d{1,3}(?:\.\d+)?)"
    r"(?:\s*[-~]\s*(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?\s*[\]\)]",
    re.I,
)
_DASH_EP_RE = re.compile(
    r"(?:^|[\s._])-\s*(\d{1,3}(?:\.\d+)?)"
    r"(?:\s*[-~]\s*(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?(?=$|[\s._\[\(])",
    re.I,
)
_TRAILING_NUM_RE = re.compile(
    r"(?:^|[\s._])0*(\d{1,3}(?:\.\d+)?)"
    r"(?:\s*[-~]\s*0*(\d{1,3}(?:\.\d+)?))?(?:v(\d+))?(?=\s*(?:$|[.\[\(]))",
    re.I,
)
_MAKEMKV_TITLE_RE = re.compile(
    r"(?:(?:^|(?<![A-Za-z0-9]))(?:title|[A-Z]\d+)_t(\d{2})|_t(\d{2}))(?![A-Za-z0-9])",
    re.I,
)

# Common generic directory names that do not represent the series title.
_GENERIC_DIR_NAMES: frozenset[str] = frozenset(
    {
        "subs",
        "sub",
        "subtitles",
        "subtitle",
        "sp",
        "special",
        "specials",
        "ova",
        "oad",
        "extras",
        "extra",
        "bonus",
        "cd",
        "cd1",
        "cd2",
        "disc1",
        "disc2",
        "video",
        "videos",
        "bdmv",
        "stream",
        "playlist",
        "fonts",
        "font",
        "ncop",
        "nced",
        "op",
        "ed",
        "pv",
        "menu",
        "output",
        "input",
        "media",
        "data",
        "downloads",
        "remux",
        "makemkv",
    }
)


def normalize_episode_num(raw: str | None) -> str | None:
    """Normalize an episode token such as '2' -> '02' or '12.5' -> '12.5'."""
    if not raw:
        return None
    raw = raw.strip()
    if "." in raw:
        int_part, dec_part = raw.split(".", 1)
        if not int_part.isdigit() or not dec_part.isdigit():
            return raw
        return f"{int(int_part):02d}.{dec_part}"
    if not raw.isdigit():
        return raw
    return f"{int(raw):02d}"


def extract_filename_language_hint(filename: str) -> str | None:
    """Extract minimalist language label hint from a subtitle filename if present."""
    stem = Path(filename).stem
    for pattern, label in _FILENAME_LANG_PATTERNS:
        if pattern.search(stem):
            return label
    return None


def _strip_language_tags(text: str) -> str:
    cleaned = text
    for pattern, _ in _FILENAME_LANG_PATTERNS:
        cleaned = pattern.sub(" ", cleaned)
    return cleaned


def _extract_season(text: str) -> tuple[int | None, str]:
    for pat in _SEASON_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        val = m.group(1)
        if val in _CN_NUMERALS:
            season = _CN_NUMERALS[val]
        else:
            season = int(val)
        # Keep SxxExx intact for episode parser; strip standalone season markers.
        if pat is _SEASON_PATTERNS[0]:
            return season, text
        stripped = text[: m.start()] + " " + text[m.end() :]
        return season, stripped
    return None, text


def _is_plausible_episode(num_str: str) -> bool:
    """Reject years like 2024 or resolutions like 1080."""
    head = num_str.split(".", 1)[0]
    if not head.isdigit():
        return False
    val = int(head)
    if len(head) == 4 and 1900 <= val <= 2099:
        return False
    if val in (480, 576, 720, 1080, 2160):
        return False
    return val <= 999


def _extract_episode_key(
    stem_for_struct: str,
) -> tuple[EpisodeKey, str]:
    """Parse EpisodeKey and return (key, remaining_text_for_title)."""
    text = stem_for_struct
    # Remove CRC32 and tech tags before structural matching so [1080p] or [ABCD1234] never steals episode slot.
    text = _CRC32_RE.sub(" ", text)
    text = _TECH_TAG_RE.sub(" ", text)

    season, text = _extract_season(text)

    # 1. Check S00Exx special convention
    m_sxx = _SXXEXX_RE.search(text)
    if m_sxx:
        s_num = int(m_sxx.group(1))
        ep = normalize_episode_num(m_sxx.group(2))
        ep_end = normalize_episode_num(m_sxx.group(3))
        ver = int(m_sxx.group(4)) if m_sxx.group(4) else None
        kind: MediaKind = "special" if s_num == 0 else "episode"
        rem = text[: m_sxx.start()] + " " + text[m_sxx.end() :]
        return EpisodeKey(kind=kind, season=s_num, episode=ep, episode_end=ep_end, version=ver), rem

    # 2. Check non-episode kinds (NCOP/NCED/PV/Menu/Special/Movie) before plain numeric patterns
    for kind_name, pat in _KIND_PATTERNS:
        m_kind = pat.search(text)
        if m_kind:
            ep_raw = m_kind.group(1) if m_kind.lastindex and m_kind.lastindex >= 1 else None
            ver_raw = m_kind.group(2) if m_kind.lastindex and m_kind.lastindex >= 2 else None
            ep = normalize_episode_num(ep_raw) if ep_raw and _is_plausible_episode(ep_raw) else None
            ver = int(ver_raw) if ver_raw else None
            rem = text[: m_kind.start()] + " " + text[m_kind.end() :]
            # Also check if a bracketed number follows, e.g. [Title][OVA][01]
            if ep is None and kind_name in ("special", "ncop", "nced", "pv", "menu"):
                m_b = _BRACKET_EP_RE.search(rem)
                if m_b and _is_plausible_episode(m_b.group(1)):
                    ep = normalize_episode_num(m_b.group(1))
                    if ver is None and m_b.group(3):
                        ver = int(m_b.group(3))
                    rem = rem[: m_b.start()] + " " + rem[m_b.end() :]
            return EpisodeKey(kind=kind_name, season=season, episode=ep, version=ver), rem

    # 3. Explicit episode patterns
    for pat in (_EP_PREFIX_RE, _CN_EP_RE, _BRACKET_EP_RE, _DASH_EP_RE, _TRAILING_NUM_RE):
        for m in pat.finditer(text):
            ep_raw = m.group(1)
            if not _is_plausible_episode(ep_raw):
                continue
            ep = normalize_episode_num(ep_raw)
            ep_end = normalize_episode_num(m.group(2)) if m.group(2) else None
            ver = int(m.group(3)) if m.group(3) else None
            rem = text[: m.start()] + " " + text[m.end() :]
            return EpisodeKey(kind="episode", season=season, episode=ep, episode_end=ep_end, version=ver), rem

    # 4. MakeMKV title patterns (title_t00, B1_t00, C1_t02, _t00.._t99)
    m_mkv = _MAKEMKV_TITLE_RE.search(text)
    if m_mkv:
        ep_raw = m_mkv.group(1) or m_mkv.group(2)
        ep = normalize_episode_num(ep_raw)
        rem = text[: m_mkv.start()] + " " + text[m_mkv.end() :]
        return EpisodeKey(kind="episode", season=season, episode=ep), rem

    # 5. No episode number found
    kind_fallback: MediaKind = "unknown"
    return EpisodeKey(kind=kind_fallback, season=season), text


def _strip_brackets_and_groups(text: str, *, allow_leading_group: bool) -> str:
    cleaned = text
    # Strip trailing -Group tag first
    cleaned = _TRAILING_GROUP_RE.sub("", cleaned)

    # Handle leading [GroupName] carefully:
    # If there is more text outside brackets (or multiple brackets), strip the leading [Group].
    if allow_leading_group:
        m_lead = _LEADING_GROUP_RE.match(cleaned)
        if m_lead:
            after = cleaned[m_lead.end() :].strip()
            # Only strip leading bracket if meaningful title content remains after it.
            if re.search(r"[A-Za-z0-9\u4e00-\u9fff\u3040-\u30ff]", after):
                cleaned = after

    # Replace remaining empty/tech brackets and punctuation separators
    cleaned = re.sub(r"[\[\]\(\)【】]", " ", cleaned)
    cleaned = re.sub(r"[._]+", " ", cleaned)
    # Remove trailing isolated version tags like v2
    cleaned = re.sub(r"(?<![A-Za-z0-9])v\d+(?![A-Za-z0-9])", " ", cleaned, flags=re.I)
    # Collapse spaces and strip stray leading/trailing dashes
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -~·|")
    return cleaned


def parse_media_filename(filename: str, dir_path: str | None = None) -> tuple[str, EpisodeKey]:
    """Parse a video or subtitle filename into (clean_title, EpisodeKey)."""
    stem = Path(filename).stem
    # Strip trailing subtitle language markers before structural parsing
    work = _strip_language_tags(stem)

    # Pre-check leading [Group] before episode extraction so [Group][Title][01] doesn't confuse
    m_lead = _LEADING_GROUP_RE.match(work)
    had_leading_group = False
    if m_lead:
        lead_inner = m_lead.group(1).strip()
        after = work[m_lead.end() :].strip()
        # Keep leading bracket if it's purely numeric (e.g. [01] Title) or nothing follows
        if not lead_inner.isdigit() and re.search(r"[A-Za-z0-9\u4e00-\u9fff\u3040-\u30ff]", after):
            work = after
            had_leading_group = True

    episode_key, rem = _extract_episode_key(work)
    clean_title = _strip_brackets_and_groups(rem, allow_leading_group=not had_leading_group)

    # If clean_title is empty (e.g. file is "01.mkv"), infer fallback from directory name.
    if not clean_title and dir_path:
        clean_title = infer_title_from_dir(dir_path)

    return clean_title, episode_key


_DRIVE_PART_RE = re.compile(r"^[A-Za-z]:$")


def _as_cross_platform_path(dir_path: str) -> PurePosixPath:
    """Normalize both POSIX '/' and Windows '\\' separators into a PurePosixPath."""
    return PurePosixPath(dir_path.replace("\\", "/"))


def infer_title_from_dir(dir_path: str) -> str:
    """Infer a series title from the nearest non-generic directory name."""
    p = _as_cross_platform_path(dir_path)
    for candidate in (p, *p.parents[:3]):
        name = candidate.name.strip()
        if not name or _DRIVE_PART_RE.match(name):
            continue
        if name.lower() in _GENERIC_DIR_NAMES:
            continue
        # Clean release tags from directory name too
        cleaned = _CRC32_RE.sub(" ", name)
        cleaned = _TECH_TAG_RE.sub(" ", cleaned)
        cleaned = _strip_brackets_and_groups(cleaned, allow_leading_group=True)
        # Strip standalone season from directory name if it leaves a title
        _, no_season = _extract_season(cleaned)
        no_season = re.sub(r"\s+", " ", no_season).strip(" -~·|")
        return no_season or cleaned or name
    return ""


def normalize_title_for_key(title: str) -> str:
    """Normalize a clean title into a stable comparison/grouping key."""
    if not title:
        return ""
    lowered = title.lower()
    tokens = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", lowered)
    return " ".join(tokens)


def build_video_group_key(clean_title: str, episode_key: EpisodeKey, dir_path: str) -> tuple[str, str]:
    """Return (group_key, group_name) for an EpisodeMatchGroup."""
    leaf_name = _as_cross_platform_path(dir_path).name
    if _DRIVE_PART_RE.match(leaf_name):
        leaf_name = ""
    display = clean_title or infer_title_from_dir(dir_path) or leaf_name or "默认分组"
    norm = normalize_title_for_key(display)
    if not norm:
        norm = leaf_name.lower() or "default"
    if episode_key.season is not None and episode_key.season > 0:
        return f"{norm}::s{episode_key.season:02d}", f"{display} S{episode_key.season:02d}"
    return norm, display


def compute_title_similarity(title_a: str, title_b: str) -> float:
    """Combine token Jaccard and SequenceMatcher similarity in [0.0, 1.0]."""
    norm_a = normalize_title_for_key(title_a)
    norm_b = normalize_title_for_key(title_b)
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0

    tokens_a = set(norm_a.split())
    tokens_b = set(norm_b.split())
    union = tokens_a | tokens_b
    jaccard = (len(tokens_a & tokens_b) / len(union)) if union else 0.0
    seq = SequenceMatcher(None, norm_a, norm_b).ratio()
    return 0.5 * jaccard + 0.5 * seq
