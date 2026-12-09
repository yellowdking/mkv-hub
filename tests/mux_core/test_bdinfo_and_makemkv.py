"""Tests for BDInfo parsing and MakeMKV configuration/beta key helpers."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET

from mkv_hub.mux_core import (
    BUILTIN_ENCRYPTED_MAKEMKV_KEY,
    MAKEMKV_BETA_KEY_URL,
    classify_makemkv_key,
    encrypt_passcode_secret,
    ensure_makemkv_defaults,
    is_builtin_makemkv_key,
    is_direct_makemkv_key,
    mask_makemkv_key,
    parse_bdinfo,
    read_makemkv_key,
    refresh_makemkv_beta_key,
    resolve_makemkv_key_input,
    set_makemkv_key,
    unlock_builtin_makemkv_key,
    unlock_passcode_secret,
    validate_direct_makemkv_key,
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
Dolby Digital Audio             Spanish         640 kbps        5.1 / 48 kHz / 640 kbps
DTS Audio                       Cantonese       768 kbps        5.1 / 48 kHz / 768 kbps

SUBTITLES:

Codec                           Language        Bitrate         Description
-----                           --------        -------         -----------
Presentation Graphics           Chinese         45.00 kbps      Traditional
Presentation Graphics           Chinese         12.00 kbps      Forced
Presentation Graphics           English         32.00 kbps
Presentation Graphics           French          28.00 kbps
Presentation Graphics           German          26.00 kbps      Commentary
Presentation Graphics           Russian         24.00 kbps
"""
        parsed = parse_bdinfo(raw)
        self.assertEqual(parsed.disc_title, "Frieren Beyond Journey's End")
        self.assertEqual(parsed.playlist_name, "00800.MPLS")
        self.assertEqual(parsed.resolution, "2160p")
        self.assertEqual(parsed.video_codec, "HEVC")
        self.assertEqual(parsed.hdr_type, "DV")

        self.assertEqual(len(parsed.audio_tracks), 5)
        self.assertEqual(parsed.audio_tracks[0].language_label, "英语")
        self.assertEqual(parsed.audio_tracks[0].track_name, "TrueHD.7.1")
        self.assertTrue(parsed.audio_tracks[0].has_compat_core)

        self.assertEqual(parsed.audio_tracks[1].language_label, "日语")
        self.assertEqual(parsed.audio_tracks[1].track_name, "DTS-HD.MA.5.1")
        self.assertTrue(parsed.audio_tracks[1].has_compat_core)

        self.assertEqual(parsed.audio_tracks[2].language_label, "简体")
        self.assertEqual(parsed.audio_tracks[2].track_name, "DDP.5.1")
        self.assertFalse(parsed.audio_tracks[2].has_compat_core)

        self.assertEqual(parsed.audio_tracks[3].language_label, "西班牙语")
        self.assertEqual(parsed.audio_tracks[3].track_name, "DD.5.1")

        self.assertEqual(parsed.audio_tracks[4].language_label, "粤语")
        self.assertEqual(parsed.audio_tracks[4].track_name, "DTS.5.1")

        self.assertEqual(len(parsed.subtitle_tracks), 6)
        self.assertEqual(parsed.subtitle_tracks[0].language_label, "繁体")
        self.assertEqual(parsed.subtitle_tracks[0].track_name, "Traditional")
        self.assertFalse(parsed.subtitle_tracks[0].is_forced)

        self.assertEqual(parsed.subtitle_tracks[1].language_label, "简体")
        self.assertEqual(parsed.subtitle_tracks[1].track_name, "Forced")
        self.assertTrue(parsed.subtitle_tracks[1].is_forced)

        self.assertEqual(parsed.subtitle_tracks[2].language_label, "英语")
        self.assertEqual(parsed.subtitle_tracks[2].track_name, "")

        self.assertEqual(parsed.subtitle_tracks[3].language_label, "法语")
        self.assertEqual(parsed.subtitle_tracks[3].track_name, "")

        self.assertEqual(parsed.subtitle_tracks[4].language_label, "德语")
        self.assertEqual(parsed.subtitle_tracks[4].track_name, "Commentary")

        self.assertEqual(parsed.subtitle_tracks[5].language_label, "俄语")
        self.assertEqual(parsed.subtitle_tracks[5].track_name, "")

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

    def test_passcode_encryption_roundtrip_and_tamper_rejection(self) -> None:
        plaintext = "M-SyntheticPermanentKey_0123456789abcdef_multi_block_payload_extra"
        token = encrypt_passcode_secret(
            plaintext,
            "sample-passcode",
            salt=b"\x01" * 16,
            nonce=b"\x02" * 16,
            rounds=2000,
        )
        self.assertTrue(token.startswith("v1$2000$"))
        self.assertEqual(unlock_passcode_secret("sample-passcode", token), plaintext)
        self.assertIsNone(unlock_passcode_secret("wrong-passcode", token))

        parts = token.split("$")
        tampered_ct = bytearray.fromhex(parts[4])
        tampered_ct[0] ^= 0xFF
        tampered_token = "$".join([parts[0], parts[1], parts[2], parts[3], tampered_ct.hex(), parts[5]])
        self.assertIsNone(unlock_passcode_secret("sample-passcode", tampered_token))

        self.assertIsNone(unlock_passcode_secret("sample-passcode", "v2$2000$aa$bb$cc$dd"))
        self.assertIsNone(unlock_passcode_secret("sample-passcode", f"v1$500${parts[2]}${parts[3]}${parts[4]}${parts[5]}"))
        self.assertIsNone(unlock_passcode_secret("sample-passcode", "v1$2000$not-hex$bb$cc$dd"))

        self.assertTrue(BUILTIN_ENCRYPTED_MAKEMKV_KEY.startswith("v1$600000$"))
        self.assertIsNone(unlock_builtin_makemkv_key(""))
        self.assertIsNone(unlock_builtin_makemkv_key("   "))
        self.assertIsNone(unlock_builtin_makemkv_key("wrong-pass"))

    def test_classify_mask_read_and_resolve_makemkv_key(self) -> None:
        self.assertEqual(classify_makemkv_key(""), "")
        self.assertEqual(classify_makemkv_key("   ", source="builtin"), "")
        self.assertEqual(classify_makemkv_key("M-SyntheticPermanent_123456"), "registered")
        self.assertEqual(classify_makemkv_key("m-SyntheticLower_123456"), "registered")
        self.assertEqual(classify_makemkv_key("T-SyntheticBeta_123456"), "beta")
        self.assertEqual(classify_makemkv_key("t-SyntheticBeta_123456"), "beta")
        self.assertEqual(classify_makemkv_key("X-CustomFormat_123456"), "registered")

        # Source override takes precedence for non-empty keys
        self.assertEqual(classify_makemkv_key("M-SyntheticAny_123456", source="builtin"), "builtin")
        self.assertEqual(classify_makemkv_key("M-SyntheticAny_123456", source="beta"), "beta")
        self.assertEqual(classify_makemkv_key("T-SyntheticAny_123456", source="registered"), "registered")
        self.assertEqual(classify_makemkv_key("T-SyntheticAny_123456", source="invalid"), "beta")

        # Fingerprint matching via is_builtin_makemkv_key
        self.assertFalse(is_builtin_makemkv_key(""))
        self.assertFalse(is_builtin_makemkv_key("   "))
        self.assertFalse(is_builtin_makemkv_key("M-SyntheticNonMatching_123456"))

        synthetic_builtin = "M-SyntheticBuiltinKey_1234567890"
        synthetic_fp = hashlib.sha256(
            b"mkv-hub-builtin-v1:" + synthetic_builtin.encode("utf-8")
        ).hexdigest()
        with patch("mkv_hub.mux_core.makemkv._BUILTIN_KEY_FINGERPRINT", synthetic_fp):
            self.assertTrue(is_builtin_makemkv_key(f"  {synthetic_builtin}  "))
            self.assertFalse(is_builtin_makemkv_key("M-SyntheticOtherKey_1234567890"))
            self.assertEqual(classify_makemkv_key(synthetic_builtin), "builtin")
            self.assertEqual(classify_makemkv_key(synthetic_builtin, source="registered"), "registered")

        self.assertEqual(mask_makemkv_key(""), "")
        self.assertEqual(mask_makemkv_key("short"), "****")
        self.assertEqual(mask_makemkv_key("1234567890"), "****")
        self.assertEqual(mask_makemkv_key("M-1234567890ABCD"), "M-12****ABCD")

        self.assertTrue(is_direct_makemkv_key("M-SyntheticPermanent_1234567890"))
        self.assertTrue(is_direct_makemkv_key("T-SyntheticBeta_1234567890@test"))
        self.assertFalse(is_direct_makemkv_key("too-short"))
        self.assertFalse(is_direct_makemkv_key("bad key with spaces 1234567890"))

        with self.assertRaisesRegex(ValueError, "请输入注册码"):
            validate_direct_makemkv_key("   ")
        with self.assertRaisesRegex(ValueError, "注册码无效"):
            validate_direct_makemkv_key("sample-passcode")
        self.assertEqual(
            validate_direct_makemkv_key("  T-SyntheticBeta_1234567890  "),
            ("T-SyntheticBeta_1234567890", "beta"),
        )
        self.assertEqual(
            validate_direct_makemkv_key("  t-SyntheticLowerBeta_1234567890  "),
            ("t-SyntheticLowerBeta_1234567890", "beta"),
        )
        self.assertEqual(
            validate_direct_makemkv_key("  M-SyntheticRegistered_1234567890  "),
            ("M-SyntheticRegistered_1234567890", "registered"),
        )

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.conf"
            self.assertEqual(read_makemkv_key(settings_path), "")
            settings_path.write_text('app_DefaultProfileName = "NoCore"\n', encoding="utf-8")
            self.assertEqual(read_makemkv_key(settings_path), "")
            set_makemkv_key("T-SyntheticBeta_1234567890", settings_path)
            self.assertEqual(read_makemkv_key(settings_path), "T-SyntheticBeta_1234567890")

        with self.assertRaisesRegex(ValueError, "请输入密钥或口令"):
            resolve_makemkv_key_input("   ")

        with patch(
            "mkv_hub.mux_core.makemkv.unlock_builtin_makemkv_key",
            side_effect=lambda code: "M-UnlockedSynthetic_1234567890" if code == "magic-pass" else None,
        ):
            self.assertEqual(
                resolve_makemkv_key_input("  magic-pass  "),
                ("M-UnlockedSynthetic_1234567890", "builtin"),
            )
            self.assertEqual(
                resolve_makemkv_key_input("  M-DirectSynthetic_1234567890  "),
                ("M-DirectSynthetic_1234567890", "registered"),
            )
            self.assertEqual(
                resolve_makemkv_key_input("T-DirectBetaSynthetic_1234567890"),
                ("T-DirectBetaSynthetic_1234567890", "beta"),
            )
            self.assertEqual(
                resolve_makemkv_key_input("t-DirectBetaLower_1234567890"),
                ("t-DirectBetaLower_1234567890", "beta"),
            )
            with self.assertRaisesRegex(ValueError, "口令或密钥无效"):
                resolve_makemkv_key_input("invalid-input")


if __name__ == "__main__":
    unittest.main()
