"""Tests for MkvmergeBackend, FakeMuxBackend, tool detection, and command building."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mkv_hub.contracts import (
    AppSettings,
    EpisodePlan,
    MuxBackend,
    PlannedTrack,
    VideoAsset,
)
from mkv_hub.mux_core import (
    FakeMuxBackend,
    MkvmergeBackend,
    build_mkvmerge_command,
    detect_tools,
    map_language_label,
    normalize_audio_codec_label,
    parse_mkvmerge_progress,
)
from mkv_hub.mux_core.backend import _parse_probe_json, _select_ui_language


def _sample_video(path: str) -> VideoAsset:
    p = Path(path)
    return VideoAsset(
        id="v1",
        path=str(p),
        filename=p.name,
        dir_path=str(p.parent),
        group_key="grp",
        clean_title="Sample",
    )


class BackendTest(unittest.TestCase):
    def test_protocol_conformance(self) -> None:
        self.assertIsInstance(MkvmergeBackend(), MuxBackend)
        self.assertIsInstance(FakeMuxBackend(), MuxBackend)

    def test_language_mapping_and_progress_parsing(self) -> None:
        self.assertEqual(map_language_label("chi", "zh-Hans", ""), "简体")
        self.assertEqual(map_language_label("chi", "zh-Hant", ""), "繁体")
        self.assertEqual(map_language_label("chi", "", "繁日双语"), "双语")
        self.assertEqual(map_language_label("chi", "", "简日字幕"), "双语")
        self.assertEqual(map_language_label("chi", "", "中日字幕"), "双语")
        self.assertEqual(map_language_label("chi", "", "中英字幕"), "双语")
        self.assertEqual(map_language_label("chi", "", "简英"), "双语")
        self.assertEqual(map_language_label("chi", "", "繁英"), "双语")
        self.assertEqual(map_language_label("chi", "", "中韩双语"), "双语")
        self.assertEqual(map_language_label("und", "", "Bilingual Sub"), "双语")
        self.assertEqual(map_language_label("chi", "", "OP/ED 特效"), "特效")
        self.assertEqual(map_language_label("jpn", "ja", ""), "日语")
        self.assertEqual(map_language_label("eng", "en", ""), "英语")
        self.assertEqual(map_language_label("kor", "ko", ""), "韩语")
        self.assertEqual(map_language_label("yue", "", ""), "粤语")
        self.assertEqual(map_language_label("spa", "es", ""), "西班牙语")
        self.assertEqual(map_language_label("fra", "fr", ""), "法语")
        self.assertEqual(map_language_label("deu", "de", ""), "德语")
        self.assertEqual(map_language_label("rus", "ru", ""), "俄语")
        self.assertEqual(map_language_label("und", "", ""), "未知")

        self.assertEqual(normalize_audio_codec_label("TrueHD", 8, "7.1"), "TrueHD.7.1")
        self.assertEqual(normalize_audio_codec_label("DTS-HD Master Audio", 6, ""), "DTS-HD.MA.5.1")
        self.assertEqual(normalize_audio_codec_label("E-AC-3", 6, ""), "DDP.5.1")
        self.assertEqual(normalize_audio_codec_label("AC-3", 6, ""), "DD.5.1")
        self.assertEqual(normalize_audio_codec_label("FLAC", 2, ""), "FLAC.2.0")
        self.assertEqual(normalize_audio_codec_label("AAC", 2, ""), "AAC.2.0")
        self.assertEqual(normalize_audio_codec_label("PCM", 2, ""), "LPCM.2.0")

        self.assertEqual(parse_mkvmerge_progress("Progress: 42%"), 42)
        self.assertEqual(parse_mkvmerge_progress("进度：87%"), 87)
        self.assertEqual(parse_mkvmerge_progress("#GUI#progress 100%"), 100)
        self.assertIsNone(parse_mkvmerge_progress("Multiplexing took 1s"))

    def test_probe_json_extracts_video_hdr_compat_core_and_duplicate_subs(self) -> None:
        payload = {
            "container": {"type": "Matroska", "properties": {"duration": 1000_000_000}},
            "tracks": [
                {
                    "id": 0,
                    "type": "video",
                    "codec": "HEVC",
                    "properties": {
                        "pixel_dimensions": "3840x2160",
                        "color_transfer_characteristics": 16,
                        "dolby_vision_profile": 7,
                    },
                },
                {
                    "id": 1,
                    "type": "audio",
                    "codec": "TrueHD",
                    "properties": {"language": "eng", "audio_channels": 8, "default_track": True},
                },
                {
                    "id": 2,
                    "type": "audio",
                    "codec": "AC-3",
                    "properties": {"language": "eng", "audio_channels": 6},
                },
                {
                    "id": 3,
                    "type": "audio",
                    "codec": "DTS-HD Master Audio",
                    "properties": {"language": "jpn", "audio_channels": 6},
                },
                {
                    "id": 4,
                    "type": "audio",
                    "codec": "DTS",
                    "properties": {"language": "jpn", "audio_channels": 2},
                },
                {
                    "id": 5,
                    "type": "subtitles",
                    "codec": "HDMV PGS",
                    "properties": {"language": "chi", "tag_source_id": "4608"},
                },
                {
                    "id": 6,
                    "type": "subtitles",
                    "codec": "HDMV PGS",
                    "properties": {"language": "chi", "tag_source_id": "4608"},
                },
                {
                    "id": 7,
                    "type": "subtitles",
                    "codec": "HDMV PGS",
                    "properties": {"language": "eng", "tag_source_id": "4609"},
                },
            ],
        }
        probe = _parse_probe_json("movie.mkv", json.dumps(payload))
        self.assertEqual(probe.resolution, "2160p")
        self.assertEqual(probe.video_codec, "HEVC")
        self.assertEqual(probe.hdr_type, "DV")

        by_id = {t.track_id: t for t in probe.tracks}
        self.assertEqual(by_id[1].codec_label, "TrueHD.7.1")
        self.assertFalse(by_id[1].is_compat_core)
        self.assertEqual(by_id[2].codec_label, "DD.5.1")
        self.assertTrue(by_id[2].is_compat_core)
        # 6ch DTS-HD MA followed by 2ch DTS commentary must NOT be marked compat core
        self.assertFalse(by_id[4].is_compat_core)
        self.assertEqual(by_id[5].tag_source_id, "4608")
        self.assertFalse(by_id[5].is_duplicate_sub)
        self.assertTrue(by_id[6].is_duplicate_sub)
        self.assertFalse(by_id[7].is_duplicate_sub)

    def test_command_builder_emits_track_order_on_reorder_or_multi_tracks(self) -> None:
        plan = EpisodePlan(
            video=_sample_video(r"D:\src\ep01.mkv"),
            output_dir=r"D:\out",
            output_filename="ep01.mkv",
            output_path=r"D:\out\ep01.mkv",
            tracks=[
                PlannedTrack(
                    track_key="emb:video:0",
                    source="embedded",
                    track_type="video",
                    source_path=r"D:\src\ep01.mkv",
                    source_track_id=0,
                    enabled=True,
                    language_label="未知",
                    bcp47="und",
                    iso639_2="und",
                ),
                PlannedTrack(
                    track_key="ext:s1",
                    source="external",
                    track_type="subtitle",
                    source_path=r"D:\src\ep01.chs.ass",
                    source_track_id=None,
                    enabled=True,
                    language_label="简体",
                    bcp47="zh-Hans",
                    iso639_2="chi",
                    is_default=True,
                ),
                PlannedTrack(
                    track_key="emb:audio:2",
                    source="embedded",
                    track_type="audio",
                    source_path=r"D:\src\ep01.mkv",
                    source_track_id=2,
                    enabled=True,
                    language_label="日语",
                    bcp47="ja",
                    iso639_2="jpn",
                ),
                PlannedTrack(
                    track_key="emb:audio:1",
                    source="embedded",
                    track_type="audio",
                    source_path=r"D:\src\ep01.mkv",
                    source_track_id=1,
                    enabled=True,
                    language_label="英语",
                    bcp47="en",
                    iso639_2="eng",
                ),
            ],
        )
        cmd = build_mkvmerge_command(plan, include_ui_language=False)
        self.assertIn("--track-order", cmd)
        idx = cmd.index("--track-order")
        self.assertEqual(cmd[idx + 1], "0:0,1:0,0:2,0:1")

    def test_detect_tools_prefers_configured_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "custom-mkvmerge.exe"
            fake_bin.write_text("", encoding="utf-8")

            with mock.patch("mkv_hub.mux_core.backend._read_mkvmerge_version", return_value="mkvmerge v103.0"):
                status = detect_tools(AppSettings(mkvmerge_path=str(fake_bin)))
            self.assertTrue(status.mkvmerge_available)
            self.assertEqual(status.mkvmerge_path, str(fake_bin))
            self.assertEqual(status.mkvmerge_version, "mkvmerge v103.0")

    def test_probe_parses_mkvmerge_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "ep01.mkv"
            video.write_bytes(b"stub")
            payload = {
                "container": {
                    "type": "Matroska",
                    "properties": {"duration": 1_440_000_000_000},
                },
                "tracks": [
                    {
                        "id": 0,
                        "type": "video",
                        "codec": "HEVC",
                        "properties": {"default_track": True, "language": "und"},
                    },
                    {
                        "id": 1,
                        "type": "audio",
                        "codec": "FLAC",
                        "properties": {"default_track": True, "language": "jpn"},
                    },
                    {
                        "id": 2,
                        "type": "subtitles",
                        "codec": "SubStationAlpha",
                        "properties": {
                            "default_track": False,
                            "forced_track": False,
                            "language": "chi",
                            "language_ietf": "zh-Hant",
                            "track_name": "繁日",
                        },
                    },
                ],
            }
            backend = MkvmergeBackend()
            with (
                mock.patch.object(
                    backend,
                    "detect_tools",
                    return_value=FakeMuxBackend().detect_tools(),
                ),
                mock.patch(
                    "mkv_hub.mux_core.backend.subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        args=[],
                        returncode=0,
                        stdout=json.dumps(payload),
                        stderr="",
                    ),
                ),
            ):
                probe = backend.probe(str(video))

            self.assertEqual(probe.container, "Matroska")
            self.assertEqual(probe.duration_ms, 1_440_000)
            self.assertEqual(len(probe.tracks), 3)
            self.assertEqual(probe.tracks[2].track_type, "subtitle")
            self.assertEqual(probe.tracks[2].language_label, "双语")
            self.assertEqual(probe.tracks[2].language, "zh-Hant")

    def test_fake_backend_transcodes_non_utf8_only_and_handles_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video_path = root / "ep01.mkv"
            video_path.write_bytes(b"video")

            gbk_sub = root / "ep01.chs.ass"
            gbk_sub.write_bytes("[Script Info]\nDialogue: 你好世界\n".encode("gbk"))

            utf8_sub = root / "ep01.jpn.srt"
            utf8_sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nこんにちは\n", encoding="utf-8")

            font_path = root / "SampleFont.ttf"
            font_path.write_bytes(b"font")

            out_dir = root / "out"
            out_dir.mkdir()
            out_file = out_dir / "ep01.mkv"

            plan = EpisodePlan(
                video=_sample_video(str(video_path)),
                output_dir=str(out_dir),
                output_filename="ep01.mkv",
                output_path=str(out_file),
                tracks=[
                    PlannedTrack(
                        track_key="emb:video:0",
                        source="embedded",
                        track_type="video",
                        source_path=str(video_path),
                        source_track_id=0,
                        enabled=True,
                        language_label="未知",
                        bcp47="und",
                        iso639_2="und",
                        is_default=True,
                    ),
                    PlannedTrack(
                        track_key="emb:audio:1",
                        source="embedded",
                        track_type="audio",
                        source_path=str(video_path),
                        source_track_id=1,
                        enabled=False,
                        language_label="日语",
                        bcp47="ja",
                        iso639_2="jpn",
                    ),
                    PlannedTrack(
                        track_key="ext:s1",
                        source="external",
                        track_type="subtitle",
                        source_path=str(gbk_sub),
                        source_track_id=None,
                        enabled=True,
                        language_label="简体",
                        bcp47="zh-Hans",
                        iso639_2="chi",
                        track_name="简体字幕",
                        is_default=True,
                        source_encoding="gbk",
                        needs_transcode=True,
                    ),
                    PlannedTrack(
                        track_key="ext:s2",
                        source="external",
                        track_type="subtitle",
                        source_path=str(utf8_sub),
                        source_track_id=None,
                        enabled=True,
                        language_label="日语",
                        bcp47="ja",
                        iso639_2="jpn",
                        track_name="日语",
                        is_default=False,
                        source_encoding="utf-8",
                        needs_transcode=False,
                    ),
                ],
                attached_fonts=[str(font_path)],
            )

            backend = FakeMuxBackend(progress_steps=[20, 80, 100])
            seen_progress: list[int] = []
            res1 = backend.mux(plan, duplicate_policy="rename", on_progress=seen_progress.append)
            self.assertTrue(res1.success)
            self.assertFalse(res1.skipped)
            self.assertEqual(res1.output_path, str(out_file))
            self.assertTrue(out_file.exists())
            self.assertEqual(seen_progress, [20, 80, 100])

            # Only the GBK subtitle was transcoded; UTF-8 subtitle kept original path.
            self.assertEqual(len(backend.transcoded_files), 1)
            src, tmp_sub, enc = backend.transcoded_files[0]
            self.assertEqual(src, str(gbk_sub))
            self.assertEqual(enc, "gbk")
            self.assertIn("你好世界", backend.transcoded_contents[str(gbk_sub)])
            self.assertIn(str(utf8_sub), res1.command)
            self.assertIn(tmp_sub, res1.command)
            self.assertNotIn(str(gbk_sub), res1.command)
            self.assertIn("--no-audio", res1.command)
            self.assertIn("--attachment-name", res1.command)
            self.assertIn("SampleFont.ttf", res1.command)
            self.assertIn("--attach-file", res1.command)

            # Duplicate policy: rename -> ep01 (1).mkv
            res_rename = backend.mux(plan, duplicate_policy="rename")
            self.assertTrue(res_rename.success)
            self.assertEqual(Path(res_rename.output_path).name, "ep01 (1).mkv")
            self.assertTrue(Path(res_rename.output_path).exists())

            # Duplicate policy: skip
            res_skip = backend.mux(plan, duplicate_policy="skip")
            self.assertTrue(res_skip.success)
            self.assertTrue(res_skip.skipped)

            # Duplicate policy: overwrite
            res_overwrite = backend.mux(plan, duplicate_policy="overwrite")
            self.assertTrue(res_overwrite.success)
            self.assertFalse(res_overwrite.skipped)
            self.assertEqual(res_overwrite.output_path, str(out_file))

            # No leftover .tmp files
            self.assertEqual(list(out_dir.glob("*.tmp")), [])

    def test_fake_backend_cancel_cleans_tmp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video_path = root / "ep01.mkv"
            video_path.write_bytes(b"video")
            out_file = root / "out" / "ep01.mkv"
            plan = EpisodePlan(
                video=_sample_video(str(video_path)),
                output_dir=str(out_file.parent),
                output_filename="ep01.mkv",
                output_path=str(out_file),
            )
            steps_seen: list[int] = []
            backend = FakeMuxBackend(progress_steps=[25, 50, 100])
            res = backend.mux(
                plan,
                on_progress=steps_seen.append,
                cancel_check=lambda: len(steps_seen) >= 1,
            )
            self.assertFalse(res.success)
            self.assertEqual(res.error_message, "已取消")
            self.assertFalse(out_file.exists())
            self.assertEqual(list(out_file.parent.glob("*.tmp")), [])

    def test_command_builder_flags(self) -> None:
        plan = EpisodePlan(
            video=_sample_video(r"D:\src\ep01.mkv"),
            output_dir=r"D:\out",
            output_filename="ep01.mkv",
            output_path=r"D:\out\ep01.mkv",
            tracks=[
                PlannedTrack(
                    track_key="emb:audio:1",
                    source="embedded",
                    track_type="audio",
                    source_path=r"D:\src\ep01.mkv",
                    source_track_id=1,
                    enabled=True,
                    language_label="日语",
                    bcp47="ja",
                    iso639_2="jpn",
                ),
                PlannedTrack(
                    track_key="emb:audio:2",
                    source="embedded",
                    track_type="audio",
                    source_path=r"D:\src\ep01.mkv",
                    source_track_id=2,
                    enabled=False,
                    language_label="英语",
                    bcp47="en",
                    iso639_2="eng",
                ),
                PlannedTrack(
                    track_key="ext:s1",
                    source="external",
                    track_type="subtitle",
                    source_path=r"D:\src\ep01.ass",
                    source_track_id=None,
                    enabled=True,
                    language_label="特效",
                    bcp47="und",
                    iso639_2="und",
                    track_name="特效",
                    is_default=False,
                    is_forced=True,
                ),
            ],
        )
        cmd = build_mkvmerge_command(plan)
        self.assertIn("--audio-tracks", cmd)
        self.assertEqual(cmd[cmd.index("--audio-tracks") + 1], "1")
        self.assertIn("--forced-display-flag", cmd)
        self.assertIn("0:yes", cmd)
        self.assertIn("0:no", cmd)

    def test_select_ui_language_and_probe_command_compatibility(self) -> None:
        self.assertIsNone(_select_ui_language("non-existent-mkvmerge"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "mkvmerge"
            fake_bin.write_text("", encoding="utf-8")
            video = root / "ep01.mkv"
            video.write_bytes(b"stub")

            cases = [
                ("可用翻译:\n  en (English)\n  zh_CN (Chinese)\n", "en"),
                ("Available translations:\n  de (German)\n  en_US (English)\n", "en_US"),
                ("Available translations:\n  de (German)\n  zh_CN (Chinese)\n", None),
            ]
            for list_stdout, expected in cases:
                _select_ui_language.cache_clear()
                with mock.patch(
                    "mkv_hub.mux_core.backend.subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        args=[],
                        returncode=0,
                        stdout=list_stdout,
                        stderr="",
                    ),
                ):
                    self.assertEqual(_select_ui_language(str(fake_bin)), expected)

            # Verify probe omits --ui-language when no en/en_US translation exists.
            _select_ui_language.cache_clear()
            plan = EpisodePlan(
                video=_sample_video(str(video)),
                output_dir=str(root),
                output_filename="out.mkv",
                output_path=str(root / "out.mkv"),
            )
            backend = MkvmergeBackend()
            seen_cmds: list[list[str]] = []

            def _fake_run(cmd, **kwargs):
                seen_cmds.append(list(cmd))
                if "--ui-language" in cmd and "list" in cmd:
                    return subprocess.CompletedProcess(
                        args=cmd,
                        returncode=0,
                        stdout="Available translations:\n  de (German)\n",
                        stderr="",
                    )
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=0,
                    stdout=json.dumps({"container": {"type": "Matroska"}, "tracks": []}),
                    stderr="",
                )

            with (
                mock.patch.object(
                    backend,
                    "detect_tools",
                    return_value=FakeMuxBackend().detect_tools().__class__(
                        mkvmerge_available=True,
                        mkvmerge_path=str(fake_bin),
                        mkvmerge_version="mkvmerge v74.0.0",
                    ),
                ),
                mock.patch("mkv_hub.mux_core.backend.subprocess.run", side_effect=_fake_run),
            ):
                backend.probe(str(video))
                cmd_built = build_mkvmerge_command(plan, mkvmerge_bin=str(fake_bin))

            self.assertEqual(seen_cmds[-1], [str(fake_bin), "-J", str(video)])
            self.assertNotIn("--ui-language", cmd_built)
            _select_ui_language.cache_clear()

    @unittest.skipUnless(
        detect_tools().mkvmerge_available,
        "mkvmerge not available on PATH or default Windows path",
    )
    def test_real_mkvmerge_probe_and_mux(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ass_a = root / "base.ass"
            ass_a.write_text(
                "[Script Info]\nScriptType: v4.00+\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hello\n",
                encoding="utf-8",
            )
            seed_mkv = root / "seed.mkv"
            tools = detect_tools()
            proc = subprocess.run(
                [tools.mkvmerge_path, "--output", str(seed_mkv), str(ass_a)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

            backend = MkvmergeBackend()
            probed = backend.probe(str(seed_mkv))
            self.assertEqual(probed.container, "Matroska")
            self.assertEqual(len(probed.tracks), 1)
            self.assertEqual(probed.tracks[0].track_type, "subtitle")

            gbk_ass = root / "ext_gbk.ass"
            gbk_ass.write_bytes(
                (
                    "[Script Info]\nScriptType: v4.00+\n\n"
                    "[V4+ Styles]\n"
                    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                    "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
                    "[Events]\n"
                    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                    "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,测试中文字幕\n"
                ).encode("gbk")
            )
            out_mkv = root / "out" / "remuxed.mkv"
            plan = EpisodePlan(
                video=_sample_video(str(seed_mkv)),
                output_dir=str(out_mkv.parent),
                output_filename="remuxed.mkv",
                output_path=str(out_mkv),
                tracks=[
                    PlannedTrack(
                        track_key="emb:subtitle:0",
                        source="embedded",
                        track_type="subtitle",
                        source_path=str(seed_mkv),
                        source_track_id=0,
                        enabled=True,
                        language_label="英语",
                        bcp47="en",
                        iso639_2="eng",
                        track_name="Original",
                        is_default=False,
                    ),
                    PlannedTrack(
                        track_key="ext:s1",
                        source="external",
                        track_type="subtitle",
                        source_path=str(gbk_ass),
                        source_track_id=None,
                        enabled=True,
                        language_label="简体",
                        bcp47="zh-Hans",
                        iso639_2="chi",
                        track_name="简体",
                        is_default=True,
                        source_encoding="gbk",
                        needs_transcode=True,
                    ),
                ],
            )
            res = backend.mux(plan, duplicate_policy="rename")
            self.assertTrue(res.success, res.error_message)
            self.assertTrue(out_mkv.exists())

            probed_out = backend.probe(str(out_mkv))
            self.assertEqual(len(probed_out.tracks), 2)
            self.assertFalse(probed_out.tracks[0].is_default)
            self.assertTrue(probed_out.tracks[1].is_default)
            self.assertEqual(probed_out.tracks[1].language_label, "简体")

    def test_real_backend_mux_with_mocked_popen_progress_and_atomic_replace(self) -> None:
        import io

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video_path = root / "ep01.mkv"
            video_path.write_bytes(b"video")
            out_file = root / "out" / "ep01.mkv"
            plan = EpisodePlan(
                video=_sample_video(str(video_path)),
                output_dir=str(out_file.parent),
                output_filename="ep01.mkv",
                output_path=str(out_file),
            )

            class _FakeProc:
                def __init__(self, cmd, **kwargs):
                    out_idx = cmd.index("--output") + 1
                    Path(cmd[out_idx]).write_bytes(b"muxed-mkv")
                    self.stdout = io.BytesIO(b"Progress: 10%\rProgress: 55%\rProgress: 100%\n")
                    self.returncode = 0

                def poll(self):
                    return 0

                def terminate(self):
                    pass

                def kill(self):
                    pass

                def wait(self, timeout=None):
                    return 0

            backend = MkvmergeBackend()
            seen: list[int] = []
            with (
                mock.patch.object(
                    backend,
                    "detect_tools",
                    return_value=FakeMuxBackend().detect_tools(),
                ),
                mock.patch("mkv_hub.mux_core.backend.subprocess.Popen", side_effect=_FakeProc),
            ):
                res = backend.mux(plan, duplicate_policy="rename", on_progress=seen.append)

            self.assertTrue(res.success, res.error_message)
            self.assertEqual(seen, [10, 55, 100])
            self.assertTrue(out_file.exists())
            self.assertEqual(out_file.read_bytes(), b"muxed-mkv")
            self.assertEqual(list(out_file.parent.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
