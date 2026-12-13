"""Two-stage episode matching, season/kind isolation, and ambiguous/multi-version resolution."""

from __future__ import annotations

import os
from pathlib import Path

from mkv_hub.contracts import (
    SUBTITLE_FORMAT_PRIORITY,
    EpisodeMatchGroup,
    MatchCandidate,
    MatchReport,
    MediaKind,
    ScanInventory,
    SubtitleAnalysis,
    SubtitleAsset,
    SubtitleBinding,
    VideoAsset,
)
from mkv_hub.sub_engine.analyzer import analyze_subtitle
from mkv_hub.sub_engine.parser import compute_title_similarity, infer_title_from_dir

_KIND_SORT_ORDER: dict[MediaKind, int] = {
    "episode": 0,
    "movie": 1,
    "special": 2,
    "ncop": 3,
    "nced": 4,
    "pv": 5,
    "menu": 6,
    "unknown": 7,
}

_FORMAT_RANK: dict[str, int] = {
    ext: idx for idx, ext in enumerate(SUBTITLE_FORMAT_PRIORITY)
}


def _episode_sort_key(ep: str | None) -> tuple[int, float, str]:
    if not ep:
        return (1, 0.0, "")
    try:
        return (0, float(ep), ep)
    except ValueError:
        return (0, 0.0, ep)


def _video_sort_key(video: VideoAsset) -> tuple[int, int, tuple[int, float, str], int, str]:
    ek = video.episode_key
    return (
        _KIND_SORT_ORDER.get(ek.kind, 7),
        ek.season or 0,
        _episode_sort_key(ek.episode),
        ek.version or 0,
        video.filename.casefold(),
    )


def _same_dir(dir_a: str, dir_b: str) -> bool:
    return os.path.normcase(dir_a) == os.path.normcase(dir_b)


_SUB_DIR_NAMES: frozenset[str] = frozenset({"subs", "sub", "subtitles", "subtitle"})


def _near_dir(dir_a: str, dir_b: str) -> bool:
    if _same_dir(dir_a, dir_b):
        return True
    pa = Path(dir_a)
    pb = Path(dir_b)
    if (
        os.path.normcase(str(pa.parent)) == os.path.normcase(str(pb))
        or os.path.normcase(str(pb.parent)) == os.path.normcase(str(pa))
    ):
        return True
    # Allow sibling generic subtitle folder (e.g. Show/Videos/ vs Show/Subs/)
    if (
        (pa.name.casefold() in _SUB_DIR_NAMES or pb.name.casefold() in _SUB_DIR_NAMES)
        and os.path.normcase(str(pa.parent)) == os.path.normcase(str(pb.parent))
    ):
        return True
    return False


def _is_disc_video(vid: VideoAsset) -> bool:
    return vid.source_type in ("bdmv", "iso") or vid.group_key.startswith(
        ("bdmv::", "iso::")
    )


def _group_videos(videos: list[VideoAsset]) -> list[EpisodeMatchGroup]:
    """Cluster videos into EpisodeMatchGroups by title and explicit season."""
    by_base: dict[str, list[VideoAsset]] = {}
    for vid in videos:
        if _is_disc_video(vid):
            base = vid.group_key
        else:
            base = vid.group_key.split("::s", 1)[0]
        by_base.setdefault(base, []).append(vid)

    buckets: dict[str, list[VideoAsset]] = {}
    for base, base_videos in by_base.items():
        if base.startswith(("bdmv::", "iso::")) or any(
            _is_disc_video(v) for v in base_videos
        ):
            buckets.setdefault(base, []).extend(base_videos)
            continue
        explicit_seasons = {
            v.episode_key.season
            for v in base_videos
            if v.episode_key.season is not None and v.episode_key.season > 0
        }
        if len(explicit_seasons) <= 1:
            # Merge un-seasoned videos and single season under one unified key
            canonical_key = (
                f"{base}::s{next(iter(explicit_seasons)):02d}"
                if explicit_seasons
                else base
            )
            buckets.setdefault(canonical_key, []).extend(base_videos)
        else:
            for v in base_videos:
                buckets.setdefault(v.group_key, []).append(v)

    groups: list[EpisodeMatchGroup] = []
    for gkey in sorted(buckets.keys()):
        vids = sorted(buckets[gkey], key=_video_sort_key)
        sample = vids[0]
        if _is_disc_video(sample) or gkey.startswith(("bdmv::", "iso::")):
            gname = (
                sample.project_name
                or sample.clean_title
                or infer_title_from_dir(sample.dir_path)
                or "BluRay"
            )
        else:
            base_name = sample.clean_title or infer_title_from_dir(sample.dir_path) or gkey
            if "::s" in gkey:
                s_suffix = gkey.split("::s", 1)[1]
                gname = f"{base_name} S{s_suffix}"
            else:
                gname = base_name
        groups.append(
            EpisodeMatchGroup(
                group_key=gkey,
                group_name=gname,
                videos=vids,
                total_videos=len(vids),
            )
        )
    return groups


def _score_pair(
    sub: SubtitleAsset,
    vid: VideoAsset,
    dir_slot_counts: dict[tuple[str, MediaKind, str | None], int],
    dir_movie_counts: dict[str, int],
    dir_video_counts: dict[str, int] | None = None,
) -> tuple[float, str]:
    if vid.source_type == "bdmv":
        same_dir = _same_dir(sub.dir_path, vid.dir_path)
        is_disc_child = os.path.normcase(str(Path(sub.dir_path).parent)) == os.path.normcase(
            vid.dir_path
        )
        title_sim = max(
            compute_title_similarity(sub.clean_title, vid.clean_title),
            compute_title_similarity(sub.clean_title, infer_title_from_dir(vid.dir_path)),
        )
        if same_dir or is_disc_child:
            score = 0.90 + 0.06 * title_sim + (0.04 if same_dir else 0.02)
            return round(min(1.0, max(0.0, score)), 4), "bdmv_disc_sub"
        if title_sim >= 0.50:
            score = 0.75 + 0.25 * title_sim
            return round(min(1.0, max(0.0, score)), 4), "bdmv_title_match"
        if title_sim >= 0.35:
            return round(min(0.79, max(0.0, 0.75 * title_sim)), 4), "title_fuzzy"
        return 0.0, "title_unrelated"

    if vid.source_type == "iso":
        same_dir = _same_dir(sub.dir_path, vid.dir_path)
        near_dir = _near_dir(sub.dir_path, vid.dir_path)
        title_sim = compute_title_similarity(sub.clean_title, vid.clean_title)
        iso_stem = Path(vid.disc_root).stem.casefold() if vid.disc_root else ""
        stem_match = bool(
            iso_stem and sub.filename.casefold().startswith(iso_stem)
        )
        if same_dir or near_dir:
            if stem_match or title_sim >= 0.50:
                eff_sim = max(title_sim, 0.8 if stem_match else 0.0)
                score = 0.90 + 0.08 * eff_sim
                return round(min(1.0, max(0.0, score)), 4), "iso_disc_sub"
            d_norm = os.path.normcase(vid.dir_path)
            total_in_dir = (dir_video_counts or {}).get(d_norm, 0)
            if dir_movie_counts.get(d_norm, 0) == 1 and total_in_dir == 1:
                score = 0.88 + 0.08 * title_sim
                return round(min(1.0, max(0.0, score)), 4), "iso_single_dir_sub"
            if title_sim >= 0.35:
                return round(min(0.79, max(0.0, 0.75 * title_sim + 0.04)), 4), "title_fuzzy"
            return 0.0, "title_unrelated"
        if title_sim >= 0.50:
            score = 0.75 + 0.25 * title_sim
            return round(min(1.0, max(0.0, score)), 4), "iso_title_match"
        if title_sim >= 0.35:
            return round(min(0.79, max(0.0, 0.75 * title_sim)), 4), "title_fuzzy"
        return 0.0, "title_unrelated"

    sk = sub.episode_key
    vk = vid.episode_key

    # Hard kind isolation: explicit non-unknown kinds must match
    if sk.kind != "unknown" and vk.kind != "unknown" and sk.kind != vk.kind:
        return 0.0, "kind_mismatch"

    # Hard season constraint: conflicting explicit seasons cannot match
    if sk.season is not None and vk.season is not None and sk.season != vk.season:
        return 0.0, "season_mismatch"

    # Hard episode number isolation: conflicting explicit episodes cannot match
    if sk.episode is not None and vk.episode is not None:
        if sk.episode != vk.episode or sk.episode_end != vk.episode_end:
            return 0.0, "episode_mismatch"

    same_dir = _same_dir(sub.dir_path, vid.dir_path)
    near_dir = _near_dir(sub.dir_path, vid.dir_path)
    title_sim = compute_title_similarity(sub.clean_title, vid.clean_title)

    # Check Stage 1 eligibility
    both_numbered = (
        sk.episode is not None
        and vk.episode is not None
        and sk.episode == vk.episode
        and sk.episode_end == vk.episode_end
    )
    unnumbered_special_kind = (
        sk.episode is None
        and vk.episode is None
        and sk.kind == vk.kind
        and sk.kind in ("movie", "special", "ncop", "nced", "pv", "menu")
    )
    single_movie_fallback = (
        vk.kind == "movie"
        and sk.kind in ("movie", "unknown")
        and sk.episode is None
        and near_dir
        and dir_movie_counts.get(os.path.normcase(vid.dir_path), 0) == 1
    )

    if both_numbered or unnumbered_special_kind or single_movie_fallback:
        vid_dir_norm = os.path.normcase(vid.dir_path)
        slot_count = dir_slot_counts.get((vid_dir_norm, vk.kind, vk.episode), 1)

        if sub.clean_title and vid.clean_title:
            if title_sim < 0.20:
                if near_dir and slot_count == 1:
                    # Cross-language title in the same show directory (e.g. Chinese sub + Romaji video)
                    effective_sim = 0.65
                    reason = "episode_match_same_dir"
                elif near_dir:
                    effective_sim = title_sim
                    reason = "episode_match_low_title"
                else:
                    # Different directories and unrelated titles
                    penalized = 0.35 + 0.25 * title_sim
                    return round(penalized, 4), "title_unrelated"
            else:
                effective_sim = title_sim
                reason = "episode_and_title"
        else:
            if near_dir:
                effective_sim = 0.70
                reason = "episode_match_dir"
            else:
                effective_sim = 0.30
                reason = "episode_match_no_title"

        score = 0.75 + 0.25 * effective_sim
        if sk.season is not None and vk.season is not None and sk.season == vk.season:
            score += 0.03
        if same_dir:
            score += 0.04
        elif near_dir:
            score += 0.02

        if sk.version is not None and vk.version is not None:
            if sk.version == vk.version:
                score += 0.03
            else:
                score -= 0.08

        return round(min(1.0, max(0.0, score)), 4), reason

    # Stage 2: No explicit structural key -> fuzzy title fallback capped strictly at 0.79
    if sk.episode is not None and vk.episode is None:
        return 0.0, "episode_missing_on_video"

    base = 0.75 * title_sim
    if same_dir:
        base += 0.04
    elif near_dir:
        base += 0.02
    capped = min(0.79, max(0.0, base))
    return round(capped, 4), "title_fuzzy"


def match_episodes(
    inventory: ScanInventory,
    analyses_by_path: dict[str, SubtitleAnalysis] | None = None,
) -> MatchReport:
    """Group videos, pair subtitles, and return ranked ambiguous candidates."""
    groups = _group_videos(inventory.videos)
    video_to_group: dict[str, EpisodeMatchGroup] = {}
    for grp in groups:
        for vid in grp.videos:
            video_to_group[vid.id] = grp

    # Precompute per-directory slot counts for disambiguation
    dir_slot_counts: dict[tuple[str, MediaKind, str | None], int] = {}
    dir_movie_counts: dict[str, int] = {}
    dir_video_counts: dict[str, int] = {}
    for vid in inventory.videos:
        d_norm = os.path.normcase(vid.dir_path)
        key = (d_norm, vid.episode_key.kind, vid.episode_key.episode)
        dir_slot_counts[key] = dir_slot_counts.get(key, 0) + 1
        dir_video_counts[d_norm] = dir_video_counts.get(d_norm, 0) + 1
        if vid.episode_key.kind == "movie":
            dir_movie_counts[d_norm] = dir_movie_counts.get(d_norm, 0) + 1

    # Analyze all subtitles
    sub_analyses: dict[str, SubtitleAnalysis] = {}
    for sub in inventory.subtitles:
        if analyses_by_path and sub.path in analyses_by_path:
            analysis = analyses_by_path[sub.path]
        else:
            analysis = analyze_subtitle(sub.path)
        if sub.companion_missing and "companion_missing" not in analysis.warnings:
            analysis.warnings.append("companion_missing")
        sub_analyses[sub.id] = analysis

    sub_by_id: dict[str, SubtitleAsset] = {s.id: s for s in inventory.subtitles}
    bindings: list[SubtitleBinding] = []

    for sub in inventory.subtitles:
        analysis = sub_analyses[sub.id]
        candidates: list[MatchCandidate] = []
        best_raw = 0.0

        for vid in inventory.videos:
            score, reason = _score_pair(
                sub, vid, dir_slot_counts, dir_movie_counts, dir_video_counts
            )
            if score > best_raw:
                best_raw = score
            if score >= 0.45:
                candidates.append(
                    MatchCandidate(
                        video_id=vid.id,
                        subtitle_id=sub.id,
                        score=score,
                        reason=reason,
                    )
                )

        candidates.sort(key=lambda c: (-c.score, c.video_id or ""))

        if not candidates:
            bindings.append(
                SubtitleBinding(
                    subtitle_id=sub.id,
                    video_id=None,
                    status="unmatched",
                    score=round(best_raw, 4),
                    recommended_enabled=False,
                    analysis=analysis,
                    candidates=[],
                )
            )
            continue

        best = candidates[0]
        second_score = candidates[1].score if len(candidates) > 1 else 0.0
        if best.score >= 0.85 and (best.score - second_score) >= 0.12:
            status = "confirmed"
        else:
            status = "ambiguous"

        bindings.append(
            SubtitleBinding(
                subtitle_id=sub.id,
                video_id=best.video_id,
                status=status,
                score=best.score,
                recommended_enabled=not sub.companion_missing,
                analysis=analysis,
                candidates=candidates,
            )
        )

    # Multi-version same-language subtitles bound to the same video -> keep highest enabled, mark all ambiguous
    by_vid_lang: dict[tuple[str, str], list[SubtitleBinding]] = {}
    for binding in bindings:
        if binding.video_id is None:
            continue
        key = (binding.video_id, binding.analysis.language_label)
        by_vid_lang.setdefault(key, []).append(binding)

    for (_vid_id, _lang_label), cluster in by_vid_lang.items():
        if len(cluster) < 2:
            continue
        exts = {sub_by_id[b.subtitle_id].ext for b in cluster}
        any_versioned = any(
            sub_by_id[b.subtitle_id].episode_key.version is not None for b in cluster
        )
        if not any_versioned and len(exts) > 1:
            continue

        cluster.sort(
            key=lambda b: (
                sub_by_id[b.subtitle_id].episode_key.version or 1,
                1 if b.status == "confirmed" else 0,
                b.score,
                -_FORMAT_RANK.get(sub_by_id[b.subtitle_id].ext, 99),
                sub_by_id[b.subtitle_id].filename.casefold(),
            ),
            reverse=True,
        )
        for idx, b in enumerate(cluster):
            sub_asset = sub_by_id[b.subtitle_id]
            b.status = "ambiguous"
            b.recommended_enabled = (idx == 0) and (not sub_asset.companion_missing)

    unassigned_subtitles: list[SubtitleBinding] = []
    for binding in bindings:
        if binding.video_id is None:
            unassigned_subtitles.append(binding)
            continue
        grp = video_to_group.get(binding.video_id)
        if grp is None:
            unassigned_subtitles.append(binding)
            continue
        grp.bindings_by_video.setdefault(binding.video_id, []).append(binding)
        if binding.status == "ambiguous":
            grp.pending_subtitles.append(binding)

    for grp in groups:
        grp.matched_count = sum(
            1 for v in grp.videos if grp.bindings_by_video.get(v.id)
        )
        grp.ambiguous_count = len(grp.pending_subtitles)

    return MatchReport(
        inventory=inventory,
        groups=groups,
        unassigned_subtitles=unassigned_subtitles,
    )
