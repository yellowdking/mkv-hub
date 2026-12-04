"""Tests for recursive source scanning, .idx+.sub binding, and two-stage episode matching."""

from __future__ import annotations

from pathlib import Path
import struct
import sys
import tempfile
import unittest

_SRC_DIR = str(Path(__file__).resolve().parents[2] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from mkv_hub.contracts import SubtitleEnginePort
from mkv_hub.sub_engine import SubtitleEngine
from mkv_hub.sub_engine.scanner import parse_mpls_clips, parse_mpls_info


def _build_mpls(
    clips: list[str],
    *,
    durations_sec: list[float] | None = None,
    chapter_marks: int = 0,
    extra_link_marks: int = 0,
) -> bytes:
    """Construct a valid Blu-ray MPLS binary with PlayItems (IN/OUT 45kHz) and PlaylistMarks."""
    play_items = bytearray()
    for idx, clip in enumerate(clips):
        clip_bytes = clip.encode("ascii")[:5].ljust(5, b"\x00")
        dur_s = durations_sec[idx] if durations_sec and idx < len(durations_sec) else 0.0
        in_ticks = 45000 * 10
        out_ticks = in_ticks + int(round(dur_s * 45000.0))
        # Offsets from item_start: 0..5 clip, 5..9 "M2TS", 9..14 flags/stc(5B), 14..22 in_time/out_time(8B) -> 22 bytes
        body = clip_bytes + b"M2TS" + (b"\x00" * 5) + struct.pack(">II", in_ticks, out_ticks)
        play_items.extend(struct.pack(">H", len(body)) + body)

    playlist_section = struct.pack(">IHHH", 6 + len(play_items), 0, len(clips), 0) + bytes(play_items)
    playlist_start = 40

    total_marks = chapter_marks + extra_link_marks
    mark_section = b""
    playlist_mark_start = 0
    if total_marks > 0:
        playlist_mark_start = playlist_start + len(playlist_section)
        marks_buf = bytearray()
        for _ in range(chapter_marks):
            marks_buf.extend(b"\x00\x01" + b"\x00" * 12)
        for _ in range(extra_link_marks):
            marks_buf.extend(b"\x00\x02" + b"\x00" * 12)
        mark_section = struct.pack(">IH", 2 + len(marks_buf), total_marks) + bytes(marks_buf)

    header = (
        b"MPLS0200"
        + struct.pack(">III", playlist_start, playlist_mark_start, 0)
        + b"\x00" * 20
    )
    return header + playlist_section + mark_section


def _minimal_ttf(family_name: str) -> bytes:
    raw_str = family_name.encode("utf-16-be")
    rec = struct.pack(">HHHHHH", 3, 1, 0x0409, 1, len(raw_str), 0)
    name_tbl = struct.pack(">HHH", 0, 1, 18) + rec + raw_str
    header = b"\x00\x01\x00\x00" + struct.pack(">HHHH", 1, 16, 0, 0)
    tdir = struct.pack(">4sIII", b"name", 0, 28, len(name_tbl))
    return header + tdir + name_tbl


class ScannerAndMatcherTest(unittest.TestCase):
    def test_protocol_conformance(self) -> None:
        engine = SubtitleEngine()
        self.assertIsInstance(engine, SubtitleEnginePort)

    def test_scan_idx_companion_and_neighbor_fonts(self) -> None:
        engine = SubtitleEngine()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Show"
            subs_dir = root / "Subs"
            fonts_dir = root / "Fonts"
            subs_dir.mkdir(parents=True)
            fonts_dir.mkdir(parents=True)

            vid = root / "[VCB-Studio] Frieren [01][1080p].mkv"
            vid.write_bytes(b"")

            idx_ok = subs_dir / "Frieren [01].idx"
            idx_ok.write_text("id: zh, index: 0\n", encoding="utf-8")
            sub_ok = subs_dir / "Frieren [01].SUB"
            sub_ok.write_bytes(b"\x00\x01")

            idx_missing = subs_dir / "Frieren [02].idx"
            idx_missing.write_text("id: en, index: 0\n", encoding="utf-8")

            font_file = fonts_dir / "f1.ttf"
            font_file.write_bytes(_minimal_ttf("Frieren Font"))

            # Pass only Subs/ and video file; neighbor Fonts/ one level up should be discovered
            inv = engine.scan_sources([str(vid), str(subs_dir)])
            self.assertEqual(len(inv.videos), 1)
            # .sub must NOT be scanned as standalone subtitle
            self.assertEqual(len(inv.subtitles), 2)
            by_name = {s.filename: s for s in inv.subtitles}
            self.assertFalse(by_name["Frieren [01].idx"].companion_missing)
            self.assertEqual(by_name["Frieren [01].idx"].companion_path, str(sub_ok.resolve()))
            self.assertTrue(by_name["Frieren [02].idx"].companion_missing)
            self.assertIsNone(by_name["Frieren [02].idx"].companion_path)

            self.assertEqual(len(inv.fonts), 1)
            self.assertEqual(inv.fonts[0].family_names, ["Frieren Font"])

            # Re-scan yields identical deterministic IDs
            inv2 = engine.scan_sources([str(vid), str(subs_dir)])
            self.assertEqual(inv.videos[0].id, inv2.videos[0].id)

    def test_cross_format_season_and_kind_isolation(self) -> None:
        engine = SubtitleEngine()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Frieren"
            root.mkdir()

            v_s1 = root / "Frieren S01E02 [1080p].mkv"
            v_s2 = root / "Frieren S02E02 [1080p].mkv"
            v_ova = root / "Frieren OVA02 [1080p].mkv"
            v_ncop = root / "Frieren NCOP1 [1080p].mkv"
            for v in (v_s1, v_s2, v_ova, v_ncop):
                v.write_bytes(b"")

            # Subtitle with no explicit season: matches S01? Wait: if BOTH S01E02 and S02E02 exist,
            # [02] can match both -> ambiguous! Let's test S01E02 alone vs S02E02 first,
            # AND test explicit S01 vs S02.
            s_s1 = root / "Frieren 第02话.cht.ass"
            s_s1.write_text(
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,這真的是太好了！\n",
                encoding="utf-8",
            )
            s_s2_only = root / "Frieren S02E02.chs.ass"
            s_s2_only.write_text(
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,这真的是太好了！\n",
                encoding="utf-8",
            )

            s_ova = root / "Frieren OVA02.chs.ass"
            s_ova.write_text(s_s2_only.read_text(encoding="utf-8"), encoding="utf-8")

            s_ncop = root / "Frieren NCOP1.ja.ass"
            s_ncop.write_text(
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,おはようございます。\n",
                encoding="utf-8",
            )

            s_orphan = root / "Completely Unrelated Show [99].ass"
            s_orphan.write_text(s_s2_only.read_text(encoding="utf-8"), encoding="utf-8")

            inv = engine.scan_sources([str(root)])
            report = engine.match_episodes(inv)

            all_bindings = [
                b
                for g in report.groups
                for blist in g.bindings_by_video.values()
                for b in blist
            ]
            sub_id_by_name = {s.filename: s.id for s in inv.subtitles}
            vid_id_by_name = {v.filename: v.id for v in inv.videos}
            binding_by_sub = {b.subtitle_id: b for b in all_bindings}

            # S02E02 sub MUST NOT match S01E02 video (season constraint), must bind cleanly to S02E02
            b_s2 = binding_by_sub[sub_id_by_name["Frieren S02E02.chs.ass"]]
            self.assertEqual(b_s2.status, "confirmed")
            self.assertEqual(b_s2.video_id, vid_id_by_name["Frieren S02E02 [1080p].mkv"])
            # Ensure S01E02 is not even in candidates for S02E02 sub
            self.assertNotIn(
                vid_id_by_name["Frieren S01E02 [1080p].mkv"],
                [c.video_id for c in b_s2.candidates],
            )

            # Un-seasoned 第02话 sub matches both S01E02 and S02E02 -> ambiguous with 2 candidates
            b_ep2 = binding_by_sub[sub_id_by_name["Frieren 第02话.cht.ass"]]
            self.assertEqual(b_ep2.status, "ambiguous")
            self.assertEqual(len(b_ep2.candidates), 2)

            # OVA02 sub matches OVA02 video only (never episodes)
            b_ova = binding_by_sub[sub_id_by_name["Frieren OVA02.chs.ass"]]
            self.assertEqual(b_ova.status, "confirmed")
            self.assertEqual(b_ova.video_id, vid_id_by_name["Frieren OVA02 [1080p].mkv"])

            # NCOP1 sub matches NCOP1 video only
            b_ncop = binding_by_sub[sub_id_by_name["Frieren NCOP1.ja.ass"]]
            self.assertEqual(b_ncop.status, "confirmed")
            self.assertEqual(b_ncop.video_id, vid_id_by_name["Frieren NCOP1 [1080p].mkv"])

            # Unrelated [99] -> unassigned
            self.assertEqual(len(report.unassigned_subtitles), 1)
            self.assertEqual(
                report.unassigned_subtitles[0].subtitle_id,
                sub_id_by_name["Completely Unrelated Show [99].ass"],
            )
            self.assertEqual(report.unassigned_subtitles[0].status, "unmatched")

    def test_multi_version_subtitles_and_stage2_fallback_cap(self) -> None:
        engine = SubtitleEngine()
        with tempfile.TemporaryDirectory() as tmp:
            # Test A: Multi-version same-language subs -> 1 video
            show_dir = Path(tmp) / "ShowA"
            show_dir.mkdir()
            (show_dir / "ShowA [02].mkv").write_bytes(b"")

            ass_body = (
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,这真的是太好了！\n"
            )
            (show_dir / "ShowA [02]v1.chs.ass").write_text(ass_body, encoding="utf-8")
            (show_dir / "ShowA [02]v2.chs.ass").write_text(ass_body, encoding="utf-8")

            # Test B: Single movie fallback + Stage 2 cap (no episode number on sub vs episode video)
            movie_dir = Path(tmp) / "MovieB"
            movie_dir.mkdir()
            (movie_dir / "Your Name [The Movie][1080p].mkv").write_bytes(b"")
            (movie_dir / "Your Name.chs.ass").write_text(ass_body, encoding="utf-8")

            stage2_dir = Path(tmp) / "Stage2Show"
            stage2_dir.mkdir()
            (stage2_dir / "Violet Evergarden [01].mkv").write_bytes(b"")
            (stage2_dir / "Violet Evergarden.chs.ass").write_text(ass_body, encoding="utf-8")

            inv = engine.scan_sources([str(show_dir), str(movie_dir), str(stage2_dir)])
            report = engine.match_episodes(inv)

            groups_by_key = {g.group_key: g for g in report.groups}

            # Verify multi-version v1/v2 on ShowA
            grp_a = groups_by_key["showa"]
            vid_a = grp_a.videos[0]
            bindings_a = grp_a.bindings_by_video[vid_a.id]
            self.assertEqual(len(bindings_a), 2)
            sub_name_by_id = {s.id: s.filename for s in inv.subtitles}
            by_sub_name = {sub_name_by_id[b.subtitle_id]: b for b in bindings_a}
            self.assertEqual(by_sub_name["ShowA [02]v2.chs.ass"].status, "ambiguous")
            self.assertTrue(by_sub_name["ShowA [02]v2.chs.ass"].recommended_enabled)
            self.assertEqual(by_sub_name["ShowA [02]v1.chs.ass"].status, "ambiguous")
            self.assertFalse(by_sub_name["ShowA [02]v1.chs.ass"].recommended_enabled)
            self.assertEqual(grp_a.ambiguous_count, 2)
            self.assertEqual(grp_a.matched_count, 1)

            # Verify single movie directory high-confidence match
            grp_m = groups_by_key["your name"]
            b_movie = grp_m.bindings_by_video[grp_m.videos[0].id][0]
            self.assertEqual(b_movie.status, "confirmed")
            self.assertGreaterEqual(b_movie.score, 0.85)

            # Verify Stage 2 fallback is capped <= 0.79 and stays ambiguous
            grp_s2 = groups_by_key["violet evergarden"]
            b_s2 = grp_s2.bindings_by_video[grp_s2.videos[0].id][0]
            self.assertEqual(b_s2.status, "ambiguous")
            self.assertLessEqual(b_s2.score, 0.79)

    def test_cross_format_confirmed_and_missing_idx_companion_disabled(self) -> None:
        engine = SubtitleEngine()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ShowCross"
            root.mkdir()
            vid = root / "ShowCross S01E02 [1080p].mkv"
            vid.write_bytes(b"")

            ass_sub = root / "[VCB-Studio] ShowCross [02].scjp.ass"
            ass_sub.write_text(
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,我们走吧\\N行きましょう\n",
                encoding="utf-8",
            )
            idx_missing = root / "ShowCross 第02话.idx"
            idx_missing.write_text("id: en, index: 0\n", encoding="utf-8")

            inv = engine.scan_sources([str(root)])
            report = engine.match_episodes(inv)
            self.assertEqual(len(report.groups), 1)
            grp = report.groups[0]
            bindings = grp.bindings_by_video[grp.videos[0].id]
            by_sub = {Path(b.analysis.path).name: b for b in bindings}

            self.assertEqual(by_sub["[VCB-Studio] ShowCross [02].scjp.ass"].status, "confirmed")
            self.assertTrue(by_sub["[VCB-Studio] ShowCross [02].scjp.ass"].recommended_enabled)
            self.assertEqual(by_sub["[VCB-Studio] ShowCross [02].scjp.ass"].analysis.language_label, "简日")

            self.assertFalse(by_sub["ShowCross 第02话.idx"].recommended_enabled)
            self.assertIn("companion_missing", by_sub["ShowCross 第02话.idx"].analysis.warnings)

    def test_scan_bdmv_collapses_single_project_ranks_mpls_and_excludes_backup(self) -> None:
        engine = SubtitleEngine()
        with tempfile.TemporaryDirectory() as tmp:
            release_name = "Fall.2.Deadpoint.2026.1080p.Blu-ray.AVC.DTS-HD.MA5.1-DiY@HDHome"
            show_root = Path(tmp) / release_name
            playlist_dir = show_root / "BDMV" / "PLAYLIST"
            backup_playlist_dir = show_root / "BDMV" / "BACKUP" / "PLAYLIST"
            cert_backup_dir = show_root / "CERTIFICATE" / "BACKUP"
            stream_dir = show_root / "BDMV" / "STREAM"
            subs_dir = show_root / "Subs"
            playlist_dir.mkdir(parents=True)
            backup_playlist_dir.mkdir(parents=True)
            cert_backup_dir.mkdir(parents=True)
            stream_dir.mkdir(parents=True)
            subs_dir.mkdir(parents=True)

            # Stream files + stray .mkv inside BDMV (must NEVER be scanned as standalone video)
            (stream_dir / "00001.m2ts").write_bytes(b"\x00" * 1_500_000)
            (stream_dir / "00002.m2ts").write_bytes(b"\x00" * 1_200_000)
            (stream_dir / "00010.m2ts").write_bytes(b"\x00" * 2_200_000)
            (stream_dir / "00099.m2ts").write_bytes(b"\x00" * 100_000)
            (show_root / "BDMV" / "stray_remux.mkv").write_bytes(b"stray")
            (backup_playlist_dir / "00001.mpls").write_bytes(
                _build_mpls(["00001", "00002"], durations_sec=[3600.0, 2400.0], chapter_marks=20)
            )
            (backup_playlist_dir / "backup_stray.mkv").write_bytes(b"backup-mkv")

            # Standalone m2ts outside BDMV should still be scanned as normal file
            standalone = Path(tmp) / "Outside" / "extra_01.m2ts"
            standalone.parent.mkdir(parents=True)
            standalone.write_bytes(b"outside")

            # Main feature 00800.mpls: 6000s, 16 chapters, 2.7 MB
            mpls_main = playlist_dir / "00800.mpls"
            mpls_main.write_bytes(
                _build_mpls(
                    ["00001", "00002"],
                    durations_sec=[3600.0, 2400.0],
                    chapter_marks=16,
                    extra_link_marks=2,
                )
            )
            # Secondary feature/trailer 00010.mpls: 180s, 2 chapters, 2.2 MB
            (playlist_dir / "00010.mpls").write_bytes(
                _build_mpls(["00010"], durations_sec=[180.0], chapter_marks=2)
            )
            # Tiny looping menu 00099.mpls: 10s clip repeated 12 times (fake loop protection keeps it 10s < 60s and 100KB < 2MB)
            mpls_loop = playlist_dir / "00099.mpls"
            mpls_loop.write_bytes(
                _build_mpls(["00099"] * 12, durations_sec=[10.0] * 12, chapter_marks=1)
            )
            (playlist_dir / "corrupt.mpls").write_bytes(b"NOT_MPLS")

            # Verify direct binary MPLS parsers
            self.assertEqual(parse_mpls_clips(mpls_main), ["00001", "00002"])
            loop_info = parse_mpls_info(mpls_loop, {"00099": 100_000})
            assert loop_info is not None
            self.assertAlmostEqual(loop_info.duration_seconds, 10.0, places=2)
            self.assertEqual(loop_info.size_bytes, 100_000)
            self.assertEqual(loop_info.chapter_count, 1)

            # Place external subtitle in <DiscDir>/Subs with dotted release name
            ext_sub = subs_dir / f"{release_name}.chs&eng.ass"
            ext_sub.write_text(
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,你好世界\\NHello world\n",
                encoding="utf-8",
            )

            # Passing DiscDir, DiscDir/BDMV, and DiscDir/BDMV/PLAYLIST together must deduplicate to 1 BDMV asset
            inv = engine.scan_sources(
                [
                    str(show_root),
                    str(show_root / "BDMV"),
                    str(playlist_dir),
                    str(standalone.parent),
                ]
            )
            self.assertEqual(len(inv.videos), 2)
            bdmv_assets = [v for v in inv.videos if v.source_type == "bdmv"]
            file_assets = [v for v in inv.videos if v.source_type == "file"]
            self.assertEqual(len(bdmv_assets), 1)
            self.assertEqual([v.filename for v in file_assets], ["extra_01.m2ts"])
            self.assertEqual(file_assets[0].size_bytes, 7)
            self.assertEqual(file_assets[0].project_name, "Outside")

            bd = bdmv_assets[0]
            self.assertEqual(bd.filename, release_name)
            self.assertEqual(bd.project_name, release_name)
            self.assertEqual(bd.clean_title, release_name)
            self.assertEqual(bd.disc_root, str(show_root.resolve()))
            self.assertEqual(bd.playlist_name, "00800.mpls")
            self.assertEqual(bd.path, str(mpls_main.resolve()))
            self.assertAlmostEqual(bd.duration_seconds, 6000.0, places=2)
            self.assertEqual(bd.size_bytes, 2_700_000)
            self.assertEqual(bd.chapter_count, 16)
            self.assertEqual(bd.episode_key.kind, "movie")
            # Candidate playlists keep 00800.mpls (#1 main) and 00010.mpls (#2), filtering tiny looping 00099.mpls
            self.assertEqual([p.playlist_name for p in bd.playlists], ["00800.mpls", "00010.mpls"])
            self.assertTrue(bd.playlists[0].is_main_feature)
            self.assertFalse(bd.playlists[1].is_main_feature)

            # Match report preserves clean group_name and pairs external subtitle to BDMV asset
            report = engine.match_episodes(inv)
            bd_group = next(g for g in report.groups if g.group_key.startswith("bdmv::"))
            self.assertEqual(bd_group.group_name, release_name)
            self.assertEqual(bd_group.matched_count, 1)
            bd_bindings = bd_group.bindings_by_video[bd.id]
            self.assertEqual(len(bd_bindings), 1)
            self.assertEqual(bd_bindings[0].status, "confirmed")
            self.assertTrue(bd_bindings[0].recommended_enabled)

    def test_scan_bdmv_keeps_small_stub_candidates_and_bdmt_xml_fallback(self) -> None:
        engine = SubtitleEngine()
        with tempfile.TemporaryDirectory() as tmp:
            # Generic parent folder "media" so _resolve_bdmv_project_name falls back to bdmt_eng.xml <di:name>
            generic_disc = Path(tmp) / "media"
            playlist_dir = generic_disc / "BDMV" / "PLAYLIST"
            stream_dir = generic_disc / "BDMV" / "STREAM"
            dl_dir = generic_disc / "BDMV" / "META" / "DL"
            playlist_dir.mkdir(parents=True)
            stream_dir.mkdir(parents=True)
            dl_dir.mkdir(parents=True)

            (dl_dir / "bdmt_eng.xml").write_text(
                '<?xml version="1.0" encoding="utf-8"?><disclib><di:discinfo><di:title><di:name>Suzume Collector Disc</di:name></di:title></di:discinfo></disclib>',
                encoding="utf-8",
            )
            (stream_dir / "00001.m2ts").write_bytes(b"\x00" * 1024)
            (stream_dir / "00002.m2ts").write_bytes(b"\x00" * 2048)
            (playlist_dir / "00001.mpls").write_bytes(
                _build_mpls(["00001"], durations_sec=[5.0], chapter_marks=1)
            )
            (playlist_dir / "00002.mpls").write_bytes(
                _build_mpls(["00002"], durations_sec=[12.0], chapter_marks=2)
            )

            inv = engine.scan_sources([str(generic_disc / "BDMV")])
            self.assertEqual(len(inv.videos), 1)
            bd = inv.videos[0]
            self.assertEqual(bd.source_type, "bdmv")
            self.assertEqual(bd.project_name, "Suzume Collector Disc")
            self.assertEqual(bd.filename, "Suzume Collector Disc")
            self.assertEqual(bd.playlist_name, "00002.mpls")
            self.assertEqual([p.playlist_name for p in bd.playlists], ["00002.mpls", "00001.mpls"])


if __name__ == "__main__":
    unittest.main()
