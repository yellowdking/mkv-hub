"""Recursive source scanning for videos, subtitles, companion .sub, and Fonts."""

from __future__ import annotations

import hashlib
import os
import struct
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
_MIN_MAIN_PLAYLIST_BYTES: int = 2 * 1024 * 1024


def parse_mpls_clips(mpls_path: Path) -> list[str] | None:
    """Parse Blu-ray MPLS binary header and return unique play item clip names, or None if invalid."""
    try:
        data = mpls_path.read_bytes()
    except OSError:
        return None
    if len(data) < 16 or data[:4] != b"MPLS":
        return None

    playlist_start = struct.unpack_from(">I", data, 8)[0]
    if playlist_start + 10 > len(data):
        return []

    num_items = struct.unpack_from(">H", data, playlist_start + 6)[0]
    cursor = playlist_start + 10
    clips: list[str] = []
    seen_clips: set[str] = set()

    for _ in range(num_items):
        if cursor + 2 > len(data):
            break
        item_len = struct.unpack_from(">H", data, cursor)[0]
        if cursor + 2 + 5 > len(data):
            break
        clip_raw = data[cursor + 2 : cursor + 7]
        clip_name = clip_raw.decode("ascii", errors="ignore").strip("\x00 ").strip()
        if clip_name:
            key = clip_name.casefold()
            if key not in seen_clips:
                seen_clips.add(key)
                clips.append(clip_name)
        if item_len == 0:
            break
        cursor += 2 + item_len

    return clips


def _find_child_dir(parent: Path, target_lower: str) -> Path | None:
    try:
        for entry in parent.iterdir():
            if entry.is_dir() and entry.name.casefold() == target_lower:
                return entry
    except OSError:
        return None
    return None


def _analyze_bdmv_root(
    bdmv_root: Path,
    analyzed_bdmv_roots: set[str],
    skip_stream_dirs: set[str],
    skip_mpls_files: set[str],
) -> None:
    bdmv_norm = os.path.normcase(str(bdmv_root.resolve()))
    if bdmv_norm in analyzed_bdmv_roots:
        return
    analyzed_bdmv_roots.add(bdmv_norm)

    playlist_dir = _find_child_dir(bdmv_root, "playlist")
    if playlist_dir is None:
        return

    try:
        mpls_files = sorted(
            f for f in playlist_dir.iterdir() if f.is_file() and f.suffix.casefold() == ".mpls"
        )
    except OSError:
        return
    if not mpls_files:
        return

    stream_dir = _find_child_dir(bdmv_root, "stream")
    stream_sizes: dict[str, int] = {}
    if stream_dir is not None:
        skip_stream_dirs.add(os.path.normcase(str(stream_dir.resolve())))
        try:
            for entry in stream_dir.iterdir():
                if entry.is_file() and entry.suffix.casefold() == ".m2ts":
                    try:
                        stream_sizes[entry.stem.casefold()] = entry.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass

    valid_playlists: list[tuple[str, int]] = []
    for mpls_file in mpls_files:
        mpls_norm = os.path.normcase(str(mpls_file.resolve()))
        clips = parse_mpls_clips(mpls_file)
        if clips is None:
            skip_mpls_files.add(mpls_norm)
            continue
        total_size = sum(stream_sizes.get(clip.casefold(), 0) for clip in clips)
        valid_playlists.append((mpls_norm, total_size))

    if any(sz >= _MIN_MAIN_PLAYLIST_BYTES for _, sz in valid_playlists):
        for mpls_norm, sz in valid_playlists:
            if sz < _MIN_MAIN_PLAYLIST_BYTES:
                skip_mpls_files.add(mpls_norm)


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
    analyzed_bdmv_roots: set[str] = set()
    skip_stream_dirs: set[str] = set()
    skip_mpls_files: set[str] = set()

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
        if norm in skip_mpls_files:
            return
        if ext == ".m2ts" and os.path.normcase(dir_str) in skip_stream_dirs:
            return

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
            if p.name.casefold() in ("playlist", "stream") and p.parent.name.casefold() == "bdmv":
                _analyze_bdmv_root(
                    p.parent, analyzed_bdmv_roots, skip_stream_dirs, skip_mpls_files
                )
            _collect_neighbor_font_dirs(p, seen_font_dirs, font_dirs)
            for current_root, _dirs, files in os.walk(p):
                root_path = Path(current_root)
                if root_path.name.casefold() == "bdmv":
                    _analyze_bdmv_root(
                        root_path, analyzed_bdmv_roots, skip_stream_dirs, skip_mpls_files
                    )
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
