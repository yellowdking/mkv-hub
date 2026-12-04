"""Unit tests for ui_app HTTP API routes, state orchestration, and desktop helpers."""

from __future__ import annotations

import http.cookiejar
import importlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from mkv_hub.contracts import EmbeddedTrack, MediaProbeResult
from mkv_hub.mux_core import FakeMuxBackend
from mkv_hub.ui_app.auth import AuthManager, hash_password, verify_password
from mkv_hub.ui_app.desktop import extract_drop_paths
from mkv_hub.ui_app.main import build_parser
from mkv_hub.ui_app.server import DialogHandlers, create_http_server, list_filesystem
from mkv_hub.ui_app.state import AppService, is_desktop_open_supported

ui_main = importlib.import_module("mkv_hub.ui_app.main")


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
        self.assertEqual(args.host, "127.0.0.1")

    def test_host_port_env_and_wildcard_browser_url(self) -> None:
        with patch.dict(
            os.environ,
            {"MKV_HUB_HOST": "0.0.0.0", "MKV_HUB_PORT": "8090"},
        ):
            args = build_parser().parse_args(["--web"])
            self.assertEqual(args.host, "0.0.0.0")
            self.assertEqual(args.port, 8090)

        with patch.dict(os.environ, {"MKV_HUB_PORT": "not-a-number"}):
            args = build_parser().parse_args([])
            self.assertEqual(args.port, 0)

        with patch.dict(os.environ, {"MKV_HUB_PORT": "99999"}):
            args = build_parser().parse_args([])
            self.assertEqual(args.port, 0)

        for wildcard_host in ("0.0.0.0", "::"):
            fake_server = MagicMock()
            fake_server.server_address = (wildcard_host, 18080)
            with (
                patch.object(ui_main, "AppService") as mock_service_cls,
                patch.object(
                    ui_main, "create_http_server", return_value=fake_server
                ) as mock_create,
                patch.object(ui_main.webbrowser, "open") as mock_open,
                patch.object(ui_main.time, "sleep", side_effect=KeyboardInterrupt),
            ):
                rc = ui_main.main(
                    ["--web", "--host", wildcard_host, "--port", "18080", "--mock"]
                )
            self.assertEqual(rc, 0)
            mock_create.assert_called_once()
            self.assertEqual(mock_create.call_args.kwargs["host"], wildcard_host)
            self.assertEqual(mock_create.call_args.kwargs["port"], 18080)
            mock_open.assert_called_once_with("http://127.0.0.1:18080/")
            mock_service_cls.return_value.shutdown.assert_called_once()

    def test_headless_open_dir_protection(self) -> None:
        with patch.dict(os.environ, {"MKV_HUB_CONTAINER": "1"}):
            self.assertFalse(is_desktop_open_supported())
            status_state, state = self.client.request("GET", "/api/state")
            self.assertEqual(status_state, 200)
            self.assertFalse(state["tools"]["desktop_open_supported"])

            status_open, payload = self.client.request(
                "POST", "/api/queue/open_dir", {"path": str(self.out_dir)}
            )
            self.assertEqual(status_open, 400)
            self.assertEqual(payload["error"], "当前环境不支持打开目录")

        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "platform", "linux"),
            patch("mkv_hub.ui_app.state.shutil.which", return_value=None),
        ):
            self.assertFalse(is_desktop_open_supported())

        with (
            patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True),
            patch.object(sys, "platform", "linux"),
            patch("mkv_hub.ui_app.state.shutil.which", return_value=None),
        ):
            self.assertTrue(is_desktop_open_supported())

    def test_fs_list_endpoint_and_filters(self) -> None:
        browse_root = self.root / "Browse"
        browse_root.mkdir()
        (browse_root / "zeta").mkdir()
        (browse_root / "alpha").mkdir()
        (browse_root / ".hidden_dir").mkdir()
        (browse_root / ".hidden.mkv").write_bytes(b"h")
        (browse_root / "movie.mkv").write_bytes(b"v")
        (browse_root / "subs.ass").write_text("", encoding="utf-8")
        (browse_root / "readme.txt").write_text("ignore", encoding="utf-8")

        q_dirs = urllib.parse.urlencode({"path": str(browse_root), "include_files": "0"})
        status, data_dirs = self.client.request("GET", f"/api/fs/list?{q_dirs}")
        self.assertEqual(status, 200)
        self.assertEqual(data_dirs["current_path"], str(browse_root.resolve()))
        self.assertEqual(data_dirs["parent_path"], str(self.root.resolve()))
        self.assertTrue(isinstance(data_dirs["roots"], list))
        self.assertEqual(
            [(e["name"], e["is_dir"]) for e in data_dirs["entries"]],
            [("alpha", True), ("zeta", True)],
        )

        q_files = urllib.parse.urlencode({"path": str(browse_root), "include_files": "1"})
        status, data_files = self.client.request("GET", f"/api/fs/list?{q_files}")
        self.assertEqual(status, 200)
        self.assertEqual(
            [(e["name"], e["is_dir"]) for e in data_files["entries"]],
            [
                ("alpha", True),
                ("zeta", True),
                ("movie.mkv", False),
                ("subs.ass", False),
            ],
        )

        with patch.dict(os.environ, {"MKV_HUB_MEDIA_DIR": str(browse_root)}):
            status, default_res = self.client.request("GET", "/api/fs/list")
            self.assertEqual(status, 200)
            self.assertEqual(default_res["current_path"], str(browse_root.resolve()))
            self.assertTrue(
                any(r["path"] == str(browse_root.resolve()) for r in default_res["roots"])
            )

        q_missing = urllib.parse.urlencode({"path": str(self.root / "no_such_dir")})
        status_missing, _ = self.client.request("GET", f"/api/fs/list?{q_missing}")
        self.assertEqual(status_missing, 404)

        # Verify POSIX root system directory filtering.
        fake_entries = [
            SimpleNamespace(name="proc", path="/proc", is_dir=lambda: True, is_file=lambda: False),
            SimpleNamespace(name="etc", path="/etc", is_dir=lambda: True, is_file=lambda: False),
            SimpleNamespace(name="media", path="/media", is_dir=lambda: True, is_file=lambda: False),
            SimpleNamespace(name="data", path="/data", is_dir=lambda: True, is_file=lambda: False),
            SimpleNamespace(name=".dockerenv", path="/.dockerenv", is_dir=lambda: False, is_file=lambda: True),
        ]

        class _FakeScanCtx:
            def __enter__(self) -> list:
                return fake_entries

            def __exit__(self, *args: object) -> None:
                return None

        class _FakePosixPath:
            def __init__(self, p: str) -> None:
                self._p = p
                self.name = Path(p).name

            @classmethod
            def home(cls) -> _FakePosixPath:
                return cls("/home/user")

            def expanduser(self) -> _FakePosixPath:
                return self

            def is_dir(self) -> bool:
                return True

            def resolve(self) -> _FakePosixPath:
                return self

            @property
            def parent(self) -> _FakePosixPath:
                return self

            @property
            def suffix(self) -> str:
                return Path(self._p).suffix

            def __str__(self) -> str:
                return self._p

        with (
            patch("mkv_hub.ui_app.server.os.name", "posix"),
            patch("mkv_hub.ui_app.server.Path", new=_FakePosixPath),
            patch("mkv_hub.ui_app.server.os.scandir", return_value=_FakeScanCtx()),
        ):
            posix_res = list_filesystem("/", include_files=True)
        self.assertEqual([e["name"] for e in posix_res["entries"]], ["data", "media"])

        # Preferred input_dir via settings becomes default browse dir and first root.
        status, _ = self.client.request(
            "POST", "/api/settings", {"input_dir": str(browse_root)}
        )
        self.assertEqual(status, 200)
        status, pref_res = self.client.request("GET", "/api/fs/list")
        self.assertEqual(status, 200)
        self.assertEqual(pref_res["current_path"], str(browse_root.resolve()))
        self.assertEqual(pref_res["roots"][0]["path"], str(browse_root.resolve()))

    def test_auth_lifecycle_setup_login_cookie_and_app_password(self) -> None:
        hashed = hash_password("pass123")
        self.assertTrue(hashed.startswith("pbkdf2_sha256$200000$"))
        self.assertTrue(verify_password("pass123", hashed))
        self.assertFalse(verify_password("wrong", hashed))

        jar = http.cookiejar.CookieJar()
        cookie_opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar)
        )
        plain_opener = urllib.request.build_opener()

        def req(
            method: str,
            path: str,
            payload: dict | None = None,
            *,
            opener: urllib.request.OpenerDirector = cookie_opener,
        ) -> tuple[int, dict, dict[str, str]]:
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if data is not None else {}
            request = urllib.request.Request(
                f"{self.client.base_url}{path}",
                data=data,
                headers=headers,
                method=method,
            )
            try:
                with opener.open(request, timeout=5) as resp:
                    hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    return resp.status, json.loads(resp.read().decode("utf-8")), hdrs
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8")
                hdrs = {k.lower(): v for k, v in exc.headers.items()}
                exc.close()
                return exc.code, (json.loads(body) if body else {}), hdrs

        # Initial status: no password configured, setup pending.
        st, auth_status, _ = req("GET", "/api/auth/status", opener=plain_opener)
        self.assertEqual(st, 200)
        self.assertFalse(auth_status["auth_required"])
        self.assertTrue(auth_status["authenticated"])
        self.assertTrue(auth_status["setup_pending"])

        # Empty password without skip is rejected.
        st, _, _ = req("POST", "/api/auth/setup", {"password": "", "skip": False})
        self.assertEqual(st, 400)

        # Setup password sets cookie and enables auth.
        st, setup_res, setup_hdrs = req(
            "POST", "/api/auth/setup", {"password": "secret", "skip": False}
        )
        self.assertEqual(st, 200)
        self.assertTrue(setup_res["ok"])
        self.assertIn("mkv_hub_session=", setup_hdrs.get("set-cookie", ""))
        self.assertIn("HttpOnly", setup_hdrs.get("set-cookie", ""))

        # Unauthenticated requests to protected APIs fail with 401.
        for method, path, body in (
            ("GET", "/api/state", None),
            ("GET", "/api/settings", None),
            ("POST", "/api/auth/setup", {"password": "hack", "skip": False}),
        ):
            st_u, err_u, _ = req(method, path, body, opener=plain_opener)
            self.assertEqual(st_u, 401)
            self.assertTrue(err_u.get("auth_required"))

        # Static assets and health remain accessible.
        st_html, _ = self.client.get_raw("/")
        self.assertEqual(st_html, 200)
        st_h, _, _ = req("GET", "/api/health", opener=plain_opener)
        self.assertEqual(st_h, 200)

        # Wrong password login returns 401.
        st_bad, _, _ = req(
            "POST", "/api/auth/login", {"password": "wrong"}, opener=plain_opener
        )
        self.assertEqual(st_bad, 401)

        # Valid cookie accesses state without exposing password_hash.
        st_state, state_res, _ = req("GET", "/api/state")
        self.assertEqual(st_state, 200)
        self.assertNotIn("password_hash", state_res["settings"])
        self.assertTrue(state_res["auth"]["auth_required"])
        self.assertTrue(state_res["auth"]["authenticated"])
        self.assertFalse(state_res["auth"]["setup_pending"])

        # Save old cookie value, then change password via /api/settings -> invalidates old cookie.
        old_cookie = f"mkv_hub_session={next(c.value for c in jar if c.name == 'mkv_hub_session')}"
        st_pw, pw_state, _ = req("POST", "/api/settings", {"password": "new_secret"})
        self.assertEqual(st_pw, 200)
        self.assertNotIn("password_hash", pw_state["settings"])

        old_req = urllib.request.Request(
            f"{self.client.base_url}/api/state",
            headers={"Cookie": old_cookie},
            method="GET",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            plain_opener.open(old_req, timeout=5)
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

        # Logout clears cookie.
        st_out, _, out_hdrs = req("POST", "/api/auth/logout", {})
        self.assertEqual(st_out, 200)
        self.assertIn("Max-Age=0", out_hdrs.get("set-cookie", ""))

        # Re-login with new password and clear password.
        st_in, _, _ = req("POST", "/api/auth/login", {"password": "new_secret"})
        self.assertEqual(st_in, 200)
        st_clr, clr_state, _ = req("POST", "/api/settings", {"clear_password": True})
        self.assertEqual(st_clr, 200)
        self.assertFalse(clr_state["auth"]["auth_required"])
        self.assertFalse(clr_state["auth"]["setup_pending"])

        # APP_PASSWORD env fallback on fresh service, overridden once cleared.
        with patch.dict(os.environ, {"APP_PASSWORD": "env_secret", "SESSION_COOKIE_SECURE": "1"}):
            env_service = AppService(
                backend=self.backend,
                use_mock=True,
                config_path=self.root / "env_config.json",
            )
            try:
                self.assertTrue(env_service.is_auth_required())
                env_status = env_service.get_auth_status()
                self.assertTrue(env_status["auth_required"])
                self.assertFalse(env_status["setup_pending"])
                self.assertTrue(env_service.verify_login("env_secret"))
                self.assertIn("Secure", env_service.build_set_cookie_header())
                env_service.update_settings({"clear_password": True})
                self.assertFalse(env_service.is_auth_required())
            finally:
                env_service.shutdown()

    def test_bdinfo_track_order_preset_drop_compat_and_makemkv_key(self) -> None:
        status, state = self.client.request(
            "POST", "/api/import", {"paths": [str(self.media_dir)]}
        )
        self.assertEqual(status, 200)
        vid1 = state["groups"][0]["videos"][0]["id"]

        bdinfo_raw = (
            "Disc Title: Demo BluRay Vol 1\n"
            "AUDIO:\n"
            "Codec                           Language        Bitrate         Description\n"
            "-----                           --------        -------         -----------\n"
            "DTS-HD Master Audio             Japanese        2100 kbps       2.0 / 48 kHz / 24-bit\n"
            "SUBTITLES:\n"
            "Codec                           Language        Bitrate         Description\n"
            "-----                           --------        -------         -----------\n"
            "Presentation Graphics           English         30 kbps         Commentary\n"
        )
        status, state = self.client.request(
            "POST",
            "/api/episode/bdinfo",
            {"video_id": vid1, "raw_text": bdinfo_raw},
        )
        self.assertEqual(status, 200)
        plan1 = state["plans_by_video"][vid1]
        self.assertEqual(plan1["output_filename"], "Demo BluRay Vol 1.mkv")
        emb_audio = next(
            t for t in plan1["tracks"] if t["source"] == "embedded" and t["track_type"] == "audio"
        )
        self.assertEqual(emb_audio["language_label"], "日语")
        self.assertIn("DTS-HD", emb_audio["track_name"])
        self.assertTrue(emb_audio["codec_label"])

        # Track reordering via track_order.
        reversed_keys = [t["track_key"] for t in reversed(plan1["tracks"])]
        status, state = self.client.request(
            "POST",
            "/api/episode/override",
            {"video_id": vid1, "track_order": reversed_keys},
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            [t["track_key"] for t in state["plans_by_video"][vid1]["tracks"]],
            reversed_keys,
        )

        # Preset with drop_compat_audio=False.
        status, state = self.client.request(
            "POST",
            "/api/presets",
            {
                "name": "保留兼容",
                "drop_compat_audio": False,
                "output_dir": str(self.out_dir),
            },
        )
        self.assertEqual(status, 200)
        created = next(p for p in state["presets"] if p["name"] == "保留兼容")
        self.assertFalse(created["drop_compat_audio"])
        self.assertEqual(created["default_priority_key"], "双语优先")

        # MakeMKV key lifecycle: state omits raw key/source/masked, invalid unlock or
        # direct passcode returns 400, builtin unlock -> builtin, blank settings save
        # preserves key & source, manual M-... key -> registered, and refreshed T-... -> beta.
        status, init_state = self.client.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertNotIn("makemkv_key", init_state["settings"])
        self.assertNotIn("makemkv_key_source", init_state["settings"])
        self.assertNotIn("makemkv_key_masked", init_state)
        self.assertFalse(init_state["makemkv_key_configured"])
        self.assertEqual(init_state["makemkv_key_kind"], "")

        status_bad_unlock, err_unlock = self.client.request(
            "POST", "/api/makemkv/key", {"action": "unlock", "passcode": "invalid"}
        )
        self.assertEqual(status_bad_unlock, 400)
        self.assertEqual(err_unlock["error"], "口令错误")

        status_empty_unlock, _ = self.client.request(
            "POST", "/api/makemkv/key", {"action": "unlock", "passcode": "   "}
        )
        self.assertEqual(status_empty_unlock, 400)

        status_bad_action, _ = self.client.request(
            "POST", "/api/makemkv/key", {"action": "unknown", "key": "M-123"}
        )
        self.assertEqual(status_bad_action, 400)

        with patch(
            "mkv_hub.ui_app.state.unlock_builtin_makemkv_key",
            side_effect=lambda p: (
                "M-BuiltinMockPermanentKey1234" if p == "secret-pass" else None
            ),
        ):
            # Direct set mode must reject unlock passcodes!
            status_set_pass, _ = self.client.request(
                "POST", "/api/makemkv/key", {"action": "set", "key": "secret-pass"}
            )
            self.assertEqual(status_set_pass, 400)

            status, mk_unlock = self.client.request(
                "POST",
                "/api/makemkv/key",
                {"action": "unlock", "passcode": "secret-pass"},
            )
        self.assertEqual(status, 200)
        self.assertTrue(mk_unlock["ok"])
        self.assertEqual(mk_unlock["key_kind"], "builtin")
        self.assertNotIn("masked_key", mk_unlock)
        self.assertNotIn("makemkv_key", mk_unlock["state"]["settings"])
        self.assertNotIn("makemkv_key_source", mk_unlock["state"]["settings"])
        self.assertNotIn("makemkv_key_masked", mk_unlock["state"])
        self.assertTrue(mk_unlock["state"]["makemkv_key_configured"])
        self.assertEqual(mk_unlock["state"]["makemkv_key_kind"], "builtin")
        conf_text = (self.root / "settings.conf").read_text(encoding="utf-8")
        self.assertIn("M-BuiltinMockPermanentKey1234", conf_text)

        # Saving settings with blank makemkv_key preserves existing key & source.
        status, saved_blank = self.client.request(
            "POST", "/api/settings", {"makemkv_key": "", "concurrency": 2}
        )
        self.assertEqual(status, 200)
        self.assertNotIn("makemkv_key", saved_blank["settings"])
        self.assertNotIn("makemkv_key_source", saved_blank["settings"])
        self.assertNotIn("makemkv_key_masked", saved_blank)
        self.assertTrue(saved_blank["makemkv_key_configured"])
        self.assertEqual(saved_blank["makemkv_key_kind"], "builtin")
        self.assertEqual(saved_blank["settings"]["concurrency"], 2)

        # Manual M-... key via action="set".
        status, mk_res = self.client.request(
            "POST",
            "/api/makemkv/key",
            {"action": "set", "key": "M-ManualKey123456789012345"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(mk_res["ok"])
        self.assertEqual(mk_res["key_kind"], "registered")
        self.assertNotIn("masked_key", mk_res)
        self.assertNotIn("makemkv_key", mk_res["state"]["settings"])
        self.assertNotIn("makemkv_key_source", mk_res["state"]["settings"])
        self.assertNotIn("makemkv_key_masked", mk_res["state"])
        self.assertTrue(mk_res["state"]["makemkv_key_configured"])
        self.assertEqual(mk_res["state"]["makemkv_key_kind"], "registered")
        conf_text = (self.root / "settings.conf").read_text(encoding="utf-8")
        self.assertIn("M-ManualKey123456789012345", conf_text)

        # Blank settings save preserves registered source too.
        status, saved_reg = self.client.request(
            "POST", "/api/settings", {"makemkv_key": ""}
        )
        self.assertEqual(status, 200)
        self.assertEqual(saved_reg["makemkv_key_kind"], "registered")

        # Refreshed T-... beta key.
        with patch(
            "mkv_hub.ui_app.state.refresh_makemkv_beta_key",
            return_value="T-RefreshedKey123456789012",
        ):
            status, mk_ref = self.client.request(
                "POST", "/api/makemkv/key", {"action": "refresh"}
            )
        self.assertEqual(status, 200)
        self.assertTrue(mk_ref["ok"])
        self.assertEqual(mk_ref["key_kind"], "beta")
        self.assertNotIn("masked_key", mk_ref)
        self.assertNotIn("makemkv_key", mk_ref["state"]["settings"])
        self.assertNotIn("makemkv_key_source", mk_ref["state"]["settings"])
        self.assertNotIn("makemkv_key_masked", mk_ref["state"])
        self.assertTrue(mk_ref["state"]["makemkv_key_configured"])
        self.assertEqual(mk_ref["state"]["makemkv_key_kind"], "beta")

        # GET /api/state omits makemkv_key, makemkv_key_source, and makemkv_key_masked.
        status, final_state = self.client.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertNotIn("makemkv_key", final_state)
        self.assertNotIn("makemkv_key_source", final_state)
        self.assertNotIn("makemkv_key_masked", final_state)
        self.assertNotIn("makemkv_key", final_state["settings"])
        self.assertNotIn("makemkv_key_source", final_state["settings"])
        self.assertNotIn("makemkv_key_masked", final_state["settings"])


if __name__ == "__main__":
    unittest.main()
