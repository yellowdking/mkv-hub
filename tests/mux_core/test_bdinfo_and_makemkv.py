"""Tests for BDInfo parsing and MakeMKV configuration/beta key helpers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET

from mkv_hub.mux_core import (
    MAKEMKV_BETA_KEY_URL,
    ensure_makemkv_defaults,
    parse_bdinfo,
    refresh_makemkv_beta_key,
    set_makemkv_key,
)


class BDInfoAndMakeMKVTest(unittest.TestCase):
    def test_parse_full_bdinfo_report(self) -> None:
        raw = """
DISC INFO:

Disc Title:     Frieren Beyond Journey's End
Disc Label:     FRIEREN_BD1
Disc Size:      46,123,456,789 bytes

PLAYLIST REPORT:

Name:                   00800.MPLS
Length:                 1:58:12.000 (h:m:s.ms)

VIDEO:

Codec                   Bitrate             Description
-----                   -------             -----------
MPEG-H HEVC Video       35000 kbps          2160p / 23.976 fps / 16:9 / Main 10 @ Level 5.1 @ High / 10 bits / HDR10 / BT.2020
MPEG-H HEVC Video       4200 kbps           1080p / 23.976 fps / 16:9 / Main 10 @ Level 4.1 @ High / 10 bits / Dolby Vision / BT.2020

AUDIO:

Codec                           Language        Bitrate         Description
-----                           --------        -------         -----------
Dolby TrueHD/Atmos Audio        English         3800 kbps       7.1 / 48 kHz / 3800 kbps / 24-bit (AC3 Embedded: 5.1 / 48 kHz / 640 kbps)
DTS-HD Master Audio             Japanese        2100 kbps       5.1 / 48 kHz / 2100 kbps / 24-bit (DTS Core: 5.1 / 48 kHz / 1509 kbps)
Dolby Digital Plus Audio        Chinese         768 kbps        5.1 / 48 kHz / 768 kbps

SUBTITLES:

Codec                           Language        Bitrate         Description
-----                           --------        -------         -----------
Presentation Graphics           Chinese         45.00 kbps      Traditional
Presentation Graphics           Chinese         12.00 kbps      Forced
Presentation Graphics           English         32.00 kbps
"""
        parsed = parse_bdinfo(raw)
        self.assertEqual(parsed.disc_title, "Frieren Beyond Journey's End")
        self.assertEqual(parsed.playlist_name, "00800.MPLS")
        self.assertEqual(parsed.resolution, "2160p")
        self.assertEqual(parsed.video_codec, "HEVC")
        self.assertEqual(parsed.hdr_type, "DV")

        self.assertEqual(len(parsed.audio_tracks), 3)
        self.assertEqual(parsed.audio_tracks[0].language_label, "英语")
        self.assertEqual(parsed.audio_tracks[0].track_name, "TrueHD.7.1")
        self.assertTrue(parsed.audio_tracks[0].has_compat_core)

        self.assertEqual(parsed.audio_tracks[1].language_label, "日语")
        self.assertEqual(parsed.audio_tracks[1].track_name, "DTS-HD.MA.5.1")
        self.assertTrue(parsed.audio_tracks[1].has_compat_core)

        self.assertEqual(parsed.audio_tracks[2].language_label, "简体")
        self.assertEqual(parsed.audio_tracks[2].track_name, "DDP.5.1")
        self.assertFalse(parsed.audio_tracks[2].has_compat_core)

        self.assertEqual(len(parsed.subtitle_tracks), 3)
        self.assertEqual(parsed.subtitle_tracks[0].language_label, "繁体")
        self.assertEqual(parsed.subtitle_tracks[0].track_name, "Traditional")
        self.assertFalse(parsed.subtitle_tracks[0].is_forced)

        self.assertEqual(parsed.subtitle_tracks[1].language_label, "简体")
        self.assertEqual(parsed.subtitle_tracks[1].track_name, "Forced")
        self.assertTrue(parsed.subtitle_tracks[1].is_forced)

        self.assertEqual(parsed.subtitle_tracks[2].language_label, "英语")
        self.assertEqual(parsed.subtitle_tracks[2].track_name, "英语")

    def test_makemkv_defaults_set_key_and_refresh_beta_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "makemkv"
            settings_path, profile_path = ensure_makemkv_defaults(cfg_dir)

            self.assertTrue(settings_path.exists())
            self.assertTrue(profile_path.exists())
            root = ET.fromstring(profile_path.read_text(encoding="utf-8"))
            self.assertEqual(root.tag, "profile")

            # Existing files are preserved
            profile_path.write_text("<profile><custom/></profile>", encoding="utf-8")
            settings_path.write_text('app_Proxy = "http://127.0.0.1:7890"\n', encoding="utf-8")
            ensure_makemkv_defaults(cfg_dir)
            self.assertEqual(profile_path.read_text(encoding="utf-8"), "<profile><custom/></profile>")

            # set_makemkv_key inserts and then updates in place while preserving other lines
            set_makemkv_key("T-first-key-1234567890abcdef", settings_path)
            content1 = settings_path.read_text(encoding="utf-8")
            self.assertIn('app_Proxy = "http://127.0.0.1:7890"', content1)
            self.assertIn('app_Key = "T-first-key-1234567890abcdef"', content1)

            set_makemkv_key("T-second-key-1234567890abcdef", settings_path)
            content2 = settings_path.read_text(encoding="utf-8")
            self.assertEqual(content2.count("app_Key"), 1)
            self.assertIn('app_Key = "T-second-key-1234567890abcdef"', content2)

            # refresh_makemkv_beta_key fetches official forum topic and persists key
            fake_html = (
                "<html><body><p>Current beta key:</p>"
                "<code>T-BetaKeyFromForum_1234567890ABCDEF@test</code></body></html>"
            )

            class _FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

                def read(self) -> bytes:
                    return fake_html.encode("utf-8")

            with patch("mkv_hub.mux_core.makemkv.urllib.request.urlopen", return_value=_FakeResp()) as mock_open:
                key = refresh_makemkv_beta_key(settings_path, timeout=5.0)

            self.assertEqual(key, "T-BetaKeyFromForum_1234567890ABCDEF@test")
            self.assertEqual(mock_open.call_args.args[0].full_url, MAKEMKV_BETA_KEY_URL)
            self.assertEqual(mock_open.call_args.kwargs["timeout"], 5.0)
            self.assertIn(f'app_Key = "{key}"', settings_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
