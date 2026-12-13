"""Recursive source scanning for videos, collapsed BDMV discs, subtitles, and Fonts."""

from __future__ import annotations

import hashlib
import html
import os
import re
import struct
from pathlib import Path

from mkv_hub.contracts import (
    FONT_EXTENSIONS,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    BdmvPlaylistInfo,
    EpisodeKey,
    ScanInventory,
    SubtitleAsset,
    VideoAsset,
)
from mkv_hub.iso_reader import make_iso_ref, open_iso_fs
from mkv_hub.sub_engine.fonts import scan_font_directories
from mkv_hub.sub_engine.parser import build_video_group_key, parse_media_filename

_FONT_DIR_NAMES: tuple[str, ...] = ("Fonts", "fonts", "Font", "font")
_MIN_MAIN_PLAYLIST_BYTES: int = 2 * 1024 * 1024
_MIN_MAIN_PLAYLIST_SECONDS: float = 60.0
_MAX_CANDIDATE_PLAYLISTS: int = 20

_BDMV_PRUNE_DIRS: frozenset[str] = frozenset(
    {"backup", "auxdata", "bdjo", "clipinf", "jar", "meta", "stream", "playlist"}
)
_GENERIC_DISC_NAMES: frozenset[str] = frozenset(
    {"", "bdmv", "media", "input", "output", "disc", "bluray", "blu-ray"}
)
_BDMT_NAME_RE = re.compile(r"<di:name[^>]*>(.*?)</di:name>", re.I | re.S)


def parse_mpls_clips(mpls_path: Path) -> list[str] | None:
    """Parse Blu-ray MPLS binary header and return unique play item clip names, or None if invalid."""
    try:
        data = mpls_path.read_bytes()
    except OSError:
        return None
    if len(data) < 16 or data[:4] != b"MPLS":
        return None

    playlist_start = struct.unpack_from(">I", data, 8)[0]
    if playlist_start == 0 or playlist_start + 10 > len(data):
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


def parse_mpls_info_bytes(
    data: bytes,
    playlist_name: str,
    playlist_path: str,
    stream_sizes: dict[str, int] | None = None,
) -> BdmvPlaylistInfo | None:
    """Parse Blu-ray MPLS binary PlayItems, IN/OUT duration, PlaylistMark chapters, and score."""
    if len(data) < 20 or data[:4] != b"MPLS":
        return None

    playlist_start = struct.unpack_from(">I", data, 8)[0]
    playlist_mark_start = struct.unpack_from(">I", data, 12)[0]

    unique_clips: list[str] = []
    seen_clips: set[str] = set()
    item_records: list[tuple[float, bool]] = []
    num_items = 0

    if playlist_start > 0 and playlist_start + 10 <= len(data):
        num_items = struct.unpack_from(">H", data, playlist_start + 6)[0]
        cursor = playlist_start + 10
        for _ in range(num_items):
            if cursor + 2 > len(data):
                break
            item_len = struct.unpack_from(">H", data, cursor)[0]
            item_start = cursor + 2
            if item_start + 5 > len(data):
                break

            clip_raw = data[item_start : item_start + 5]
            clip_name = clip_raw.decode("ascii", errors="ignore").strip("\x00 ").strip()

            item_dur = 0.0
            if item_len >= 20 and item_start + 20 <= len(data):
                in_time, out_time = struct.unpack_from(">II", data, item_start + 12)
                if out_time > in_time:
                    item_dur = (out_time - in_time) / 45000.0

            if clip_name:
                key = clip_name.casefold()
                is_first = key not in seen_clips
                if is_first:
                    seen_clips.add(key)
                    unique_clips.append(clip_name)
                item_records.append((item_dur, is_first))

            if item_len == 0:
                break
            cursor = item_start + item_len

    sizes = stream_sizes or {}
    size_bytes = sum(sizes.get(clip.casefold(), 0) for clip in unique_clips)

    is_looping_fake = num_items >= 4 and num_items > len(unique_clips) * 3
    if is_looping_fake:
        duration_seconds = sum(dur for dur, is_first in item_records if is_first)
    else:
        duration_seconds = sum(dur for dur, _is_first in item_records)

    chapter_count = 0
    if playlist_mark_start > 0 and playlist_mark_start + 6 <= len(data):
        mark_count = struct.unpack_from(">H", data, playlist_mark_start + 4)[0]
        mc = playlist_mark_start + 6
        for _ in range(mark_count):
            if mc + 14 > len(data):
                break
            if data[mc + 1] == 1:
                chapter_count += 1
            mc += 14

    feature_score = int(duration_seconds) * 1000 + size_bytes + chapter_count * 100

    return BdmvPlaylistInfo(
        playlist_name=playlist_name,
        playlist_path=playlist_path,
        duration_seconds=round(duration_seconds, 3),
        size_bytes=size_bytes,
        chapter_count=chapter_count,
        clip_names=unique_clips,
        feature_score=feature_score,
        is_main_feature=False,
    )


def parse_mpls_info(
    mpls_path: Path,
    stream_sizes: dict[str, int] | None = None,
) -> BdmvPlaylistInfo | None:
    """Parse Blu-ray MPLS binary PlayItems, IN/OUT duration, PlaylistMark chapters, and score."""
    try:
        data = mpls_path.read_bytes()
    except OSError:
        return None
    return parse_mpls_info_bytes(
        data,
        playlist_name=mpls_path.name,
        playlist_path=str(mpls_path.resolve()),
        stream_sizes=stream_sizes,
    )


def _find_child_dir(parent: Path, target_lower: str) -> Path | None:
    try:
        for entry in parent.iterdir():
            if entry.is_dir() and entry.name.casefold() == target_lower:
                return entry
    except OSError:
        return None
    return None


def _find_enclosing_bdmv_root(path: Path) -> Path | None:
    """Return the enclosing .../BDMV directory if path is at or inside a BDMV tree."""
    resolved = path.resolve()
    parts = resolved.parts
    for idx, part in enumerate(parts):
        if part.casefold() == "bdmv":
            candidate = Path(*parts[: idx + 1])
            if candidate.is_dir():
                return candidate
    return None


def _parse_bdmt_title_text(text: str) -> str:
    m = _BDMT_NAME_RE.search(text)
    if m:
        return html.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
    return ""


def _read_bdmt_disc_title(bdmv_root: Path) -> str:
    meta_dir = _find_child_dir(bdmv_root, "meta")
    if meta_dir is None:
        return ""
    dl_dir = _find_child_dir(meta_dir, "dl")
    if dl_dir is None:
        return ""
    try:
        xml_files = sorted(
            f
            for f in dl_dir.iterdir()
            if f.is_file()
            and f.name.casefold().startswith("bdmt_")
            and f.suffix.casefold() == ".xml"
        )
    except OSError:
        return ""
    for xml_file in xml_files:
        try:
            text = xml_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        title = _parse_bdmt_title_text(text)
        if title:
            return title
    return ""


def _rank_bdmv_playlists(
    parsed_playlists: list[BdmvPlaylistInfo],
) -> list[BdmvPlaylistInfo]:
    parsed_playlists.sort(
        key=lambda pl: (-pl.feature_score, pl.playlist_name.casefold(), pl.playlist_name)
    )

    def _meets_feature_threshold(pl: BdmvPlaylistInfo) -> bool:
        return (
            pl.size_bytes >= _MIN_MAIN_PLAYLIST_BYTES
            or pl.duration_seconds >= _MIN_MAIN_PLAYLIST_SECONDS
        )

    if any(_meets_feature_threshold(pl) for pl in parsed_playlists):
        candidates = [pl for pl in parsed_playlists if _meets_feature_threshold(pl)]
        if not candidates:
            candidates = [parsed_playlists[0]]
    else:
        candidates = list(parsed_playlists)

    candidates = candidates[:_MAX_CANDIDATE_PLAYLISTS]
    for idx, pl in enumerate(candidates):
        pl.is_main_feature = idx == 0
    return candidates


def _resolve_bdmv_project_name(bdmv_root: Path, disc_dir: Path) -> str:
    raw_name = disc_dir.name.strip()
    if raw_name and raw_name.casefold() not in _GENERIC_DISC_NAMES:
        return raw_name
    bdmt_title = _read_bdmt_disc_title(bdmv_root)
    if bdmt_title:
        return bdmt_title
    return raw_name or "BluRay"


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


def _is_inside_bdmv_or_cert_backup(fpath: Path) -> bool:
    parts_low = [part.casefold() for part in fpath.parts]
    if "bdmv" in parts_low:
        return True
    for idx, part in enumerate(parts_low[:-1]):
        if part == "certificate" and parts_low[idx + 1] == "backup":
            return True
    return False


def scan_sources(paths: list[str]) -> ScanInventory:
    """Scan files and directories into videos (collapsing BDMV discs), subtitles, and fonts."""
    videos: list[VideoAsset] = []
    subtitles: list[SubtitleAsset] = []
    font_dirs: list[str] = []

    seen_files: set[str] = set()
    seen_font_dirs: set[str] = set()
    analyzed_bdmv_roots: set[str] = set()
    analyzed_iso_paths: set[str] = set()

    def _register_bdmv_disc(bdmv_root: Path) -> None:
        bdmv_resolved = bdmv_root.resolve()
        bdmv_norm = os.path.normcase(str(bdmv_resolved))
        if bdmv_norm in analyzed_bdmv_roots:
            return
        analyzed_bdmv_roots.add(bdmv_norm)

        playlist_dir = _find_child_dir(bdmv_resolved, "playlist")
        if playlist_dir is None:
            return

        try:
            mpls_files = sorted(
                f
                for f in playlist_dir.iterdir()
                if f.is_file() and f.suffix.casefold() == ".mpls"
            )
        except OSError:
            return
        if not mpls_files:
            return

        stream_dir = _find_child_dir(bdmv_resolved, "stream")
        stream_sizes: dict[str, int] = {}
        if stream_dir is not None:
            try:
                for entry in stream_dir.iterdir():
                    if entry.is_file() and entry.suffix.casefold() == ".m2ts":
                        try:
                            stream_sizes[entry.stem.casefold()] = entry.stat().st_size
                        except OSError:
                            pass
            except OSError:
                pass

        parsed_playlists: list[BdmvPlaylistInfo] = []
        for mpls_file in mpls_files:
            info = parse_mpls_info(mpls_file, stream_sizes)
            if info is not None:
                parsed_playlists.append(info)

        if not parsed_playlists:
            return

        candidates = _rank_bdmv_playlists(parsed_playlists)

        main_pl = candidates[0]
        disc_dir = bdmv_resolved.parent
        disc_resolved = str(disc_dir.resolve())
        project_name = _resolve_bdmv_project_name(bdmv_resolved, disc_dir)

        _collect_neighbor_font_dirs(disc_dir, seen_font_dirs, font_dirs)

        videos.append(
            VideoAsset(
                id=_deterministic_id("v", disc_resolved),
                path=main_pl.playlist_path,
                filename=project_name,
                dir_path=disc_resolved,
                group_key=f"bdmv::{os.path.normcase(disc_resolved)}",
                clean_title=project_name,
                episode_key=EpisodeKey(kind="movie"),
                source_type="bdmv",
                project_name=project_name,
                disc_root=disc_resolved,
                playlist_name=main_pl.playlist_name,
                duration_seconds=main_pl.duration_seconds,
                size_bytes=main_pl.size_bytes,
                chapter_count=main_pl.chapter_count,
                playlists=candidates,
            )
        )

    def _register_iso_disc(iso_path: Path) -> None:
        resolved = iso_path.resolve()
        if _is_inside_bdmv_or_cert_backup(resolved):
            return
        iso_resolved = str(resolved)
        iso_norm = os.path.normcase(iso_resolved)
        if iso_norm in analyzed_iso_paths:
            return
        analyzed_iso_paths.add(iso_norm)

        try:
            iso_size = resolved.stat().st_size
        except OSError:
            iso_size = 0

        try:
            fs = open_iso_fs(resolved)
        except (OSError, RuntimeError, ValueError):
            return

        with fs:
            pl_rel = fs.resolve_path(("BDMV", "PLAYLIST"))
            if pl_rel is None:
                return

            mpls_names = sorted(
                (
                    name
                    for name, is_dir in fs.list_dir(pl_rel)
                    if not is_dir and name.casefold().endswith(".mpls")
                ),
                key=lambda n: n.casefold(),
            )
            if not mpls_names:
                return

            stream_sizes: dict[str, int] = {}
            stream_rel = fs.resolve_path(("BDMV", "STREAM"))
            if stream_rel is not None:
                for name, is_dir in fs.list_dir(stream_rel):
                    if not is_dir and name.casefold().endswith(".m2ts"):
                        try:
                            stream_sizes[Path(name).stem.casefold()] = fs.file_size(
                                f"{stream_rel}/{name}"
                            )
                        except OSError:
                            pass

            parsed_playlists: list[BdmvPlaylistInfo] = []
            for mpls_name in mpls_names:
                inner_mpls = f"{pl_rel}/{mpls_name}"
                try:
                    data = fs.read_bytes(inner_mpls)
                except OSError:
                    continue
                info = parse_mpls_info_bytes(
                    data,
                    playlist_name=mpls_name,
                    playlist_path=make_iso_ref(iso_resolved, inner_mpls),
                    stream_sizes=stream_sizes,
                )
                if info is not None:
                    parsed_playlists.append(info)

            if not parsed_playlists:
                return

            candidates = _rank_bdmv_playlists(parsed_playlists)
            main_pl = candidates[0]

            raw_stem = resolved.stem.strip()
            if raw_stem and raw_stem.casefold() not in _GENERIC_DISC_NAMES:
                project_name = raw_stem
            else:
                project_name = ""
                dl_rel = fs.resolve_path(("BDMV", "META", "DL"))
                if dl_rel is not None:
                    xml_names = sorted(
                        name
                        for name, is_dir in fs.list_dir(dl_rel)
                        if not is_dir
                        and name.casefold().startswith("bdmt_")
                        and name.casefold().endswith(".xml")
                    )
                    for xml_name in xml_names:
                        try:
                            xml_text = fs.read_bytes(f"{dl_rel}/{xml_name}").decode(
                                "utf-8", errors="replace"
                            )
                        except OSError:
                            continue
                        title = _parse_bdmt_title_text(xml_text)
                        if title:
                            project_name = title
                            break
                if not project_name:
                    project_name = fs.volume_id().strip() or raw_stem or "BluRay"

        parent_str = str(resolved.parent)
        _collect_neighbor_font_dirs(resolved.parent, seen_font_dirs, font_dirs)

        videos.append(
            VideoAsset(
                id=_deterministic_id("v", iso_resolved),
                path=main_pl.playlist_path,
                filename=project_name,
                dir_path=parent_str,
                group_key=f"iso::{iso_norm}",
                clean_title=project_name,
                episode_key=EpisodeKey(kind="movie"),
                source_type="iso",
                project_name=project_name,
                disc_root=iso_resolved,
                playlist_name=main_pl.playlist_name,
                duration_seconds=main_pl.duration_seconds,
                size_bytes=main_pl.size_bytes or iso_size,
                chapter_count=main_pl.chapter_count,
                playlists=candidates,
            )
        )

    def _register_file(fpath: Path) -> None:
        if not fpath.is_file():
            return
        resolved = fpath.resolve()
        if _is_inside_bdmv_or_cert_backup(resolved):
            return

        abs_path = str(resolved)
        norm = os.path.normcase(abs_path)
        if norm in seen_files:
            return
        seen_files.add(norm)

        ext = resolved.suffix.lower()
        if ext == ".iso":
            _register_iso_disc(resolved)
            return
        dir_str = str(resolved.parent)

        _collect_neighbor_font_dirs(resolved.parent, seen_font_dirs, font_dirs)

        if ext in VIDEO_EXTENSIONS:
            clean_title, ep_key = parse_media_filename(resolved.name, dir_str)
            group_key, _group_name = build_video_group_key(clean_title, ep_key, dir_str)
            try:
                fsize = resolved.stat().st_size
            except OSError:
                fsize = 0
            project_name = resolved.parent.name or clean_title
            videos.append(
                VideoAsset(
                    id=_deterministic_id("v", abs_path),
                    path=abs_path,
                    filename=resolved.name,
                    dir_path=dir_str,
                    group_key=group_key,
                    clean_title=clean_title,
                    episode_key=ep_key,
                    source_type="file",
                    project_name=project_name,
                    size_bytes=fsize,
                )
            )
        elif ext in SUBTITLE_EXTENSIONS:
            clean_title, ep_key = parse_media_filename(resolved.name, dir_str)
            companion_path: str | None = None
            companion_missing = False
            if ext == ".idx":
                companion_path = _find_companion_sub(resolved)
                companion_missing = companion_path is None
            subtitles.append(
                SubtitleAsset(
                    id=_deterministic_id("s", abs_path),
                    path=abs_path,
                    filename=resolved.name,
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

        enclosing_bdmv = _find_enclosing_bdmv_root(p)
        if enclosing_bdmv is not None:
            _register_bdmv_disc(enclosing_bdmv)
            continue

        if p.is_file():
            _register_file(p)
        elif p.is_dir():
            _collect_neighbor_font_dirs(p, seen_font_dirs, font_dirs)
            for current_root, dirs, files in os.walk(p):
                root_path = Path(current_root)
                root_lower = root_path.name.casefold()

                if root_lower == "bdmv":
                    _register_bdmv_disc(root_path)
                    dirs[:] = [d for d in dirs if d.casefold() not in _BDMV_PRUNE_DIRS]
                    continue

                if root_lower == "certificate":
                    dirs[:] = [d for d in dirs if d.casefold() != "backup"]

                bdmv_children = [d for d in dirs if d.casefold() == "bdmv"]
                for bdmv_child in bdmv_children:
                    _register_bdmv_disc(root_path / bdmv_child)
                if bdmv_children:
                    dirs[:] = [d for d in dirs if d.casefold() != "bdmv"]

                if root_lower in ("fonts", "font"):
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
