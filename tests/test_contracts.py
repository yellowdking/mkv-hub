"""Smoke tests for shared domain contracts."""

from __future__ import annotations

import unittest

from mkv_hub import __version__
from mkv_hub.contracts import (
    BILINGUAL_LABELS,
    DEFAULT_PRIORITY_KEY,
    DEFAULT_PRIORITY_PRESETS,
    LANGUAGE_LABELS,
    LANGUAGE_MAPPINGS,
    SUBTITLE_FORMAT_PRIORITY,
    VIDEO_EXTENSIONS,
    AppSettings,
    BdmvPlaylistInfo,
    EmbeddedTrack,
    EpisodeOverride,
    EpisodePlan,
    MediaProbeResult,
    MuxJob,
    MuxPreset,
    PlannedTrack,
    SubtitleBinding,
    VideoAsset,
    format_mkv_language_display,
    mkv_tag_to_iso639_2,
    normalize_mkv_language_tag,
)


class ContractsSmokeTest(unittest.TestCase):
    def test_version_and_language_mappings_complete(self) -> None:
        self.assertEqual(__version__, "1.0.0")
        self.assertEqual(
            LANGUAGE_LABELS,
            (
                "双语",
                "简体",
                "繁体",
                "英语",
                "日语",
                "韩语",
                "粤语",
                "西班牙语",
                "法语",
                "德语",
                "俄语",
                "特效",
                "未知",
            ),
        )
        for forbidden in ("简英", "简日", "繁英", "繁日"):
            self.assertNotIn(forbidden, LANGUAGE_LABELS)
            self.assertNotIn(forbidden, LANGUAGE_MAPPINGS)
            self.assertNotIn(forbidden, BILINGUAL_LABELS)
        self.assertEqual(LANGUAGE_MAPPINGS["双语"], ("zh", "chi"))
        self.assertEqual(LANGUAGE_MAPPINGS["粤语"], ("yue", "chi"))
        self.assertEqual(LANGUAGE_MAPPINGS["西班牙语"], ("es", "spa"))
        self.assertEqual(LANGUAGE_MAPPINGS["法语"], ("fr", "fra"))
        self.assertEqual(LANGUAGE_MAPPINGS["德语"], ("de", "deu"))
        self.assertEqual(LANGUAGE_MAPPINGS["俄语"], ("ru", "rus"))
        self.assertEqual(BILINGUAL_LABELS, frozenset({"双语"}))
        self.assertEqual(DEFAULT_PRIORITY_KEY, "双语优先")
        self.assertIn(".mpls", VIDEO_EXTENSIONS)
        self.assertEqual(normalize_mkv_language_tag("chi", "zh"), "chi")
        self.assertEqual(normalize_mkv_language_tag("chi", "zh-Hans"), "zh-Hans")
        self.assertEqual(normalize_mkv_language_tag("chi", "zh-hant"), "zh-Hant")
        self.assertEqual(normalize_mkv_language_tag("chi", "zh-tw"), "zh-TW")
        self.assertEqual(normalize_mkv_language_tag("eng", "en"), "eng")
        self.assertEqual(normalize_mkv_language_tag("eng", "en-us"), "en-US")
        self.assertEqual(normalize_mkv_language_tag("chi", "yue"), "yue")
        self.assertEqual(normalize_mkv_language_tag("und", "und"), "und")
        self.assertEqual(normalize_mkv_language_tag("tlh", ""), "tlh")
        self.assertEqual(mkv_tag_to_iso639_2("zh-Hans"), "chi")
        self.assertEqual(mkv_tag_to_iso639_2("en-US"), "eng")
        self.assertEqual(format_mkv_language_display("chi"), "中文 (chi)")
        self.assertEqual(format_mkv_language_display("zh-Hans"), "中文 (简体) (zh-Hans)")
        self.assertEqual(format_mkv_language_display("und"), "未定义 (und)")
        self.assertEqual(format_mkv_language_display("fr-CA"), "法语 (fr-CA)")
        self.assertEqual(format_mkv_language_display("tlh"), "tlh")
        for label in LANGUAGE_LABELS:
            self.assertIn(label, LANGUAGE_MAPPINGS)
            bcp47, iso639_2 = LANGUAGE_MAPPINGS[label]
            self.assertTrue(bcp47)
            self.assertTrue(iso639_2)

    def test_priority_presets_cover_all_labels(self) -> None:
        preset_keys = list(DEFAULT_PRIORITY_PRESETS.keys())
        self.assertEqual(
            preset_keys,
            ["双语优先", "简体优先", "繁体优先", "原样保留"],
        )
        for forbidden_key in ("简英优先", "简日优先", "繁日优先", "繁英优先"):
            self.assertNotIn(forbidden_key, DEFAULT_PRIORITY_PRESETS)
        for preset_name, order in DEFAULT_PRIORITY_PRESETS.items():
            for forbidden in ("简英", "简日", "繁英", "繁日"):
                self.assertNotIn(forbidden, order)
            if preset_name == "原样保留":
                self.assertEqual(order, [])
            else:
                self.assertEqual(
                    set(order),
                    set(LANGUAGE_LABELS),
                    f"Preset {preset_name} missing or extra labels",
                )
                self.assertEqual(len(order), len(LANGUAGE_LABELS))
        self.assertEqual(SUBTITLE_FORMAT_PRIORITY[0], ".ass")

    def test_core_dataclasses_instantiate(self) -> None:
        preset = MuxPreset(id="default", name="双语优先")
        settings = AppSettings()
        emb = EmbeddedTrack(track_id=0, track_type="audio")
        probe = MediaProbeResult(path="movie.mkv")
        ovr = EpisodeOverride(video_id="v1")
        pl = BdmvPlaylistInfo(playlist_name="00001.mpls", playlist_path="/media/Disc/BDMV/PLAYLIST/00001.mpls")
        vid = VideoAsset(
            id="v1",
            path="movie.mkv",
            filename="movie.mkv",
            dir_path="/media",
            group_key="movie",
            clean_title="movie",
        )
        planned = PlannedTrack(
            track_key="emb:audio:0",
            source="embedded",
            track_type="audio",
            source_path="movie.mkv",
            source_track_id=0,
            enabled=True,
            language_label="英语",
            bcp47="en",
            iso639_2="eng",
        )
        self.assertEqual(preset.duplicate_policy, "rename")
        self.assertEqual(preset.default_priority_key, "双语优先")
        self.assertTrue(preset.keep_original_audio)
        self.assertTrue(preset.keep_original_subs)
        self.assertFalse(preset.attach_fonts)
        self.assertFalse(preset.drop_compat_audio)
        self.assertEqual(settings.concurrency, 1)
        self.assertEqual(settings.input_dir, "")
        self.assertEqual(settings.output_dir, "")
        self.assertEqual(settings.password_hash, "")
        self.assertFalse(settings.auth_setup_done)
        self.assertEqual(settings.makemkv_key, "")
        self.assertEqual(settings.makemkv_key_source, "")
        self.assertEqual(settings.default_priority_key, "双语优先")
        self.assertTrue(settings.keep_original_audio)
        self.assertTrue(settings.keep_original_subs)
        self.assertFalse(settings.attach_fonts)
        self.assertFalse(settings.drop_compat_audio)
        self.assertEqual(pl.duration_seconds, 0.0)
        self.assertEqual(pl.size_bytes, 0)
        self.assertEqual(pl.chapter_count, 0)
        self.assertEqual(pl.clip_names, [])
        self.assertEqual(pl.feature_score, 0)
        self.assertFalse(pl.is_main_feature)
        self.assertEqual(vid.source_type, "file")
        self.assertEqual(vid.project_name, "")
        self.assertEqual(vid.disc_root, "")
        self.assertEqual(vid.playlist_name, "")
        self.assertEqual(vid.duration_seconds, 0.0)
        self.assertEqual(vid.size_bytes, 0)
        self.assertEqual(vid.chapter_count, 0)
        self.assertEqual(vid.playlists, [])
        self.assertEqual(emb.channels, 0)
        self.assertEqual(emb.channel_layout, "")
        self.assertEqual(emb.codec_label, "")
        self.assertEqual(emb.tag_source_id, "")
        self.assertFalse(emb.is_compat_core)
        self.assertFalse(emb.is_duplicate_sub)
        self.assertEqual(probe.resolution, "")
        self.assertEqual(probe.video_codec, "")
        self.assertEqual(probe.hdr_type, "")
        self.assertEqual(ovr.track_order, [])
        self.assertIsNone(ovr.playlist_name)
        self.assertEqual(planned.codec_label, "")
        self.assertIsNotNone(SubtitleBinding)
        self.assertIsNotNone(EpisodePlan)
        self.assertIsNotNone(MuxJob)


if __name__ == "__main__":
    unittest.main()
