"""SubtitleEngine implementation conforming to contracts.SubtitleEnginePort."""

from __future__ import annotations

from mkv_hub.contracts import (
    EncodingResult,
    FontResolution,
    MatchReport,
    ScanInventory,
    SubtitleAnalysis,
)
from mkv_hub.sub_engine.analyzer import analyze_subtitle as _analyze_subtitle
from mkv_hub.sub_engine.encoding import detect_encoding as _detect_encoding
from mkv_hub.sub_engine.fonts import resolve_font_dependencies as _resolve_font_dependencies
from mkv_hub.sub_engine.matcher import match_episodes as _match_episodes
from mkv_hub.sub_engine.scanner import scan_sources as _scan_sources


class SubtitleEngine:
    """Pure-Python subtitle recognition, encoding, font, and episode matching engine."""

    def scan_sources(self, paths: list[str]) -> ScanInventory:
        """Scan files and directories into videos, subtitles, and fonts."""
        return _scan_sources(paths)

    def detect_encoding(self, file_path: str) -> EncodingResult:
        """Detect character encoding of a subtitle file."""
        return _detect_encoding(file_path)

    def analyze_subtitle(
        self, file_path: str, *, encoding: str | None = None
    ) -> SubtitleAnalysis:
        """Analyze subtitle language, bilingual status, effects, and ASS fonts."""
        return _analyze_subtitle(file_path, encoding=encoding)

    def match_episodes(self, inventory: ScanInventory) -> MatchReport:
        """Group videos, pair subtitles, and return ranked ambiguous candidates."""
        return _match_episodes(inventory)

    def resolve_font_dependencies(
        self, sub_paths: list[str], font_dirs: list[str]
    ) -> FontResolution:
        """Resolve attached and missing fonts for currently retained ASS files."""
        return _resolve_font_dependencies(sub_paths, font_dirs)