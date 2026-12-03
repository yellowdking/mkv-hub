"""Unit tests for ui_app HTTP API routes, state orchestration, and desktop helpers."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from mkv_hub.contracts import EmbeddedTrack, MediaProbeResult
from mkv_hub.mux_core import FakeMuxBackend
from mkv_hub.ui_app.desktop import extract_drop_paths
from mkv_hub.ui_app.main import build_parser
from mkv_hub.ui_app.server import DialogHandlers, create_http_server
from mkv_hub.ui_app.state import AppService


class _HttpClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def request(
        self, method: str, path: str, payload: dict | None = None
    ) -> tuple[int, dict]:
        data = (
            json.dumps(payload).encode("utf-8") if payload is not None else None
        )
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8")
            exc.close()
            parsed = json.loads(body) if body else {}
            return exc.code, parsed

    def get_raw(self, path: str) -> tuple[int, str]:
        try:
            with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8")
            exc.close()
            return exc.code, body


class UiAppApiAndStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.media_dir = self.root / "Show"
        self.media_dir.mkdir()
        self.out_dir = self.root / "Out"
        self.out_dir.mkdir()

        # Two episodes + matched ASS subtitles + one unmatched subtitle.
        self.ep1 = self.media_dir / "[Group] Show - 01 [1080p].mkv"
        self.ep2 = self.media_dir / "[Group] Show - 02 [1080p].mkv"
        self.sub1 = self.media_dir / "[Group] Show - 01 [1080p].sc.ass"
        self.sub2 = self.media_dir / "[Group] Show - 02 [1080p].sc.ass"
        self.sub_extra = self.media_dir / "bonus_track.srt"

        self.ep1.write_bytes(b"video-1")
        self.ep2.write_bytes(b"video-2")
        ass_body = (
            "[Script Info]\nTitle: Test\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname\nStyle: Default,Arial\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Text\n"
            "Dialogue: 0,0:00:01.00,0:00:03.00,Default,你好世界\n"
        )
        self.sub1.write_text(ass_body, encoding="utf-8")
        self.sub2.write_text(ass_body, encoding="utf-8")
        self.sub_extra.write_text(
            "1\n00:00:01,000 --> 00:00:02,000\nHello world\n",
            encoding="utf-8",
        )

        probe_map = {
            str(self.ep1): MediaProbeResult(
                path=str(self.ep1),
                container="Matroska",
                tracks=[
                    EmbeddedTrack(track_id=0, track_type="video", codec="HEVC"),
                    EmbeddedTrack(
                        track_id=1,
                        track_type="audio",
                        codec="AAC",
                        language="ja",
                        language_label="日语",
                        is_default=True,
                    ),
                    EmbeddedTrack(
                        track_id=2,
                        track_type="subtitle",
                        codec="ASS",
                        language="en",
                        language_label="英语",
                        is_default=True,
                    ),
                ],
            ),
            str(self.ep2): MediaProbeResult(
                path=str(self.ep2),
                container="Matroska",
                tracks=[
                    EmbeddedTrack(track_id=0, track_type="video", codec="HEVC"),
                    EmbeddedTrack(
                        track_id=1,
                        track_type="audio",
                        codec="AAC",
                        language="ja",
                        language_label="日语",
                        is_default=True,
                    ),
                    EmbeddedTrack(
                        track_id=2,
                        track_type="subtitle",
                        codec="ASS",
                        language="en",
                        language_label="英语",
                        is_default=True,
                    ),
                ],
            ),
        }
        self.backend = FakeMuxBackend(
            probe_map=probe_map,
            step_delay=0.01,
            progress_steps=(50, 100),
            write_output=True,
        )
        self.service = AppService(
            backend=self.backend,
            use_mock=True,
            config_path=self.root / "config.json",
        )
        self.dialogs = DialogHandlers(
            pick_files=lambda: [str(self.ep1)],
            pick_folder=lambda: [str(self.media_dir)],
            pick_output_dir=lambda: str(self.out_dir),
        )
        self.server = create_http_server(
            self.service, host="127.0.0.1", port=0, dialogs=self.dialogs
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        port = self.server.server_address[1]
        self.client = _HttpClient(f"http://127.0.0.1:{port}")

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.service.shutdown()
        self._tmp.cleanup()

    def test_static_assets_and_path_traversal_guard(self) -> None:
        status, html = self.client.get_raw("/")
        self.assertEqual(status, 200)
        self.assertIn("mkv-hub", html)

        status_css, css = self.client.get_raw("/styles.css")
        self.assertEqual(status_css, 200)
        self.assertIn(".topbar", css)

        status_js, js = self.client.get_raw("/app.js")
        self.assertEqual(status_js, 200)
        self.assertIn("applyState", js)

        status_trav, _ = self.client.get_raw("/../../pyproject.toml")
        self.assertEqual(status_trav, 404)

        status_health, health = self.client.request("GET", "/api/health")
        self.assertEqual(status_health, 200)
        self.assertTrue(health["ok"])

    def test_import_pending_override_sync_reset_and_preview(self) -> None:
        status, state = self.client.request(
            "POST", "/api/import", {"paths": [str(self.media_dir)]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(state["groups"]), 1)
        group = state["groups"][0]
        self.assertEqual(group["total_videos"], 2)
        self.assertEqual(group["matched_count"], 2)

        # Unmatched bonus_track.srt appears in pending_subtitles.
        pending = state["pending_subtitles"]
        self.assertEqual(len(pending), 1)
        bonus_id = pending[0]["subtitle_id"]
        vid1 = group["videos"][0]["id"]
        vid2 = group["videos"][1]["id"]

        # Assign bonus_track.srt to video 1.
        status, state = self.client.request(
            "POST",
            "/api/pending/assign",
            {"subtitle_id": bonus_id, "video_id": vid1, "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(state["pending_subtitles"]), 0)
        plan1 = state["plans_by_video"][vid1]
        self.assertTrue(
            any(t["filename"] == "bonus_track.srt" and t["enabled"] for t in plan1["tracks"])
        )

        # Override track_name on external sub 1, and language_label on embedded audio 1.
        ext_sub1 = next(
            t for t in plan1["tracks"] if t["source"] == "external" and t["filename"].endswith(".ass")
        )
        emb_audio1 = next(
            t for t in plan1["tracks"] if t["source"] == "embedded" and t["track_type"] == "audio"
        )
        status, state = self.client.request(
            "POST",
            "/api/episode/override",
            {
                "video_id": vid1,
                "output_name": "Ep01_Custom",
                "keep_original_subs": True,
                "track": {
                    "track_key": ext_sub1["track_key"],
                    "track_name": "简体中文",
                    "is_default": True,
                },
            },
        )
        self.assertEqual(status, 200)
        status, state = self.client.request(
            "POST",
            "/api/episode/override",
            {
                "video_id": vid1,
                "track": {
                    "track_key": emb_audio1["track_key"],
                    "language_label": "简日",
                    "track_name": "日语原声",
                },
            },
        )
        self.assertEqual(status, 200)
        plan1 = state["plans_by_video"][vid1]
        self.assertEqual(plan1["output_filename"], "Ep01_Custom.mkv")
        updated_sub1 = next(
            t for t in plan1["tracks"] if t["track_key"] == ext_sub1["track_key"]
        )
        self.assertEqual(updated_sub1["track_name"], "简体中文")
        self.assertTrue(updated_sub1["is_default"])
        # Single default invariant across subtitles.
        default_subs = [
            t for t in plan1["tracks"] if t["track_type"] == "subtitle" and t["is_default"]
        ]
        self.assertEqual(len(default_subs), 1)

        # Sync group policy from episode 1 to episode 2.
        status, state = self.client.request(
            "POST",
            "/api/group/sync",
            {"group_key": group["group_key"], "source_video_id": vid1},
        )
        self.assertEqual(status, 200)
        plan2 = state["plans_by_video"][vid2]
        self.assertTrue(
            any(
                t["source"] == "embedded"
                and t["track_type"] == "subtitle"
                and t["enabled"]
                for t in plan2["tracks"]
            )
        )
        synced_ext2 = next(
            t
            for t in plan2["tracks"]
            if t["source"] == "external" and t["filename"].endswith(".ass")
        )
        synced_audio2 = next(
            t
            for t in plan2["tracks"]
            if t["source"] == "embedded" and t["track_type"] == "audio"
        )
        self.assertEqual(synced_ext2["track_name"], "简体中文")
        self.assertEqual(synced_audio2["language_label"], "简日")
        self.assertEqual(synced_audio2["track_name"], "日语原声")

        # Subsequent episode override (output_name) on episode 2 must preserve synced track overrides and font computation.
        status, state = self.client.request(
            "POST",
            "/api/episode/override",
            {"video_id": vid2, "output_name": "Ep02_AfterSync"},
        )
        self.assertEqual(status, 200)
        plan2_after = state["plans_by_video"][vid2]
        self.assertEqual(plan2_after["output_filename"], "Ep02_AfterSync.mkv")
        ext2_after = next(
            t for t in plan2_after["tracks"] if t["track_key"] == synced_ext2["track_key"]
        )
        audio2_after = next(
            t for t in plan2_after["tracks"] if t["track_key"] == synced_audio2["track_key"]
        )
        self.assertEqual(ext2_after["track_name"], "简体中文")
        self.assertEqual(audio2_after["language_label"], "简日")
        self.assertEqual(audio2_after["track_name"], "日语原声")
        self.assertIn("Arial", plan2_after["missing_fonts"])

        # Preview command without touching disk.
        status, preview = self.client.request(
            "GET", f"/api/episode/preview?video_id={vid1}"
        )
        self.assertEqual(status, 200)
        self.assertIn("--output", preview["command"])
        self.assertFalse(Path(preview["output_path"]).exists())

        # Reset episode 1 overrides.
        status, state = self.client.request(
            "POST", "/api/episode/reset", {"video_id": vid1}
        )
        self.assertEqual(status, 200)
        self.assertNotIn(vid1, state["overrides_by_video"])

        # Clear workbench.
        status, state = self.client.request("POST", "/api/clear", {})
        self.assertEqual(status, 200)
        self.assertEqual(state["groups"], [])

    def test_presets_settings_dialogs_and_overwrite_confirmation(self) -> None:
        # Presets CRUD.
        status, state = self.client.request(
            "POST",
            "/api/presets",
            {
                "name": "测试预设",
                "default_priority_key": "简体优先",
                "duplicate_policy": "overwrite",
                "output_dir": str(self.out_dir),
                "keep_original_audio": True,
                "keep_original_subs": False,
                "attach_fonts": True,
            },
        )
        self.assertEqual(status, 200)
        created = next(p for p in state["presets"] if p["name"] == "测试预设")

        status, state = self.client.request(
            "POST", "/api/presets/select", {"preset_id": created["id"]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(state["active_preset_id"], created["id"])

        # Default preset cannot be deleted.
        status_del_def, _ = self.client.request("DELETE", "/api/presets/default")
        self.assertEqual(status_del_def, 400)

        status_del, state = self.client.request(
            "DELETE", f"/api/presets/{created['id']}"
        )
        self.assertEqual(status_del, 200)
        self.assertFalse(any(p["id"] == created["id"] for p in state["presets"]))

        # Settings clamping and persistence.
        status, state = self.client.request(
            "POST",
            "/api/settings",
            {
                "concurrency": 99,
                "duplicate_policy": "overwrite",
                "output_dir": str(self.out_dir),
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(state["settings"]["concurrency"], 4)
        self.assertEqual(state["settings"]["duplicate_policy"], "overwrite")

        # Import via dialog bridge & check overwrite confirmation.
        status, dlg_res = self.client.request("POST", "/api/dialog/folder", {})
        self.assertEqual(status, 200)
        self.assertTrue(dlg_res["supported"])

        # Create conflicting output file on disk to trigger 409 confirmation.
        first_vid = dlg_res["state"]["videos"][0]["id"]
        target_out = Path(dlg_res["state"]["plans_by_video"][first_vid]["output_path"])
        target_out.write_bytes(b"existing")

        status, start_res = self.client.request(
            "POST", "/api/queue/start", {"confirmed_overwrite": False}
        )
        self.assertEqual(status, 409)
        self.assertTrue(start_res["needs_confirm"])
        self.assertIn(str(target_out), start_res["conflicts"])

        # Confirmed start runs FakeMuxBackend jobs to completion.
        status, start_ok = self.client.request(
            "POST", "/api/queue/start", {"confirmed_overwrite": True}
        )
        self.assertEqual(status, 200)
        self.assertFalse(start_ok["needs_confirm"])

        deadline = time.monotonic() + 5.0
        jobs = []
        while time.monotonic() < deadline:
            _, q = self.client.request("GET", "/api/queue")
            jobs = q["queue"]
            if jobs and all(j["status"] == "done" for j in jobs):
                break
            time.sleep(0.05)
        self.assertTrue(jobs and all(j["status"] == "done" for j in jobs))

        status, state = self.client.request("POST", "/api/queue/clear_done", {})
        self.assertEqual(status, 200)
        self.assertEqual(state["queue"], [])

    def test_desktop_dnd_and_cli_args(self) -> None:
        paths = extract_drop_paths(
            {
                "dataTransfer": {
                    "files": [
                        {"name": "a.mkv", "pywebviewFullPath": "C:\\media\\a.mkv"},
                        {"name": "b.ass", "path": "C:\\media\\b.ass"},
                        {"name": "empty"},
                    ]
                }
            }
        )
        self.assertEqual(paths, ["C:\\media\\a.mkv", "C:\\media\\b.ass"])
        self.assertEqual(extract_drop_paths({}), [])

        args = build_parser().parse_args(["--web", "--port", "8765", "--mock", "--no-open"])
        self.assertTrue(args.web)
        self.assertEqual(args.port, 8765)
        self.assertTrue(args.mock)
        self.assertTrue(args.no_open)


if __name__ == "__main__":
    unittest.main()