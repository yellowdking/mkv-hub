"""End-to-end smoke tests spanning sub_engine, mux_core, and ui_app HTTP API."""

from __future__ import annotations

import json
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from mkv_hub.contracts import MuxPreset
from mkv_hub.mux_core import FakeMuxBackend, MuxCore, MuxQueueManager
from mkv_hub.sub_engine import SubtitleEngine
from mkv_hub.ui_app.server import create_http_server
from mkv_hub.ui_app.state import AppService


def _build_minimal_ttf(family_name: str) -> bytes:
    """Build a minimal valid SFNT/TTF binary with a single Unicode name record."""
    encoded = family_name.encode("utf-16-be")
    record = struct.pack(">HHHHHH", 3, 1, 0x0409, 1, len(encoded), 0)
    string_offset = 6 + 12
    name_table = struct.pack(">HHH", 0, 1, string_offset) + record + encoded
    header = b"\x00\x01\x00\x00" + struct.pack(">HHHH", 1, 16, 0, 0)
    table_dir = struct.pack(">4sIII", b"name", 0, 28, len(name_table))
    return header + table_dir + name_table


def _make_bilingual_ass(
    font_name: str,
    lines: list[tuple[str, str, str]],
) -> str:
    """Create minimal ASS subtitle text referencing font_name."""
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1920\n"
        "PlayResY: 1080\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font_name},48,&H00FFFFFF,&H000000FF,&H00000000,"
        "&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = [
        f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}"
        for start, end, text in lines
    ]
    return header + "\n".join(events) + "\n"


def _http_json(
    base_url: str,
    method: str,
    path: str,
    payload: dict | None = None,
) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(
        f"{base_url}{path}", data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        exc.close()
        return exc.code, json.loads(body) if body else {}


class EndToEndSmokeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.library_dir = self.root / "MediaLib"
        self.library_dir.mkdir()
        self.media_dir = self.library_dir / "Anime"
        self.media_dir.mkdir()
        self.fonts_dir = self.media_dir / "Fonts"
        self.fonts_dir.mkdir()
        self.out_dir = self.root / "Output"
        self.out_dir.mkdir()

        # Dummy video files.
        self.ep1 = self.media_dir / "[Group] Demo Show - 01 [1080p].mkv"
        self.ep2 = self.media_dir / "[Group] Demo Show - 02 [1080p].mkv"
        self.ep1.write_bytes(b"fake-mkv-01")
        self.ep2.write_bytes(b"fake-mkv-02")

        # Valid SFNT font referenced by ASS styles.
        self.font_path = self.fonts_dir / "demo_font_01.ttf"
        self.font_path.write_bytes(_build_minimal_ttf("Demo Sans SC"))

        # Episode 1: GB18030 bilingual Simplified Chinese + Japanese ASS, plus UTF-8 SRT.
        sc_ass = _make_bilingual_ass(
            "Demo Sans SC",
            [
                ("0:00:01.00", "0:00:03.00", "这是一段简体中文字幕\\Nこれは日本語です"),
                ("0:00:04.00", "0:00:06.00", "继续测试编码识别与转换\\Nテストを続けます"),
                ("0:00:07.00", "0:00:09.00", "简体中文双语对齐测试\\N日本語の行です"),
            ],
        )
        self.sub1_ass = self.media_dir / "[Group] Demo Show - 01 [1080p].chs&jpn.ass"
        self.sub1_ass.write_bytes(sc_ass.encode("gb18030"))

        self.sub1_srt = self.media_dir / "[Group] Demo Show - 01 [1080p].chs.srt"
        self.sub1_srt.write_text(
            "1\n00:00:01,000 --> 00:00:03,000\n这是简体纯文本字幕\n",
            encoding="utf-8",
        )

        # Episode 2: UTF-8 bilingual Traditional Chinese + Japanese ASS.
        tc_ass = _make_bilingual_ass(
            "Demo Sans SC",
            [
                ("0:00:01.00", "0:00:03.00", "這是一段繁體中文字幕\\Nこれは日本語です"),
                ("0:00:04.00", "0:00:06.00", "繁體中文語言辨識測試\\Nテストを続けます"),
                ("0:00:07.00", "0:00:09.00", "請確認字體與雙語軌道\\N日本語の行です"),
            ],
        )
        self.sub2_ass = self.media_dir / "[Group] Demo Show - 02 [1080p].cht&jpn.ass"
        self.sub2_ass.write_text(tc_ass, encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_core_pipeline_scan_match_plan_and_queue(self) -> None:
        engine = SubtitleEngine()
        inventory = engine.scan_sources([str(self.media_dir)])
        self.assertEqual(len(inventory.videos), 2)
        self.assertEqual(len(inventory.subtitles), 3)
        self.assertEqual(len(inventory.fonts), 1)
        self.assertIn("Demo Sans SC", inventory.fonts[0].family_names)

        report = engine.match_episodes(inventory)
        self.assertEqual(len(report.groups), 1)
        group = report.groups[0]
        self.assertEqual(group.matched_count, 2)
        self.assertEqual(group.total_videos, 2)

        backend = FakeMuxBackend(step_delay=0.01, progress_steps=(50, 100), write_output=True)
        core = MuxCore(backend=backend)
        preset = MuxPreset(
            id="e2e",
            name="E2E",
            keep_original_audio=True,
            keep_original_subs=False,
            attach_fonts=True,
            default_priority_key="双语优先",
            duplicate_policy="rename",
            output_dir=str(self.out_dir),
        )

        plans = []
        for video in group.videos:
            probe = core.probe_video(video.path)
            bindings = group.bindings_by_video[video.id]
            plan = core.build_episode_plan(
                video,
                probe,
                bindings,
                inventory,
                preset,
                sub_engine=engine,
            )
            plans.append(plan)

        ep1_plan = next(p for p in plans if p.video.path == str(self.ep1))
        ep1_ext_subs = [t for t in ep1_plan.tracks if t.source == "external"]
        self.assertEqual(len(ep1_ext_subs), 2)
        default_subs = [t for t in ep1_plan.tracks if t.track_type == "subtitle" and t.is_default]
        self.assertEqual(len(default_subs), 1)
        self.assertEqual(default_subs[0].language_label, "双语")
        self.assertEqual(default_subs[0].bcp47, "zh-Hans")
        self.assertTrue(default_subs[0].needs_transcode)
        self.assertEqual(ep1_plan.attached_fonts, [str(self.font_path)])

        ep2_plan = next(p for p in plans if p.video.path == str(self.ep2))
        ep2_default = next(t for t in ep2_plan.tracks if t.track_type == "subtitle" and t.is_default)
        self.assertEqual(ep2_default.language_label, "双语")
        self.assertEqual(ep2_default.bcp47, "zh-Hant")
        self.assertFalse(ep2_default.needs_transcode)

        queue = MuxQueueManager(backend, concurrency=2, duplicate_policy="rename")
        queue.enqueue_many(plans)
        queue.start()
        try:
            finished = queue.wait_all(timeout=10)
            self.assertTrue(finished)
        finally:
            queue.stop(wait=True, timeout=5)

        jobs = queue.list_jobs()
        self.assertEqual(len(jobs), 2)
        self.assertTrue(all(job.status == "done" for job in jobs))
        for job in jobs:
            self.assertTrue(Path(job.output_path).is_file())

        self.assertIn(str(self.sub1_ass), backend.transcoded_contents)
        self.assertIn("这是一段简体中文字幕", backend.transcoded_contents[str(self.sub1_ass)])
        self.assertTrue(
            any("--attach-file" in cmd and str(self.font_path) in cmd for cmd in backend.commands)
        )

    def test_http_api_end_to_end_workflow(self) -> None:
        backend = FakeMuxBackend(step_delay=0.01, progress_steps=(50, 100), write_output=True)
        service = AppService(
            backend=backend,
            use_mock=True,
            config_path=self.root / "config.json",
        )
        server = create_http_server(service, host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_address[1]}"

        try:
            status, health = _http_json(base_url, "GET", "/api/health")
            self.assertEqual(status, 200)
            self.assertTrue(health["ok"])

            status, init_state = _http_json(base_url, "GET", "/api/state")
            self.assertEqual(status, 200)
            self.assertNotIn("presets", init_state)
            self.assertEqual(
                init_state["settings"]["default_priority_key"], "双语优先"
            )
            self.assertTrue(init_state["settings"]["keep_original_subs"])
            self.assertFalse(init_state["settings"]["attach_fonts"])
            self.assertFalse(init_state["settings"]["drop_compat_audio"])
            self.assertIn("双语优先", init_state["priority_keys"])

            status, state = _http_json(
                base_url,
                "POST",
                "/api/settings",
                {
                    "default_priority_key": "双语优先",
                    "duplicate_policy": "rename",
                    "input_dir": str(self.library_dir),
                    "output_dir": str(self.out_dir),
                    "keep_original_audio": True,
                    "keep_original_subs": False,
                    "attach_fonts": True,
                },
            )
            self.assertEqual(status, 200)
            self.assertEqual(state["settings"]["default_priority_key"], "双语优先")

            # Scan library_dir via /api/media/scan and verify Anime folder is discovered.
            status, scan_state = _http_json(base_url, "POST", "/api/media/scan", {})
            self.assertEqual(status, 200)
            self.assertTrue(
                any(
                    s["name"] == "Anime" and s["kind"] == "folder" and s["video_count"] == 2
                    for s in scan_state["media_sources"]
                )
            )

            status, state = _http_json(
                base_url,
                "POST",
                "/api/import",
                {"paths": [str(self.media_dir)], "replace": True},
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(state["groups"]), 1)
            group = state["groups"][0]
            self.assertEqual(group["matched_count"], 2)

            ep1_vid = next(
                v["id"] for v in group["videos"] if v["path"] == str(self.ep1)
            )
            ep1_plan = state["plans_by_video"][ep1_vid]
            self.assertEqual(ep1_plan["attached_fonts"], [str(self.font_path)])
            self.assertTrue(
                any(
                    t["source"] == "external"
                    and t["language_label"] == "双语"
                    and t["is_default"]
                    for t in ep1_plan["tracks"]
                )
            )

            status, preview = _http_json(
                base_url, "GET", f"/api/episode/preview?video_id={ep1_vid}"
            )
            self.assertEqual(status, 200)
            self.assertIn("--attach-file", preview["command"])
            self.assertFalse(Path(preview["output_path"]).exists())

            status, state = _http_json(
                base_url,
                "POST",
                "/api/episode/override",
                {"video_id": ep1_vid, "output_name": "E2E_EP01"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(
                state["plans_by_video"][ep1_vid]["output_filename"],
                "E2E_EP01.mkv",
            )

            status, start_res = _http_json(base_url, "POST", "/api/queue/start", {})
            self.assertEqual(status, 200)
            self.assertFalse(start_res.get("needs_confirm", False))

            deadline = time.monotonic() + 10.0
            jobs: list[dict] = []
            while time.monotonic() < deadline:
                status, q_res = _http_json(base_url, "GET", "/api/queue")
                self.assertEqual(status, 200)
                jobs = q_res["queue"]
                if jobs and all(j["status"] in {"done", "failed", "cancelled"} for j in jobs):
                    break
                time.sleep(0.05)

            self.assertEqual(len(jobs), 2)
            self.assertTrue(all(j["status"] == "done" for j in jobs))
            self.assertTrue(any(j["title"] == "E2E_EP01" for j in jobs))
            for job in jobs:
                self.assertTrue(Path(job["output_path"]).is_file())
            self.assertTrue((self.out_dir / "E2E_EP01.mkv").is_file())
            self.assertIn(str(self.sub1_ass), backend.transcoded_contents)
        finally:
            server.shutdown()
            server.server_close()
            service.shutdown()


if __name__ == "__main__":
    unittest.main()
