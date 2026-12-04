"""Tests for subtitle dialogue analysis, 3D bilingual detection, and effects tracks."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

_SRC_DIR = str(Path(__file__).resolve().parents[2] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from mkv_hub.sub_engine.analyzer import analyze_subtitle


def _ass_doc(styles: list[str], dialogues: list[str]) -> str:
    return (
        "[Script Info]\n"
        "Title: Test\n"
        "ScriptType: v4.00+\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        + "\n".join(styles)
        + "\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + "\n".join(dialogues)
        + "\n"
    )


class AnalyzerTest(unittest.TestCase):
    def test_simplified_vs_traditional_content_and_conflict_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_simp = Path(tmp) / "no_tag_01.ass"
            p_simp.write_text(
                _ass_doc(
                    ["Style: Default,Noto Sans SC,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1"],
                    [
                        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\an2}这真的是太好了，我们现在就出发！",
                        "Dialogue: 0,0:00:04.00,0:00:06.00,Default,,0,0,0,,别担心，请听我说完这些话。",
                    ],
                ),
                encoding="utf-8",
            )
            res_s = analyze_subtitle(str(p_simp))
            self.assertEqual(res_s.language_label, "简体")
            self.assertEqual(res_s.bcp47, "zh-Hans")
            self.assertEqual(res_s.iso639_2, "chi")
            self.assertFalse(res_s.is_bilingual)

            # Filename falsely claims .chs. but actual dialogue is Traditional Chinese
            p_trad = Path(tmp) / "ep01.chs.ass"
            p_trad.write_text(
                _ass_doc(
                    ["Style: Default,Noto Sans TC,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1"],
                    [
                        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,這真的是太好了，我們現在就出發！",
                        "Dialogue: 0,0:00:04.00,0:00:06.00,Default,,0,0,0,,別擔心，請聽我說完這些話。",
                    ],
                ),
                encoding="utf-8",
            )
            res_t = analyze_subtitle(str(p_trad))
            self.assertEqual(res_t.language_label, "繁体")
            self.assertEqual(res_t.bcp47, "zh-Hant")
            self.assertTrue(any("不一致" in w for w in res_t.warnings))

    def test_japanese_korean_english_and_drawing_stripping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # ASS with vector drawings (\p1 m 0 0 l 100 0) + Japanese dialogue should detect ja, not en
            p_ja = Path(tmp) / "ep01.ass"
            p_ja.write_text(
                _ass_doc(
                    ["Style: Default,MS Gothic,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1"],
                    [
                        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\p1}m 0 0 l 200 0 l 200 100 l 0 100{\\p0}",
                        "Dialogue: 0,0:00:03.00,0:00:05.00,Default,,0,0,0,,おはようございます、今日もよろしくお願いします。",
                        "Dialogue: 0,0:00:06.00,0:00:08.00,Default,,0,0,0,,はい、準備はもうできていますよ。",
                    ],
                ),
                encoding="utf-8",
            )
            r_ja = analyze_subtitle(str(p_ja))
            self.assertEqual(r_ja.language_label, "日语")
            self.assertEqual(r_ja.bcp47, "ja")
            self.assertEqual(r_ja.iso639_2, "jpn")

            p_en = Path(tmp) / "ep01.vtt"
            p_en.write_text(
                "WEBVTT\n\nNOTE comment line\n\n"
                "00:01.000 --> 00:03.000\n<v Alice>Hello <i>world</i>! How are you today?</v>\n\n"
                "00:04.000 --> 00:06.000\nLet us head to the northern plateau.\n",
                encoding="utf-8",
            )
            r_en = analyze_subtitle(str(p_en))
            self.assertEqual(r_en.language_label, "英语")
            self.assertEqual(r_en.bcp47, "en")
            self.assertEqual(r_en.iso639_2, "eng")

            p_ko = Path(tmp) / "ep01.srt"
            p_ko.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\n안녕하세요, 오늘 날씨가 정말 좋네요.\n\n"
                "2\n00:00:04,000 --> 00:00:06,000\n네, 우리 함께 여행을 떠나요!\n",
                encoding="utf-8",
            )
            r_ko = analyze_subtitle(str(p_ko))
            self.assertEqual(r_ko.language_label, "韩语")
            self.assertEqual(r_ko.bcp47, "ko")
            self.assertEqual(r_ko.iso639_2, "kor")

    def test_3d_bilingual_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Dimension 1: Same timestamp dual lines (<= 200ms tolerance) -> 双语 (zh-Hant)
            p_dim1 = Path(tmp) / "dim1.ass"
            p_dim1.write_text(
                _ass_doc(
                    ["Style: Default,SimHei,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1"],
                    [
                        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,這就是我們的約定嗎？",
                        "Dialogue: 0,0:00:01.10,0:00:03.05,Default,,0,0,0,,これが私たちの約束ですか？",
                        "Dialogue: 0,0:00:04.00,0:00:06.00,Default,,0,0,0,,沒錯，絕對不會忘記。",
                        "Dialogue: 0,0:00:04.00,0:00:06.00,Default,,0,0,0,,ええ、絶対に忘れません。",
                    ],
                ),
                encoding="utf-8",
            )
            r1 = analyze_subtitle(str(p_dim1))
            self.assertTrue(r1.is_bilingual)
            self.assertEqual(r1.language_label, "双语")
            self.assertEqual(r1.bcp47, "zh-Hant")
            self.assertEqual(r1.iso639_2, "chi")

            # Dimension 2: In-line \N bilingual -> 双语 (zh-Hans)
            p_dim2 = Path(tmp) / "dim2.ass"
            p_dim2.write_text(
                _ass_doc(
                    ["Style: Default,Microsoft YaHei,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1"],
                    [
                        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,我们该出发了\\NIt is time to go now.",
                        "Dialogue: 0,0:00:04.00,0:00:06.00,Default,,0,0,0,,请等一下，这里很危险\\NPlease wait, this place is dangerous.",
                    ],
                ),
                encoding="utf-8",
            )
            r2 = analyze_subtitle(str(p_dim2))
            self.assertTrue(r2.is_bilingual)
            self.assertEqual(r2.language_label, "双语")
            self.assertEqual(r2.bcp47, "zh-Hans")
            self.assertEqual(r2.iso639_2, "chi")

            # Dimension 3: Dual Style in ASS [Events] -> 双语 (zh-Hans)
            p_dim3 = Path(tmp) / "dim3.ass"
            p_dim3.write_text(
                _ass_doc(
                    [
                        "Style: CHS,Noto Sans SC,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1",
                        "Style: JP,Noto Sans JP,32,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,8,10,10,10,1",
                    ],
                    [
                        "Dialogue: 0,0:00:01.00,0:00:03.00,CHS,,0,0,0,,请告诉我你的名字。",
                        "Dialogue: 0,0:00:04.00,0:00:06.00,CHS,,0,0,0,,这件礼物非常重要。",
                        "Dialogue: 0,0:00:01.50,0:00:03.80,JP,,0,0,0,,あなたの名前を教えてください。",
                        "Dialogue: 0,0:00:04.50,0:00:06.80,JP,,0,0,0,,この贈り物はとても大切です。",
                    ],
                ),
                encoding="utf-8",
            )
            r3 = analyze_subtitle(str(p_dim3))
            self.assertTrue(r3.is_bilingual)
            self.assertEqual(r3.language_label, "双语")
            self.assertEqual(r3.bcp47, "zh-Hans")
            self.assertEqual(r3.iso639_2, "chi")

    def test_effects_only_and_referenced_fonts_and_idx_sup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_fx = Path(tmp) / "ep01.signs.ass"
            p_fx.write_text(
                _ass_doc(
                    [
                        "Style: Sign,FZJunYuan,@H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1",
                        "Style: UnusedStyle,UnusedFont,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1",
                    ],
                    [
                        "Dialogue: 0,0:00:01.00,0:00:03.00,Sign,,0,0,0,,{\\pos(320,100)\\fn@Source Han Sans CN}第一章 旅程",
                    ],
                ),
                encoding="utf-8",
            )
            # Fix Style line format (second column is Fontname)
            p_fx.write_text(
                _ass_doc(
                    [
                        "Style: Sign,@FZJunYuan,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1",
                        "Style: UnusedStyle,UnusedFont,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1",
                    ],
                    [
                        "Dialogue: 0,0:00:01.00,0:00:03.00,Sign,,0,0,0,,{\\pos(320,100)\\fn@Source Han Sans CN}第一章",
                    ],
                ),
                encoding="utf-8",
            )
            r_fx = analyze_subtitle(str(p_fx))
            self.assertTrue(r_fx.is_effects_only)
            self.assertEqual(r_fx.language_label, "特效")
            self.assertEqual(r_fx.bcp47, "und")
            self.assertIn("FZJunYuan", r_fx.referenced_fonts)
            self.assertIn("Source Han Sans CN", r_fx.referenced_fonts)
            self.assertNotIn("UnusedFont", r_fx.referenced_fonts)

            p_sup = Path(tmp) / "movie.jpn.sup"
            p_sup.write_bytes(b"PG\x00\x00\x00\x01")
            r_sup = analyze_subtitle(str(p_sup))
            self.assertEqual(r_sup.language_label, "日语")
            self.assertEqual(r_sup.warnings, [])

            p_sup_tc = Path(tmp) / "movie.tcjp.sup"
            p_sup_tc.write_bytes(b"PG\x00\x00\x00\x01")
            r_sup_tc = analyze_subtitle(str(p_sup_tc))
            self.assertEqual(r_sup_tc.language_label, "双语")
            self.assertTrue(r_sup_tc.is_bilingual)
            self.assertEqual(r_sup_tc.bcp47, "zh-Hant")

            p_idx = Path(tmp) / "movie.idx"
            p_idx.write_text("# VobSub index file\nsize: 1920x1080\nid: en, index: 0\n", encoding="utf-8")
            r_idx = analyze_subtitle(str(p_idx))
            self.assertEqual(r_idx.language_label, "英语")
            self.assertEqual(r_idx.bcp47, "en")


if __name__ == "__main__":
    unittest.main()
