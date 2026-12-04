"""Tests for filename cleaning, language hints, and EpisodeKey parsing."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

_SRC_DIR = str(Path(__file__).resolve().parents[2] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from mkv_hub.sub_engine.parser import (
    compute_title_similarity,
    extract_filename_language_hint,
    parse_media_filename,
)


class ParserTest(unittest.TestCase):
    def test_episode_patterns_and_release_cleaning(self) -> None:
        cases = [
            (
                "[VCB-Studio] Sousou no Frieren [02][Ma10p_1080p][x265_flac][ABCD1234].mkv",
                "Sousou no Frieren",
                "episode",
                None,
                "02",
                None,
                None,
            ),
            (
                "Sousou.no.Frieren.S01E02.1080p.WEB-DL.x264-Moozzi2.mkv",
                "Sousou no Frieren",
                "episode",
                1,
                "02",
                None,
                None,
            ),
            (
                "Frieren - EP02v2 [1080p][BDRip].mkv",
                "Frieren",
                "episode",
                None,
                "02",
                None,
                2,
            ),
            (
                "葬送的芙莉莲 第2话 1080P.mp4",
                "葬送的芙莉莲",
                "episode",
                None,
                "02",
                None,
                None,
            ),
            (
                "葬送的芙莉莲 第12.5集.ass",
                "葬送的芙莉莲",
                "episode",
                None,
                "12.5",
                None,
                None,
            ),
            (
                "Frieren - 03 [BDRip 1920x1080 HEVC FLAC].mkv",
                "Frieren",
                "episode",
                None,
                "03",
                None,
                None,
            ),
            (
                "Frieren S02E01-E02.mkv",
                "Frieren",
                "episode",
                2,
                "01",
                "02",
                None,
            ),
        ]
        for filename, exp_title, exp_kind, exp_season, exp_ep, exp_end, exp_ver in cases:
            with self.subTest(filename=filename):
                clean_title, key = parse_media_filename(filename)
                self.assertEqual(clean_title, exp_title)
                self.assertEqual(key.kind, exp_kind)
                self.assertEqual(key.season, exp_season)
                self.assertEqual(key.episode, exp_ep)
                self.assertEqual(key.episode_end, exp_end)
                self.assertEqual(key.version, exp_ver)

    def test_special_ncop_movie_isolation_and_word_boundaries(self) -> None:
        title, key = parse_media_filename("[VCB-Studio] Frieren [OVA01][1080p].mkv")
        self.assertEqual(key.kind, "special")
        self.assertEqual(key.episode, "01")
        self.assertEqual(title, "Frieren")

        _, key_sp = parse_media_filename("Frieren SP02.ass")
        self.assertEqual(key_sp.kind, "special")
        self.assertEqual(key_sp.episode, "02")

        _, key_s00 = parse_media_filename("Frieren S00E03.mkv")
        self.assertEqual(key_s00.kind, "special")
        self.assertEqual(key_s00.season, 0)
        self.assertEqual(key_s00.episode, "03")

        _, key_ncop = parse_media_filename("Frieren NCOP1 [1080p].mkv")
        self.assertEqual(key_ncop.kind, "ncop")
        self.assertEqual(key_ncop.episode, "01")

        _, key_nced = parse_media_filename("Frieren NCED02.ass")
        self.assertEqual(key_nced.kind, "nced")
        self.assertEqual(key_nced.episode, "02")

        _, key_pv = parse_media_filename("Frieren PV01.mkv")
        self.assertEqual(key_pv.kind, "pv")
        self.assertEqual(key_pv.episode, "01")

        _, key_menu = parse_media_filename("Frieren BDMenu01.mkv")
        self.assertEqual(key_menu.kind, "menu")
        self.assertEqual(key_menu.episode, "01")

        _, key_movie = parse_media_filename("Your Name (2016) [The Movie][1080p].mkv")
        self.assertEqual(key_movie.kind, "movie")
        self.assertIsNone(key_movie.episode)

        # Must NOT false-trigger 'sp' on 'Spice' or 'op' on 'One Piece'
        title_spice, key_spice = parse_media_filename("Spice and Wolf [01][1080p].mkv")
        self.assertEqual(key_spice.kind, "episode")
        self.assertEqual(key_spice.episode, "01")
        self.assertEqual(title_spice, "Spice and Wolf")

        title_op, key_op = parse_media_filename("One Piece [105].mkv")
        self.assertEqual(key_op.kind, "episode")
        self.assertEqual(key_op.episode, "105")
        self.assertEqual(title_op, "One Piece")

    def test_chinese_season_and_dir_fallback(self) -> None:
        title, key = parse_media_filename("葬送的芙莉莲 第二季 [05].mkv")
        self.assertEqual(key.season, 2)
        self.assertEqual(key.episode, "05")
        self.assertEqual(title, "葬送的芙莉莲")

        for dir_sample in (
            r"D:\Anime\Sousou no Frieren\Subs",
            "/media/Anime/Sousou no Frieren/Subs",
            str(Path("Anime") / "Sousou no Frieren" / "Subs"),
        ):
            with self.subTest(dir_sample=dir_sample):
                title_dir, key_dir = parse_media_filename("01.chs.ass", dir_sample)
                self.assertEqual(title_dir, "Sousou no Frieren")
                self.assertEqual(key_dir.episode, "01")

    def test_filename_language_hints_and_similarity(self) -> None:
        for bi_name in (
            "ep01.scjp.ass",
            "ep01.中日.ass",
            "ep01.cn&jp.ass",
            "ep01.tcjp.ass",
            "ep01.中英.ass",
            "ep01.chs&eng.ass",
            "ep01.chs.eng.ass",
            "ep01.sc&en.ass",
            "ep01.cht&eng.ass",
            "ep01.tc&en.ass",
            "ep01.简日.ass",
            "ep01.繁日.ass",
            "ep01.简英.ass",
            "ep01.繁英.ass",
            "ep01.中韩.ass",
            "ep01.简韩.ass",
            "ep01.繁韩.ass",
            "ep01.chs&kor.ass",
            "ep01.bilingual.ass",
            "ep01.dual.ass",
            "ep01.双语.ass",
        ):
            with self.subTest(bi_name=bi_name):
                self.assertEqual(extract_filename_language_hint(bi_name), "双语")
        self.assertEqual(extract_filename_language_hint("ep01.chs.ass"), "简体")
        self.assertEqual(extract_filename_language_hint("ep01.cht.ass"), "繁体")
        self.assertEqual(extract_filename_language_hint("ep01.signs.ass"), "特效")
        self.assertEqual(extract_filename_language_hint("ep01.eng.srt"), "英语")
        self.assertEqual(extract_filename_language_hint("ep01.yue.ass"), "粤语")
        self.assertEqual(extract_filename_language_hint("ep01.cantonese.srt"), "粤语")
        self.assertEqual(extract_filename_language_hint("ep01.spa.srt"), "西班牙语")
        self.assertEqual(extract_filename_language_hint("ep01.spanish.srt"), "西班牙语")
        self.assertEqual(extract_filename_language_hint("ep01.fra.srt"), "法语")
        self.assertEqual(extract_filename_language_hint("ep01.deu.srt"), "德语")
        self.assertEqual(extract_filename_language_hint("ep01.rus.srt"), "俄语")
        self.assertIsNone(extract_filename_language_hint("ep01.ass"))

        self.assertGreater(
            compute_title_similarity("Sousou no Frieren", "Sousou no Frieren"), 0.99
        )
        self.assertLess(
            compute_title_similarity("Sousou no Frieren", "Attack on Titan"), 0.25
        )

    def test_makemkv_title_patterns_and_generic_dirs(self) -> None:
        t1, k1 = parse_media_filename("title_t00.mkv", "/output")
        self.assertEqual(t1, "")
        self.assertEqual(k1.kind, "episode")
        self.assertEqual(k1.episode, "00")

        t2, k2 = parse_media_filename("B1_t00.mkv", "/media/MyMovie/remux")
        self.assertEqual(t2, "MyMovie")
        self.assertEqual(k2.episode, "00")

        t3, k3 = parse_media_filename("C1_t02.mkv", "/data/downloads/makemkv")
        self.assertEqual(t3, "")
        self.assertEqual(k3.episode, "02")

        t4, k4 = parse_media_filename("Dune_Part_Two_t05.mkv", "/input")
        self.assertEqual(t4, "Dune Part Two")
        self.assertEqual(k4.episode, "05")

        t5, k5 = parse_media_filename("00001.mpls", "/media/Frieren/BDMV/PLAYLIST")
        self.assertEqual(t5, "Frieren")
        self.assertEqual(k5.episode, "01")


if __name__ == "__main__":
    unittest.main()
