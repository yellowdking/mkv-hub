"""Recursive source scanning for videos, subtitles, companion .sub, and Fonts."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from mkv_hub.contracts import (
    FONT_EXTENSIONS,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ScanInventory,
    SubtitleAsset,
    VideoAsset,
)
from mkv_hub.sub_engine.fonts import scan_font_directories
from mkv_hub.sub_engine.parser import build_video_group_key, parse_media_filename

_FONT_DIR_NAMES: tuple[str, ...] = ("Fonts", "fonts", "Font", "font")


def _deterministic_id(prefix: str, abs_path: str) -> str:
    norm = os.path.normcase(abs_path).encode("utf-8")
    digest = hashlib.sha1(norm).hexdigest()[:12]
    return f"{prefix}_{digest}"


def _find_companion_sub(idx_path: Path) -> str | None:
    """Probe the same directory for a matching .sub file (case-insensitive extension/stem)."""
    parent = idx_path.parent
    if not parent.is_dir():
        return None
    target_stem = idx_path.stem.casefold()
    # Fast exact check first
    for ext in (".sub", ".SUB"):
        cand = parent / f"{idx_path.stem}{ext}"
        if cand.is_file():
            return str(cand.resolve())
    try:
        for entry in parent.iterdir():
            if (
                entry.is_file()
                and entry.suffix.casefold() == ".sub"
                and entry.stem.casefold() == target_stem
            ):
                return str(entry.resolve())
    except OSError:
        return None
    return None


def _collect_neighbor_font_dirs(base_dir: Path, seen_dirs: set[str], font_dirs: list[str]) -> None:
    """Register neighboring Fonts/Font subdirectories at base_dir and one parent level up."""
    for anchor in (base_dir, base_dir.parent):
        if not anchor.is_dir():
            continue
        if anchor.name.casefold() in ("fonts", "font"):
            norm = os.path.normcase(str(anchor.resolve()))
            if norm not in seen_dirs:
                seen_dirs.add(norm)
                font_dirs.append(str(anchor.resolve()))
        for name in _FONT_DIR_NAMES:
            cand = anchor / name
            if cand.is_dir():
                norm = os.path.normcase(str(cand.resolve()))
                if norm not in seen_dirs:
                    seen_dirs.add(norm)
                    font_dirs.append(str(cand.resolve()))


def scan_sources(paths: list[str]) -> ScanInventory:
    """Scan files and directories into videos, subtitles, and fonts."""
    videos: list[VideoAsset] = []
    subtitles: list[SubtitleAsset] = []
    font_dirs: list[str] = []

    seen_files: set[str] = set()
    seen_font_dirs: set[str] = set()

    def _register_file(fpath: Path) -> None:
        if not fpath.is_file():
            return
        abs_path = str(fpath.resolve())
        norm = os.path.normcase(abs_path)
        if norm in seen_files:
            return
        seen_files.add(norm)

        ext = fpath.suffix.lower()
        dir_str = str(fpath.parent.resolve())
        _collect_neighbor_font_dirs(fpath.parent, seen_font_dirs, font_dirs)

        if ext in VIDEO_EXTENSIONS:
            clean_title, ep_key = parse_media_filename(fpath.name, dir_str)
            group_key, _group_name = build_video_group_key(clean_title, ep_key, dir_str)
            videos.append(
                VideoAsset(
                    id=_deterministic_id("v", abs_path),
                    path=abs_path,
                    filename=fpath.name,
                    dir_path=dir_str,
                    group_key=group_key,
                    clean_title=clean_title,
                    episode_key=ep_key,
                )
            )
        elif ext in SUBTITLE_EXTENSIONS:
            clean_title, ep_key = parse_media_filename(fpath.name, dir_str)
            companion_path: str | None = None
            companion_missing = False
            if ext == ".idx":
                companion_path = _find_companion_sub(fpath)
                companion_missing = companion_path is None
            subtitles.append(
                SubtitleAsset(
                    id=_deterministic_id("s", abs_path),
                    path=abs_path,
                    filename=fpath.name,
                    ext=ext,
                    dir_path=dir_str,
                    clean_title=clean_title,
                    episode_key=ep_key,
                    companion_path=companion_path,
                    companion_missing=companion_missing,
                )
            )
        elif ext in FONT_EXTENSIONS:
            dir_norm = os.path.normcase(dir_str)
            if dir_norm not in seen_font_dirs:
                seen_font_dirs.add(dir_norm)
                font_dirs.append(dir_str)

    for raw_path in paths:
        if not raw_path:
            continue
        p = Path(raw_path)
        if not p.exists():
            continue
        if p.is_file():
            _register_file(p)
        elif p.is_dir():
            _collect_neighbor_font_dirs(p, seen_font_dirs, font_dirs)
            for current_root, _dirs, files in os.walk(p):
                root_path = Path(current_root)
                if root_path.name.casefold() in ("fonts", "font"):
                    dir_norm = os.path.normcase(str(root_path.resolve()))
                    if dir_norm not in seen_font_dirs:
                        seen_font_dirs.add(dir_norm)
                        font_dirs.append(str(root_path.resolve()))
                for fname in sorted(files):
                    _register_file(root_path / fname)

    fonts, _index = scan_font_directories(font_dirs)

    videos.sort(key=lambda v: os.path.normcase(v.path))
    subtitles.sort(key=lambda s: os.path.normcase(s.path))
    fonts.sort(key=lambda f: os.path.normcase(f.path))

    return ScanInventory(
        videos=videos,
        subtitles=subtitles,
        font_dirs=font_dirs,
        fonts=fonts,
    )