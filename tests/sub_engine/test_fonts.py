"""Tests for pure-Python SFNT font parsing and ASS font dependency resolution."""

from __future__ import annotations

from pathlib import Path
import struct
import sys
import tempfile
import unittest

_SRC_DIR = str(Path(__file__).resolve().parents[2] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from mkv_hub.sub_engine.fonts import (
    parse_sfnt_family_names,
    resolve_font_dependencies,
)


def _build_sfnt_font(name_records: list[tuple[int, int, int, int, bytes]], sfnt_tag: bytes = b"\x00\x01\x00\x00") -> bytes:
    """Construct a minimal valid SFNT binary containing a single `name` table."""
    string_chunks: list[bytes] = []
    encoded_records: list[bytes] = []
    cur_off = 0
    for platform_id, encoding_id, language_id, name_id, raw_str in name_records:
        encoded_records.append(
            struct.pack(">HHHHHH", platform_id, encoding_id, language_id, name_id, len(raw_str), cur_off)
        )
        string_chunks.append(raw_str)
        cur_off += len(raw_str)

    string_offset = 6 + len(encoded_records) * 12
    name_table = struct.pack(">HHH", 0, len(encoded_records), string_offset) + b"".join(encoded_records) + b"".join(string_chunks)

    # 1 table record: header (12 bytes) + 1 table dir entry (16 bytes) = 28 bytes
    table_offset = 28
    header = sfnt_tag + struct.pack(">HHHH", 1, 16, 0, 0)
    table_dir = struct.pack(">4sIII", b"name", 0, table_offset, len(name_table))
    return header + table_dir + name_table


def _build_ttc_font(fonts: list[bytes]) -> bytes:
    """Construct a minimal valid TTC (TrueType Collection) containing multiple SFNT fonts."""
    num_fonts = len(fonts)
    header_size = 12 + num_fonts * 4
    offsets: list[int] = []
    cursor = header_size
    rebased_fonts: list[bytes] = []

    for sfnt in fonts:
        offsets.append(cursor)
        # Rebase the single `name` table offset inside each SFNT from 28 to cursor + 28
        tag, num_tables, sr, es, rs = struct.unpack_from(">4sHHHH", sfnt, 0)
        tbl_tag, csum, tbl_off, tbl_len = struct.unpack_from(">4sIII", sfnt, 12)
        rebased = (
            struct.pack(">4sHHHH", tag, num_tables, sr, es, rs)
            + struct.pack(">4sIII", tbl_tag, csum, cursor + tbl_off, tbl_len)
            + sfnt[28:]
        )
        rebased_fonts.append(rebased)
        cursor += len(rebased)

    ttc_header = b"ttcf" + struct.pack(">HHI", 1, 0, num_fonts) + struct.pack(f">{num_fonts}I", *offsets)
    return ttc_header + b"".join(rebased_fonts)


class FontsTest(unittest.TestCase):
    def test_sfnt_ttf_otf_ttc_and_malformed_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ttf_path = Path(tmp) / "custom_font_file.ttf"
            ttf_bytes = _build_sfnt_font(
                [
                    (3, 1, 0x0409, 1, "Source Han Sans SC".encode("utf-16-be")),
                    (3, 1, 0x0804, 1, "思源黑体 CN".encode("utf-16-be")),
                    (3, 1, 0x0409, 4, "Source Han Sans SC Regular".encode("utf-16-be")),
                ]
            )
            ttf_path.write_bytes(ttf_bytes)
            names = parse_sfnt_family_names(str(ttf_path))
            self.assertEqual(names, ["Source Han Sans SC", "思源黑体 CN"])

            otf_path = Path(tmp) / "fancy.otf"
            otf_bytes = _build_sfnt_font(
                [(1, 0, 0, 16, b"Futura Display")],
                sfnt_tag=b"OTTO",
            )
            otf_path.write_bytes(otf_bytes)
            self.assertEqual(parse_sfnt_family_names(str(otf_path)), ["Futura Display"])

            ttc_path = Path(tmp) / "bundle.ttc"
            f1 = _build_sfnt_font([(3, 1, 0x0409, 1, "TTC Font Alpha".encode("utf-16-be"))])
            f2 = _build_sfnt_font([(3, 1, 0x0409, 1, "TTC Font Beta".encode("utf-16-be"))])
            ttc_path.write_bytes(_build_ttc_font([f1, f2]))
            self.assertEqual(
                parse_sfnt_family_names(str(ttc_path)),
                ["TTC Font Alpha", "TTC Font Beta"],
            )

            bad_path = Path(tmp) / "corrupt.ttf"
            bad_path.write_bytes(b"NOTAFONT")
            self.assertEqual(parse_sfnt_family_names(str(bad_path)), [])

    def test_resolve_font_dependencies_dedup_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fonts_dir = Path(tmp) / "Fonts"
            fonts_dir.mkdir()

            f_yahei = fonts_dir / "random_name_01.ttf"
            f_yahei.write_bytes(
                _build_sfnt_font(
                    [
                        (3, 1, 0x0409, 1, "Microsoft YaHei".encode("utf-16-be")),
                        (3, 1, 0x0804, 1, "微软雅黑".encode("utf-16-be")),
                    ]
                )
            )

            f_fz = fonts_dir / "fz_02.otf"
            f_fz.write_bytes(
                _build_sfnt_font([(3, 1, 0x0409, 1, "FZLanTingHei".encode("utf-16-be"))], sfnt_tag=b"OTTO")
            )

            ass1 = Path(tmp) / "01.ass"
            ass1.write_text(
                "[V4+ Styles]\n"
                "Format: Name, Fontname\n"
                "Style: Default,微软雅黑\n"
                "Style: Unused,NeverUsedFont\n"
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\fn@FZLanTingHei}你好\n",
                encoding="utf-8",
            )
            ass2 = Path(tmp) / "02.ass"
            ass2.write_text(
                "[V4+ Styles]\n"
                "Format: Name, Fontname\n"
                "Style: Default,Microsoft YaHei\n"
                "Style: MissingStyle,Missing Awesome Font\n"
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,测试\n"
                "Dialogue: 0,0:00:03.00,0:00:04.00,MissingStyle,,0,0,0,,标题\n",
                encoding="utf-8",
            )
            srt = Path(tmp) / "03.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")

            res = resolve_font_dependencies([str(ass1), str(ass2), str(srt)], [str(fonts_dir)])
            self.assertEqual(len(res.attached_fonts), 2)
            self.assertIn(str(f_yahei.resolve()), res.attached_fonts)
            self.assertIn(str(f_fz.resolve()), res.attached_fonts)
            self.assertEqual(res.missing_fonts, ["Missing Awesome Font"])


if __name__ == "__main__":
    unittest.main()