"""Tests for pure-Python subtitle encoding detection."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

_SRC_DIR = str(Path(__file__).resolve().parents[2] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from mkv_hub.sub_engine.encoding import detect_encoding


class EncodingTest(unittest.TestCase):
    def _write_temp(self, tmpdir: str, name: str, data: bytes) -> str:
        path = Path(tmpdir) / name
        path.write_bytes(data)
        return str(path)

    def test_bom_encodings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_utf8_bom = self._write_temp(
                tmp, "utf8bom.ass", b"\xef\xbb\xbf" + "你好世界\n".encode("utf-8")
            )
            r1 = detect_encoding(p_utf8_bom)
            self.assertEqual(r1.encoding, "utf-8-sig")
            self.assertTrue(r1.has_bom)
            self.assertFalse(r1.needs_transcode)

            p_u16le = self._write_temp(
                tmp, "u16le.srt", "1\n00:00:01,000 --> 00:00:02,000\n你好\n".encode("utf-16")
            )
            r2 = detect_encoding(p_u16le)
            self.assertEqual(r2.encoding, "utf-16-le")
            self.assertTrue(r2.has_bom)
            self.assertTrue(r2.needs_transcode)

            p_u16be = self._write_temp(
                tmp, "u16be.srt", b"\xfe\xff" + "你好世界".encode("utf-16-be")
            )
            r3 = detect_encoding(p_u16be)
            self.assertEqual(r3.encoding, "utf-16-be")
            self.assertTrue(r3.has_bom)
            self.assertTrue(r3.needs_transcode)

    def test_bomless_utf8_and_binary_sup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_utf8 = self._write_temp(
                tmp, "utf8.ass", "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,我们走吧，这真的是太好了！".encode("utf-8")
            )
            res = detect_encoding(p_utf8)
            self.assertEqual(res.encoding, "utf-8")
            self.assertFalse(res.has_bom)
            self.assertFalse(res.needs_transcode)

            p_sup = self._write_temp(tmp, "track.sup", b"PG\x00\x00\x00\x10")
            res_sup = detect_encoding(p_sup)
            self.assertEqual(res_sup.encoding, "binary")
            self.assertFalse(res_sup.needs_transcode)

    def test_competitive_gb18030_big5_shift_jis(self) -> None:
        simp_text = (
            "1\n00:00:01,000 --> 00:00:03,000\n"
            "这真的是太好了，我们现在就出发去寻找新的伙伴吧！\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\n"
            "别担心，无论遇到什么困难，我都会一直在你身边。\n"
        )
        trad_text = (
            "1\n00:00:01,000 --> 00:00:03,000\n"
            "這真的是太好了，我們現在就出發去尋找新的夥伴吧！\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\n"
            "別擔心，無論遇到什麼困難，我都會一直在你身邊。\n"
        )
        jp_text = (
            "1\n00:00:01,000 --> 00:00:03,000\n"
            "おはようございます。今日もいい天気ですね。一緒に行きましょう！\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\n"
            "はい、分かりました。これからすぐに準備します。\n"
        )

        with tempfile.TemporaryDirectory() as tmp:
            p_gb = self._write_temp(tmp, "gb.srt", simp_text.encode("gb18030"))
            p_b5 = self._write_temp(tmp, "b5.srt", trad_text.encode("big5"))
            p_sj = self._write_temp(tmp, "sjis.srt", jp_text.encode("shift_jis"))

            r_gb = detect_encoding(p_gb)
            self.assertEqual(r_gb.encoding, "gb18030")
            self.assertTrue(r_gb.needs_transcode)

            r_b5 = detect_encoding(p_b5)
            self.assertEqual(r_b5.encoding, "big5")
            self.assertTrue(r_b5.needs_transcode)

            r_sj = detect_encoding(p_sj)
            self.assertEqual(r_sj.encoding, "shift_jis")
            self.assertTrue(r_sj.needs_transcode)


if __name__ == "__main__":
    unittest.main()