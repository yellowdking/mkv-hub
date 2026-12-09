"""Subtitle recognition, encoding detection, font parsing, and matching engine."""

from mkv_hub.sub_engine.analyzer import analyze_subtitle
from mkv_hub.sub_engine.encoding import detect_encoding
from mkv_hub.sub_engine.engine import SubtitleEngine
from mkv_hub.sub_engine.fonts import (
    extract_ass_referenced_fonts,
    parse_sfnt_family_names,
    resolve_font_dependencies,
)
from mkv_hub.sub_engine.matcher import match_episodes
from mkv_hub.sub_engine.parser import (
    extract_filename_language_hint,
    parse_media_filename,
)
from mkv_hub.sub_engine.scanner import scan_sources

__all__ = [
    "SubtitleEngine",
    "analyze_subtitle",
    "detect_encoding",
    "extract_ass_referenced_fonts",
    "extract_filename_language_hint",
    "match_episodes",
    "parse_media_filename",
    "parse_sfnt_family_names",
    "resolve_font_dependencies",
    "scan_sources",
]