"""Tests for MuxCore planning, default/forced rules, group policy, and MuxQueueManager."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from mkv_hub.contracts import (
    EmbeddedTrack,
    EncodingResult,
    EpisodeOverride,
    FontAsset,
    FontResolution,
    MediaProbeResult,
    MuxCorePort,
    MuxPreset,
    ScanInventory,
    SubtitleAnalysis,
    SubtitleAsset,
    SubtitleBinding,
    TrackOverride,
    VideoAsset,
)
from mkv_hub.mux_core import FakeMuxBackend, MuxCore, MuxQueueManager


def _video(vid: str, filename: str, dir_path: str) -> VideoAsset:
    return VideoAsset(
        id=vid,
        path=str(Path(dir_path) / filename),
        filename=filename,
        dir_path=dir_path,
        group_key="anime-group",
        clean_title="Anime",
    )


def _binding(
    sub_id: str,
    video_id: str | None,
    path: str,
    label: str,
    *,
    recommended: bool = True,
    score: float = 0.95,
    encoding: str = "utf-8",
    needs_transcode: bool = False,
    is_effects: bool = False,
    fonts: list[str] | None = None,
) -> SubtitleBinding:
    ext = Path(path).suffix.lower()
    return SubtitleBinding(
        subtitle_id=sub_id,
        video_id=video_id,
        status="confirmed" if video_id else "unmatched",
        score=score,
        recommended_enabled=recommended,
        analysis=SubtitleAnalysis(
            path=path,
            ext=ext,
            encoding=EncodingResult(
                encoding=encoding,
                needs_transcode=needs_transcode,
            ),
            language_label=label,
            bcp47="und",
            iso639_2="und",
            is_effects_only=is_effects,
            referenced_fonts=list(fonts or []),
        ),
    )


class _StubSubEngine:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def scan_sources(self, paths: list[str]) -> ScanInventory:
        raise NotImplementedError

    def detect_encoding(self, file_path: str) -> EncodingResult:
        raise NotImplementedError

    def analyze_subtitle(
        self, file_path: str, *, encoding: str | None = None
    ) -> SubtitleAnalysis:
        raise NotImplementedError

    def match_episodes(self, inventory: ScanInventory):
        raise NotImplementedError

    def resolve_font_dependencies(
        self, sub_paths: list[str], font_dirs: list[str]
    ) -> FontResolution:
        self.calls.append(list(sub_paths))
        attached = [f"fonts/{Path(p).stem}.ttf" for p in sub_paths]
        return FontResolution(attached_fonts=attached, missing_fonts=[])


class MuxCorePlannerTest(unittest.TestCase):
    def test_protocol_conformance(self) -> None:
        core = MuxCore(FakeMuxBackend())
        self.assertIsInstance(core, MuxCorePort)

    def test_default_priority_format_tiebreak_and_exclusivity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            v = _video("v1", "Ep01.mkv", tmp)
            probe = MediaProbeResult(
                path=v.path,
                tracks=[
                    EmbeddedTrack(0, "video", "HEVC", is_default=True),
                    EmbeddedTrack(1, "audio", "AAC", "jpn", "日语", is_default=True),
                    EmbeddedTrack(2, "subtitle", "ASS", "eng", "英语", is_default=True),
                ],
            )
            inv = ScanInventory(
                videos=[v],
                subtitles=[
                    SubtitleAsset("s_srt", str(Path(tmp) / "ep01.scjp.srt"), "ep01.scjp.srt", ".srt", tmp, "ep01"),
                    SubtitleAsset("s_ass", str(Path(tmp) / "ep01.scjp.ass"), "ep01.scjp.ass", ".ass", tmp, "ep01"),
                    SubtitleAsset("s_chs", str(Path(tmp) / "ep01.chs.ass"), "ep01.chs.ass", ".ass", tmp, "ep01"),
                ],
            )
            bindings = [
                _binding("s_srt", "v1", inv.subtitles[0].path, "双语"),
                _binding("s_ass", "v1", inv.subtitles[1].path, "双语"),
                _binding("s_chs", "v1", inv.subtitles[2].path, "简体"),
            ]
            core = MuxCore(FakeMuxBackend())
            preset = MuxPreset(
                id="p1",
                name="双语优先",
                keep_original_subs=True,
                default_priority_key="双语优先",
            )
            plan = core.build_episode_plan(v, probe, bindings, inv, preset)

            defaults = [t for t in plan.tracks if t.track_type == "subtitle" and t.is_default]
            self.assertEqual(len(defaults), 1)
            self.assertEqual(defaults[0].track_key, "ext:s_ass")
            # Embedded subtitle default was cleared because external subtitle took over.
            emb_sub = next(t for t in plan.tracks if t.track_key == "emb:subtitle:2")
            self.assertFalse(emb_sub.is_default)

            # Switch preset to 简体优先 -> s_chs wins.
            preset_chs = MuxPreset(
                id="p2",
                name="简体优先",
                keep_original_subs=True,
                default_priority_key="简体优先",
            )
            plan_chs = core.build_episode_plan(v, probe, bindings, inv, preset_chs)
            defaults_chs = [
                t for t in plan_chs.tracks if t.track_type == "subtitle" and t.is_default
            ]
            self.assertEqual(len(defaults_chs), 1)
            self.assertEqual(defaults_chs[0].track_key, "ext:s_chs")

            # Switch preset to 原样保留 -> preserves existing embedded default without language re-ranking.
            preset_keep = MuxPreset(
                id="p3",
                name="原样保留",
                keep_original_subs=True,
                default_priority_key="原样保留",
            )
            plan_keep = core.build_episode_plan(v, probe, bindings, inv, preset_keep)
            defaults_keep = [
                t for t in plan_keep.tracks if t.track_type == "subtitle" and t.is_default
            ]
            self.assertEqual(len(defaults_keep), 1)
            self.assertEqual(defaults_keep[0].track_key, "emb:subtitle:2")

    def test_effects_track_default_and_forced_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            v = _video("v1", "Ep01.mkv", tmp)
            probe = MediaProbeResult(
                path=v.path,
                tracks=[
                    EmbeddedTrack(0, "video", "HEVC", is_default=True),
                    EmbeddedTrack(1, "audio", "AAC", "jpn", "日语", is_default=True),
                ],
            )
            fx_path = str(Path(tmp) / "ep01.fx.ass")
            sc_path = str(Path(tmp) / "ep01.chs.ass")
            inv = ScanInventory(
                videos=[v],
                subtitles=[
                    SubtitleAsset("s_fx", fx_path, "ep01.fx.ass", ".ass", tmp, "ep01"),
                    SubtitleAsset("s_sc", sc_path, "ep01.chs.ass", ".ass", tmp, "ep01"),
                ],
            )
            core = MuxCore(FakeMuxBackend())
            preset = MuxPreset(id="default", name="默认")

            # Only 1 effects track in episode -> Forced=True, Default=True.
            plan_only_fx = core.build_episode_plan(
                v,
                probe,
                [_binding("s_fx", "v1", fx_path, "特效", is_effects=True)],
                inv,
                preset,
            )
            fx_track = next(t for t in plan_only_fx.tracks if t.track_key == "ext:s_fx")
            self.assertTrue(fx_track.is_forced)
            self.assertTrue(fx_track.is_default)

            # Effects track + dialogue track -> Forced=True, Default=False on effects.
            plan_with_dlg = core.build_episode_plan(
                v,
                probe,
                [
                    _binding("s_fx", "v1", fx_path, "特效", is_effects=True),
                    _binding("s_sc", "v1", sc_path, "简体"),
                ],
                inv,
                preset,
            )
            fx_track2 = next(t for t in plan_with_dlg.tracks if t.track_key == "ext:s_fx")
            sc_track2 = next(t for t in plan_with_dlg.tracks if t.track_key == "ext:s_sc")
            self.assertTrue(fx_track2.is_forced)
            self.assertFalse(fx_track2.is_default)
            self.assertTrue(sc_track2.is_default)

    def test_no_external_retained_keeps_embedded_default_converged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            v = _video("v1", "Ep01.mkv", tmp)
            probe = MediaProbeResult(
                path=v.path,
                tracks=[
                    EmbeddedTrack(0, "video", "HEVC", is_default=True),
                    EmbeddedTrack(1, "subtitle", "ASS", "chi", "简体", is_default=True),
                    EmbeddedTrack(2, "subtitle", "ASS", "jpn", "日语", is_default=True),
                ],
            )
            inv = ScanInventory(videos=[v])
            core = MuxCore(FakeMuxBackend())
            preset = MuxPreset(id="default", name="默认", keep_original_subs=True)

            plan = core.build_episode_plan(v, probe, [], inv, preset)
            emb_defaults = [
                t for t in plan.tracks if t.track_type == "subtitle" and t.is_default
            ]
            self.assertEqual(len(emb_defaults), 1)
            self.assertEqual(emb_defaults[0].track_key, "emb:subtitle:1")

    def test_overrides_fonts_missing_idx_transcode_and_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            v_file = Path(tmp) / "Ep01.mkv"
            v_file.write_bytes(b"video")
            v = _video("v1", "Ep01.mkv", tmp)
            probe = MediaProbeResult(path=v.path, tracks=[EmbeddedTrack(0, "video", "HEVC")])

            ass1 = str(Path(tmp) / "ep01.chs.ass")
            ass2 = str(Path(tmp) / "ep01.cht.ass")
            idx_missing = str(Path(tmp) / "ep01.idx")
            unmatched_ass = str(Path(tmp) / "manual.ass")

            inv = ScanInventory(
                videos=[v],
                subtitles=[
                    SubtitleAsset("s1", ass1, "ep01.chs.ass", ".ass", tmp, "ep01"),
                    SubtitleAsset("s2", ass2, "ep01.cht.ass", ".ass", tmp, "ep01"),
                    SubtitleAsset(
                        "s3",
                        idx_missing,
                        "ep01.idx",
                        ".idx",
                        tmp,
                        "ep01",
                        companion_missing=True,
                    ),
                    SubtitleAsset("s4", unmatched_ass, "manual.ass", ".ass", tmp, "manual"),
                ],
                fonts=[
                    FontAsset(str(Path(tmp) / "FZLanTing.ttf"), "FZLanTing.ttf", ["FZLanTing"]),
                ],
            )
            bindings = [
                _binding("s1", "v1", ass1, "简体", encoding="gb18030", needs_transcode=True, fonts=["FZLanTing"]),
                _binding("s2", "v1", ass2, "繁体", encoding="utf-8", needs_transcode=False, fonts=["MissingFont"]),
                _binding("s3", "v1", idx_missing, "英语", recommended=True),
                _binding("s4", None, unmatched_ass, "双语", recommended=False, fonts=["FZLanTing"]),
            ]
            override = EpisodeOverride(
                video_id="v1",
                subtitle_video_overrides={"s4": "v1"},
                track_overrides={
                    "ext:s2": TrackOverride(enabled=False),
                    "ext:s3": TrackOverride(enabled=True),  # Cannot enable missing .sub
                    "ext:s4": TrackOverride(track_name="手动绑定", is_default=True),
                },
            )
            sub_engine = _StubSubEngine()
            core = MuxCore(FakeMuxBackend())
            # Default preset has attach_fonts=False -> zero font resolution calls by default.
            default_preset = MuxPreset(id="default", name="默认")
            plan_no_fonts = core.build_episode_plan(
                v, probe, bindings, inv, default_preset, override=override, sub_engine=sub_engine
            )
            self.assertEqual(plan_no_fonts.attached_fonts, [])
            self.assertEqual(sub_engine.calls, [])

            preset = MuxPreset(id="default", name="默认", attach_fonts=True)

            plan = core.build_episode_plan(
                v, probe, bindings, inv, preset, override=override, sub_engine=sub_engine
            )
            self.assertTrue(plan.duplicate_conflict)

            t_s1 = next(t for t in plan.tracks if t.track_key == "ext:s1")
            t_s2 = next(t for t in plan.tracks if t.track_key == "ext:s2")
            t_s3 = next(t for t in plan.tracks if t.track_key == "ext:s3")
            t_s4 = next(t for t in plan.tracks if t.track_key == "ext:s4")

            self.assertTrue(t_s1.needs_transcode)
            self.assertFalse(t_s2.enabled)
            self.assertFalse(t_s3.enabled)
            self.assertEqual(t_s3.disabled_reason, "缺少 .sub")
            self.assertTrue(t_s4.enabled)
            self.assertEqual(t_s4.track_name, "手动绑定")
            self.assertTrue(t_s4.is_default)
            self.assertFalse(t_s1.is_default)

            # Only enabled ASS tracks (s1, s4) passed to font resolver; disabled s2 excluded.
            self.assertEqual(sub_engine.calls, [[ass1, unmatched_ass]])

            # Fallback font resolver when sub_engine=None
            plan_fallback = core.build_episode_plan(
                v, probe, bindings, inv, preset, override=override, sub_engine=None
            )
            self.assertEqual(plan_fallback.attached_fonts, [str(Path(tmp) / "FZLanTing.ttf")])
            self.assertEqual(plan_fallback.missing_fonts, [])

    def test_apply_group_policy_semantic_sync_and_locks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            core = MuxCore(FakeMuxBackend())
            preset = MuxPreset(id="default", name="默认")

            v1 = _video("v1", "Ep01.mkv", tmp)
            v2 = _video("v2", "Ep02.mkv", tmp)
            probe1 = MediaProbeResult(
                path=v1.path,
                tracks=[
                    EmbeddedTrack(0, "video", "HEVC", is_default=True),
                    EmbeddedTrack(1, "audio", "AAC", "jpn", "日语", is_default=True),
                    EmbeddedTrack(2, "audio", "AAC", "eng", "英语", is_default=False),
                ],
            )
            probe2 = MediaProbeResult(
                path=v2.path,
                tracks=[
                    EmbeddedTrack(0, "video", "HEVC", is_default=True),
                    EmbeddedTrack(1, "audio", "AAC", "jpn", "日语", is_default=True),
                    EmbeddedTrack(2, "audio", "AAC", "eng", "英语", is_default=False),
                ],
            )
            inv = ScanInventory(
                videos=[v1, v2],
                subtitles=[
                    SubtitleAsset("s1_sc", str(Path(tmp) / "01.sc.ass"), "01.sc.ass", ".ass", tmp, "01"),
                    SubtitleAsset("s1_tc", str(Path(tmp) / "01.tc.ass"), "01.tc.ass", ".ass", tmp, "01"),
                    SubtitleAsset("s2_tc", str(Path(tmp) / "02.tc.ass"), "02.tc.ass", ".ass", tmp, "02"),
                    SubtitleAsset("s2_sc", str(Path(tmp) / "02.sc.ass"), "02.sc.ass", ".ass", tmp, "02"),
                ],
            )
            src_override = EpisodeOverride(
                video_id="v1",
                track_overrides={
                    "emb:audio:2": TrackOverride(enabled=False),
                    "ext:s1_sc": TrackOverride(track_name="主简体", is_default=True),
                    "ext:s1_tc": TrackOverride(enabled=False),
                },
            )
            source_plan = core.build_episode_plan(
                v1,
                probe1,
                [
                    _binding("s1_sc", "v1", inv.subtitles[0].path, "简体"),
                    _binding("s1_tc", "v1", inv.subtitles[1].path, "繁体"),
                ],
                inv,
                preset,
                override=src_override,
            )
            # Notice Ep02 has reversed subtitle order: 繁体 first, 简体 second!
            target_plan = core.build_episode_plan(
                v2,
                probe2,
                [
                    _binding("s2_tc", "v2", inv.subtitles[2].path, "繁体"),
                    _binding("s2_sc", "v2", inv.subtitles[3].path, "简体"),
                ],
                inv,
                preset,
            )
            # Ep02 has a locked track_name on s2_sc that must NOT be overwritten.
            target_override = EpisodeOverride(
                video_id="v2",
                track_overrides={
                    "ext:s2_sc": TrackOverride(track_name="第2集锁定名"),
                },
            )
            synced = core.apply_group_policy(
                source_plan, [target_plan], {"v2": target_override}
            )
            self.assertEqual(len(synced), 1)
            ep2 = synced[0]

            ep2_audio2 = next(t for t in ep2.tracks if t.track_key == "emb:audio:2")
            ep2_tc = next(t for t in ep2.tracks if t.track_key == "ext:s2_tc")
            ep2_sc = next(t for t in ep2.tracks if t.track_key == "ext:s2_sc")

            self.assertFalse(ep2_audio2.enabled)
            self.assertFalse(ep2_tc.enabled)
            self.assertFalse(ep2_tc.is_default)
            self.assertTrue(ep2_sc.enabled)
            self.assertTrue(ep2_sc.is_default)
            self.assertEqual(ep2_sc.track_name, "第2集锁定名")

    def test_v030_embedded_ranking_compat_drop_dup_sub_order_and_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            v = _video("v1", "Movie.mkv", tmp)
            probe = MediaProbeResult(
                path=v.path,
                resolution="2160p",
                video_codec="HEVC",
                hdr_type="",
                tracks=[
                    EmbeddedTrack(0, "video", "HEVC", is_default=True),
                    EmbeddedTrack(
                        1,
                        "audio",
                        "TrueHD",
                        "eng",
                        "英语",
                        is_default=True,
                        channels=8,
                        codec_label="TrueHD.7.1",
                    ),
                    EmbeddedTrack(
                        2,
                        "audio",
                        "AC-3",
                        "eng",
                        "英语",
                        channels=6,
                        codec_label="DD.5.1",
                        is_compat_core=True,
                    ),
                    EmbeddedTrack(3, "subtitle", "HDMV PGS", "eng", "英语", is_default=True),
                    EmbeddedTrack(4, "subtitle", "HDMV PGS", "chi", "双语", is_default=False),
                    EmbeddedTrack(
                        5,
                        "subtitle",
                        "HDMV PGS",
                        "chi",
                        "双语",
                        is_default=False,
                        is_duplicate_sub=True,
                    ),
                ],
            )
            inv = ScanInventory(videos=[v])
            core = MuxCore(FakeMuxBackend())
            preset = MuxPreset(
                id="p",
                name="双语优先",
                keep_original_subs=True,
                drop_compat_audio=True,
                filename_template="{title}.{resolution}.{vcodec}.{hdr}.{acodec}",
            )
            plan = core.build_episode_plan(v, probe, [], inv, preset)

            # Template collapses duplicate dots when hdr is empty
            self.assertEqual(plan.output_filename, "Anime.2160p.HEVC.TrueHD.7.1.mkv")

            by_key = {t.track_key: t for t in plan.tracks}
            self.assertEqual(by_key["emb:audio:1"].codec_label, "TrueHD.7.1")
            self.assertTrue(by_key["emb:audio:1"].enabled)
            self.assertFalse(by_key["emb:audio:2"].enabled)
            self.assertFalse(by_key["emb:subtitle:5"].enabled)
            # Bilingual embedded track beats MakeMKV Track-1 English default
            self.assertFalse(by_key["emb:subtitle:3"].is_default)
            self.assertTrue(by_key["emb:subtitle:4"].is_default)

            # Override track_order + re-enable compat audio + check external default ordering
            sub_eng = str(Path(tmp) / "movie.eng.srt")
            sub_bi = str(Path(tmp) / "movie.chs&eng.ass")
            inv2 = ScanInventory(
                videos=[v],
                subtitles=[
                    SubtitleAsset("s_en", sub_eng, "movie.eng.srt", ".srt", tmp, "movie"),
                    SubtitleAsset("s_bi", sub_bi, "movie.chs&eng.ass", ".ass", tmp, "movie"),
                ],
            )
            bindings2 = [
                _binding("s_en", "v1", sub_eng, "英语"),
                _binding("s_bi", "v1", sub_bi, "双语"),
            ]
            plan_ext_default_first = core.build_episode_plan(v, probe, bindings2, inv2, preset)
            ext_keys = [t.track_key for t in plan_ext_default_first.tracks if t.source == "external"]
            self.assertEqual(ext_keys, ["ext:s_bi", "ext:s_en"])

            ovr = EpisodeOverride(
                video_id="v1",
                track_overrides={"emb:audio:2": TrackOverride(enabled=True)},
                track_order=["emb:video:0", "ext:s_en", "emb:audio:2", "emb:audio:1"],
            )
            plan_reordered = core.build_episode_plan(
                v, probe, bindings2, inv2, preset, override=ovr
            )
            self.assertTrue(
                next(t for t in plan_reordered.tracks if t.track_key == "emb:audio:2").enabled
            )
            self.assertEqual(
                [t.track_key for t in plan_reordered.tracks[:4]],
                ["emb:video:0", "ext:s_en", "emb:audio:2", "emb:audio:1"],
            )

    def test_v040_bdmv_release_dots_safe_output_dir_embedded_subs_and_queue_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            media_root = Path(tmp) / "media"
            release_name = "Fall.2.Deadpoint.2026.1080p.Blu-ray.AVC.DTS-HD.MA5.1-DiY@HDHome"
            disc_dir = media_root / release_name
            playlist_dir = disc_dir / "BDMV" / "PLAYLIST"
            playlist_dir.mkdir(parents=True)
            mpls_path = playlist_dir / "00001.mpls"
            mpls_path.write_bytes(b"MPLS")

            bd_video = VideoAsset(
                id="v_bdmv",
                path=str(mpls_path),
                filename=release_name,
                dir_path=str(disc_dir),
                group_key=f"bdmv::{str(disc_dir).lower()}",
                clean_title=release_name,
                source_type="bdmv",
                project_name=release_name,
                disc_root=str(disc_dir),
                playlist_name="00001.mpls",
            )
            probe = MediaProbeResult(
                path=str(mpls_path),
                resolution="1080p",
                video_codec="AVC",
                tracks=[
                    EmbeddedTrack(0, "video", "AVC", is_default=True),
                    EmbeddedTrack(1, "audio", "DTS-HD Master Audio", "eng", "英语", channels=6, codec_label="DTS-HD.MA.5.1", is_default=True),
                    EmbeddedTrack(2, "subtitle", "HDMV PGS", "eng", "英语", is_default=True),
                    EmbeddedTrack(3, "subtitle", "HDMV PGS", "chi", "双语", is_default=False),
                    EmbeddedTrack(4, "subtitle", "HDMV PGS", "chi", "双语", is_default=False, is_duplicate_sub=True),
                ],
            )
            inv = ScanInventory(videos=[bd_video])
            core = MuxCore(FakeMuxBackend())
            preset = MuxPreset(id="default", name="双语优先", keep_original_subs=False, output_dir="")

            with patch("mkv_hub.mux_core.core.default_output_dir", return_value=""):
                plan = core.build_episode_plan(bd_video, probe, [], inv, preset)

            # 1. Release folder dots (.1-DiY@HDHome) preserved intact without Path.stem corruption
            self.assertEqual(plan.output_filename, f"{release_name}.mkv")
            # 2. Safe output_dir fallback: parent of disc_root (media_root), NEVER inside BDMV or BDMV/PLAYLIST
            self.assertEqual(plan.output_dir, str(media_root))
            self.assertNotIn("bdmv", [p.casefold() for p in Path(plan.output_dir).parts])

            # 3. Embedded PGS subtitles enabled by default on BDMV when no external subs exist
            by_key = {t.track_key: t for t in plan.tracks}
            self.assertTrue(by_key["emb:subtitle:2"].enabled)
            self.assertTrue(by_key["emb:subtitle:3"].enabled)
            self.assertFalse(by_key["emb:subtitle:4"].enabled)
            self.assertTrue(by_key["emb:subtitle:3"].is_default)
            self.assertFalse(by_key["emb:subtitle:2"].is_default)

            # 4. Explicit override keep_original_subs=False disables embedded subs even on BDMV
            ovr_disable = EpisodeOverride(video_id="v_bdmv", keep_original_subs=False)
            with patch("mkv_hub.mux_core.core.default_output_dir", return_value=""):
                plan_disabled = core.build_episode_plan(
                    bd_video, probe, [], inv, preset, override=ovr_disable
                )
            self.assertFalse(
                any(t.enabled for t in plan_disabled.tracks if t.track_type == "subtitle")
            )

            # 5. Even if disc_root is empty and dir_path points inside BDMV/PLAYLIST, output_dir escapes BDMV
            legacy_bd = VideoAsset(
                id="v_legacy_bd",
                path=str(mpls_path),
                filename="00001.mpls",
                dir_path=str(playlist_dir),
                group_key="bdmv-legacy",
                clean_title=release_name,
                project_name=release_name,
            )
            with patch("mkv_hub.mux_core.core.default_output_dir", return_value=""):
                plan_legacy = core.build_episode_plan(legacy_bd, probe, [], inv, preset)
            self.assertEqual(plan_legacy.output_dir, str(media_root))

            # 6. MuxQueueManager job title uses clean project name (never 00001.mpls)
            qm = MuxQueueManager(FakeMuxBackend())
            job = qm.enqueue(plan)
            self.assertEqual(job.title, release_name)
            job_raw_mpls = qm.enqueue(plan, title="00001.mpls")
            self.assertEqual(job_raw_mpls.title, release_name)

    def test_v050_mpls_primary_default_flags_and_blank_track_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            v1 = _video("v1", "00001.mpls", tmp)
            v2 = _video("v2", "00002.mpls", tmp)
            # Simulate Blu-ray MPLS / MPEG-TS probe where default_track=False on ALL streams
            # and container has internal track_name strings that must NOT auto-fill PlannedTrack.track_name.
            probe1 = MediaProbeResult(
                path=v1.path,
                tracks=[
                    EmbeddedTrack(0, "video", "AVC", track_name="MPEG-4 AVC Video", is_default=False),
                    EmbeddedTrack(
                        1,
                        "audio",
                        "DTS-HD Master Audio",
                        "spa",
                        "西班牙语",
                        track_name="Surround 5.1",
                        channels=6,
                        codec_label="DTS-HD.MA.5.1",
                        is_default=False,
                    ),
                    EmbeddedTrack(
                        2,
                        "audio",
                        "AC-3",
                        "spa",
                        "西班牙语",
                        track_name="Compat Core",
                        channels=6,
                        codec_label="DD.5.1",
                        is_default=False,
                        is_compat_core=True,
                    ),
                    EmbeddedTrack(
                        3,
                        "subtitle",
                        "HDMV PGS",
                        "spa",
                        "西班牙语",
                        track_name="Spanish PGS",
                        is_default=False,
                    ),
                ],
            )
            probe2 = MediaProbeResult(path=v2.path, tracks=list(probe1.tracks))
            inv = ScanInventory(videos=[v1, v2])
            core = MuxCore(FakeMuxBackend())
            preset = MuxPreset(id="default", name="双语优先")

            plan1 = core.build_episode_plan(v1, probe1, [], inv, preset)
            by_key = {t.track_key: t for t in plan1.tracks}

            # Video & first enabled audio MUST get is_default=True; compat audio stays enabled (drop_compat_audio=False).
            self.assertTrue(by_key["emb:video:0"].is_default)
            self.assertTrue(by_key["emb:audio:1"].is_default)
            self.assertTrue(by_key["emb:audio:2"].enabled)
            self.assertFalse(by_key["emb:audio:2"].is_default)
            self.assertTrue(by_key["emb:subtitle:3"].enabled)
            # All track names are blank unless overridden by BDInfo or user input.
            self.assertTrue(all(t.track_name == "" for t in plan1.tracks))

            # Disabling audio:1 on v1 promotes audio:2 to default, and group sync propagates cleanly to v2.
            ovr1 = EpisodeOverride(
                video_id="v1",
                track_overrides={"emb:audio:1": TrackOverride(enabled=False)},
            )
            plan1_disabled = core.build_episode_plan(v1, probe1, [], inv, preset, override=ovr1)
            by_key_dis = {t.track_key: t for t in plan1_disabled.tracks}
            self.assertFalse(by_key_dis["emb:audio:1"].is_default)
            self.assertTrue(by_key_dis["emb:audio:2"].is_default)

            plan2 = core.build_episode_plan(v2, probe2, [], inv, preset)
            synced = core.apply_group_policy(plan1_disabled, [plan2], {})[0]
            by_key_sync = {t.track_key: t for t in synced.tracks}
            self.assertFalse(by_key_sync["emb:audio:1"].enabled)
            self.assertFalse(by_key_sync["emb:audio:1"].is_default)
            self.assertTrue(by_key_sync["emb:audio:2"].enabled)
            self.assertTrue(by_key_sync["emb:audio:2"].is_default)


class MuxQueueManagerTest(unittest.TestCase):
    def _make_plan(self, root: Path, vid: str, name: str) -> object:
        from mkv_hub.contracts import EpisodePlan

        v_path = root / f"{name}.mkv"
        v_path.write_bytes(b"video")
        out_dir = root / "out"
        return EpisodePlan(
            video=_video(vid, f"{name}.mkv", str(root)),
            output_dir=str(out_dir),
            output_filename=f"{name}.mkv",
            output_path=str(out_dir / f"{name}.mkv"),
        )

    def test_concurrency_up_to_four(self) -> None:
        active = 0
        peak = 0
        lock = threading.Lock()

        class TrackingBackend(FakeMuxBackend):
            def mux(self, plan, **kwargs):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                try:
                    time.sleep(0.05)
                    return super().mux(plan, **kwargs)
                finally:
                    with lock:
                        active -= 1

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = TrackingBackend(progress_steps=[50, 100])
            qm = MuxQueueManager(backend, concurrency=3)
            plans = [self._make_plan(root, f"v{i}", f"ep0{i}") for i in range(1, 7)]
            qm.enqueue_many(plans)
            qm.start()
            self.assertTrue(qm.wait_all(timeout=5.0))
            self.assertGreaterEqual(peak, 2)
            self.assertLessEqual(peak, 3)
            self.assertTrue(all(j.status == "done" for j in qm.list_jobs()))
            qm.stop()

    def test_pause_cancel_retry_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fail_target = str(root / "out" / "ep02.mkv")
            backend = FakeMuxBackend(
                progress_steps=[30, 70, 100],
                step_delay=0.02,
                fail_paths={fail_target},
            )
            updates: list[tuple[str, str]] = []
            qm = MuxQueueManager(
                backend,
                concurrency=1,
                on_job_update=lambda j: updates.append((j.job_id, j.status)),
            )

            j1 = qm.enqueue(self._make_plan(root, "v1", "ep01"), job_id="j1")
            j2 = qm.enqueue(self._make_plan(root, "v2", "ep02"), job_id="j2")
            j3 = qm.enqueue(self._make_plan(root, "v3", "ep03"), job_id="j3")

            self.assertTrue(qm.pause_job(j3.job_id))
            self.assertTrue(qm.is_job_paused(j3.job_id))

            qm.start()
            # Wait for j1 done and j2 failed; j3 stays paused in waiting.
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                s1 = qm.get_job(j1.job_id).status
                s2 = qm.get_job(j2.job_id).status
                if s1 == "done" and s2 == "failed":
                    break
                time.sleep(0.02)

            self.assertEqual(qm.get_job(j1.job_id).status, "done")
            self.assertEqual(qm.get_job(j2.job_id).status, "failed")
            self.assertEqual(qm.get_job(j3.job_id).status, "waiting")

            # Cancel paused j3
            self.assertTrue(qm.cancel_job(j3.job_id))
            self.assertEqual(qm.get_job(j3.job_id).status, "cancelled")

            # Clear failure condition and retry failed j2
            backend.set_fail_paths(set())
            self.assertTrue(qm.retry_job(j2.job_id))
            self.assertTrue(qm.wait_all(timeout=5.0))
            self.assertEqual(qm.get_job(j2.job_id).status, "done")

            removed = qm.clear_completed()
            self.assertEqual(removed, 3)
            self.assertEqual(qm.list_jobs(), [])
            qm.stop()

    def test_pause_running_job_and_resume(self) -> None:
        started = threading.Event()

        class BlockingBackend(FakeMuxBackend):
            def __init__(self) -> None:
                super().__init__(progress_steps=[50, 100], step_delay=0.02)
                self.first_run = True

            def mux(self, plan, *, duplicate_policy="rename", on_progress=None, cancel_check=None):
                if self.first_run:
                    self.first_run = False
                    started.set()
                    while cancel_check is None or not cancel_check():
                        time.sleep(0.01)
                    return super().mux(
                        plan,
                        duplicate_policy=duplicate_policy,
                        on_progress=on_progress,
                        cancel_check=cancel_check,
                    )
                return super().mux(
                    plan,
                    duplicate_policy=duplicate_policy,
                    on_progress=on_progress,
                    cancel_check=cancel_check,
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = BlockingBackend()
            qm = MuxQueueManager(backend, concurrency=1)
            job = qm.enqueue(self._make_plan(root, "v1", "ep01"), job_id="run1")
            qm.start()
            self.assertTrue(started.wait(timeout=2.0))
            self.assertTrue(qm.pause_job(job.job_id))

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                snap = qm.get_job(job.job_id)
                if snap is not None and snap.status == "waiting" and qm.is_job_paused(job.job_id):
                    break
                time.sleep(0.01)

            snap = qm.get_job(job.job_id)
            assert snap is not None
            self.assertEqual(snap.status, "waiting")
            self.assertTrue(qm.is_job_paused(job.job_id))

            self.assertTrue(qm.resume_job(job.job_id))
            self.assertTrue(qm.wait_all(timeout=5.0))
            self.assertEqual(qm.get_job(job.job_id).status, "done")
            qm.stop()


if __name__ == "__main__":
    unittest.main()
