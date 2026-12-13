"""Tests for unified dependency manifest, toolchain discovery, capabilities, ISO registry, and MakeMKV bootstrap."""

from __future__ import annotations

import io
import json
import os
import re
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from mkv_hub.contracts import AppSettings, EpisodePlan, PlannedTrack, VideoAsset
from mkv_hub.iso_reader import (
    IsoBackendProvider,
    IsoFileSystem,
    list_iso_backends,
    open_iso_fs,
    register_iso_backend,
    reset_libudfread_cache,
    unregister_iso_backend,
)
from mkv_hub.mux_core import (
    bootstrap_makemkv_config,
    build_mkvmerge_command,
    collect_dependency_report,
    detect_tools,
    parse_semver_tuple,
    read_makemkv_key,
    resolve_mkvmerge_capabilities,
)
from mkv_hub.toolchain import (
    ENV_MAKEMKVCON_PATH,
    ENV_MKVMERGE_PATH,
    ENV_UDFREAD_LIB,
    resolve_executable,
)
from mkv_hub.ui_app import main as run_cli_main

ROOT = Path(__file__).resolve().parent.parent


class _DummyIsoFS(IsoFileSystem):
    def __init__(self, marker: str = "dummy") -> None:
        self.marker = marker
        self.closed = False

    def list_dir(self, inner_path: str = ""):
        return []

    def read_bytes(self, inner_path: str, max_bytes: int | None = None) -> bytes:
        return b""

    def copy_to_file(
        self,
        inner_path: str,
        dest_path: str | Path,
        *,
        cancel_check=None,
        progress_cb=None,
    ) -> int:
        return 0

    def get_size(self, inner_path: str) -> int:
        return 0

    def resolve_path(self, parts: tuple[str, ...]) -> str | None:
        if parts == ("BDMV",):
            return "BDMV"
        return None

    def close(self) -> None:
        self.closed = True


class ToolchainAndDependencyArchitectureTest(unittest.TestCase):
    def test_dependency_manifest_matches_dockerfile_and_workflows(self) -> None:
        manifest = tomllib.loads((ROOT / "dependencies.toml").read_text(encoding="utf-8"))
        py_cfg = manifest["python"]
        ct_cfg = manifest["container"]

        dockerfile_text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn(f"ARG PYTHON_IMAGE={py_cfg['base_image']}", dockerfile_text)
        self.assertIn("FROM ${PYTHON_IMAGE}", dockerfile_text)
        self.assertIn(f"ARG MKVTOOLNIX_PKG={ct_cfg['mkvtoolnix_pkg']}", dockerfile_text)
        self.assertIn(f"ARG LIBUDFREAD_PKG={ct_cfg['libudfread_pkg']}", dockerfile_text)
        self.assertIn(f"ARG TINI_PKG={ct_cfg['tini_pkg']}", dockerfile_text)
        self.assertIn(f"ARG GOSU_PKG={ct_cfg['gosu_pkg']}", dockerfile_text)
        self.assertIn(
            f"ARG CA_CERTIFICATES_PKG={ct_cfg['ca_certificates_pkg']}",
            dockerfile_text,
        )

        ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for ver in py_cfg["ci_versions"]:
            self.assertIn(f'"{ver}"', ci_text)

        release_text = (ROOT / ".github" / "workflows" / "release.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(f'python-version: "{py_cfg["release_version"]}"', release_text)

    def test_semver_parsing_and_mkvmerge_capabilities(self) -> None:
        self.assertEqual(parse_semver_tuple("mkvmerge v92.0 ('Everglow') 64-bit"), (92, 0))
        self.assertEqual(parse_semver_tuple("mkvmerge v103.0"), (103, 0))
        self.assertEqual(parse_semver_tuple("mkvmerge v64.0.0 ('A')"), (64, 0, 0))
        self.assertEqual(parse_semver_tuple(""), ())

        modern = resolve_mkvmerge_capabilities("mkvmerge v92.0 ('Everglow') 64-bit")
        self.assertEqual(modern.default_track_flag, "--default-track-flag")
        self.assertEqual(modern.forced_display_flag, "--forced-display-flag")

        legacy = resolve_mkvmerge_capabilities("mkvmerge v64.0.0 ('Legacy')")
        self.assertEqual(legacy.default_track_flag, "--default-track")
        self.assertEqual(legacy.forced_display_flag, "--forced-track")

        plan = EpisodePlan(
            video=VideoAsset(
                id="v1",
                path="sample.mkv",
                filename="sample.mkv",
                dir_path=".",
                group_key="grp",
                clean_title="Sample",
            ),
            output_dir=".",
            output_filename="out.mkv",
            output_path="out.mkv",
            tracks=[
                PlannedTrack(
                    track_key="emb:video:0",
                    source="embedded",
                    track_type="video",
                    source_path="sample.mkv",
                    language_label="未知",
                    bcp47="und",
                    iso639_2="und",
                    source_track_id=0,
                    enabled=True,
                    is_default=True,
                    is_forced=False,
                )
            ],
        )
        cmd_legacy = build_mkvmerge_command(
            plan,
            include_ui_language=False,
            capabilities=legacy,
        )
        self.assertIn("--default-track", cmd_legacy)
        self.assertIn("--forced-track", cmd_legacy)
        self.assertNotIn("--default-track-flag", cmd_legacy)

    def test_resolve_executable_and_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_bin = root / "cfg_tool.exe"
            env_bin = root / "env_tool.exe"
            fb_bin = root / "fb_tool.exe"
            for f in (cfg_bin, env_bin, fb_bin):
                f.write_text("stub", encoding="utf-8")

            with mock.patch.dict(os.environ, {ENV_MKVMERGE_PATH: str(env_bin)}):
                self.assertEqual(
                    resolve_executable(
                        str(cfg_bin),
                        ("__missing_binary__",),
                        (str(fb_bin),),
                        env_var=ENV_MKVMERGE_PATH,
                    ),
                    str(cfg_bin),
                )
                self.assertEqual(
                    resolve_executable(
                        "",
                        ("__missing_binary__",),
                        (str(fb_bin),),
                        env_var=ENV_MKVMERGE_PATH,
                    ),
                    str(env_bin),
                )

            with (
                mock.patch.dict(
                    os.environ,
                    {
                        ENV_MKVMERGE_PATH: str(env_bin),
                        ENV_MAKEMKVCON_PATH: str(fb_bin),
                    },
                ),
                mock.patch(
                    "mkv_hub.mux_core.backend._read_mkvmerge_version",
                    return_value="mkvmerge v99.1",
                ),
            ):
                status = detect_tools(AppSettings())
                self.assertTrue(status.mkvmerge_available)
                self.assertEqual(status.mkvmerge_path, str(env_bin))
                self.assertEqual(status.mkvmerge_version, "mkvmerge v99.1")
                self.assertTrue(status.makemkvcon_available)
                self.assertEqual(status.makemkvcon_path, str(fb_bin))

    def test_check_deps_cli_and_dependency_report(self) -> None:
        sample_report = {
            "app_version": "1.2.0",
            "python_version": "3.12.0",
            "platform": "linux",
            "mkvmerge": {"available": True, "path": "/usr/bin/mkvmerge", "version": "mkvmerge v92.0"},
            "udfread": {"available": True, "path": "libudfread.so.0"},
            "iso_backends": [],
            "ffmpeg": {"available": False, "path": ""},
            "makemkvcon": {"available": False, "path": ""},
        }
        buf = io.StringIO()
        with (
            mock.patch("mkv_hub.ui_app.main.collect_dependency_report", return_value=sample_report),
            redirect_stdout(buf),
        ):
            rc = run_cli_main(["--check-deps"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["mkvmerge"]["version"], "mkvmerge v92.0")

        unavailable_report = {**sample_report, "mkvmerge": {"available": False}}
        buf_fail = io.StringIO()
        with (
            mock.patch(
                "mkv_hub.ui_app.main.collect_dependency_report",
                return_value=unavailable_report,
            ),
            redirect_stdout(buf_fail),
        ):
            rc_fail = run_cli_main(["--check-deps"])
        self.assertEqual(rc_fail, 1)

        real_report = collect_dependency_report()
        self.assertIn("iso_backends", real_report)
        self.assertGreaterEqual(len(real_report["iso_backends"]), 4)

    def test_iso_backend_registry_and_udfread_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            iso_file = Path(tmp) / "dummy.iso"
            iso_file.write_bytes(b"UDF_PLACEHOLDER")

            custom_name = "test_custom_backend"
            dummy_fs = _DummyIsoFS()
            register_iso_backend(
                IsoBackendProvider(
                    name=custom_name,
                    udf_priority=1,
                    iso9660_priority=1,
                    is_available=lambda: True,
                    opener=lambda _p: dummy_fs,
                )
            )
            try:
                names = [item["name"] for item in list_iso_backends()]
                self.assertEqual(names[0], custom_name)
                with open_iso_fs(iso_file) as opened:
                    self.assertIs(opened, dummy_fs)
                self.assertTrue(dummy_fs.closed)
            finally:
                self.assertTrue(unregister_iso_backend(custom_name))

        fake_lib = mock.MagicMock()
        try:
            reset_libudfread_cache()
            with (
                mock.patch.dict(os.environ, {ENV_UDFREAD_LIB: "/custom/libudfread.so.9"}),
                mock.patch("mkv_hub.iso_reader.ctypes.CDLL", return_value=fake_lib) as cdll_mock,
            ):
                from mkv_hub.iso_reader import get_libudfread_path, is_libudfread_available

                self.assertTrue(is_libudfread_available())
                self.assertEqual(get_libudfread_path(), "/custom/libudfread.so.9")
                self.assertEqual(cdll_mock.call_args_list[0].args[0], "/custom/libudfread.so.9")
        finally:
            reset_libudfread_cache()

    def test_bootstrap_makemkv_config_container_mode_and_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config"
            settings_path, profile_path, key_kind = bootstrap_makemkv_config(
                cfg,
                raw_key="M-TestPermanentKey1234567890",
                container_mode=True,
            )
            self.assertEqual(key_kind, "registered")
            self.assertTrue((cfg / "data").is_dir())
            self.assertTrue(profile_path.is_file())
            self.assertIn("+sel:all,-sel:core", profile_path.read_text(encoding="utf-8"))
            conf_text = settings_path.read_text(encoding="utf-8")
            self.assertIn('app_DataDir="/config/data"', conf_text)
            self.assertEqual(read_makemkv_key(settings_path), "M-TestPermanentKey1234567890")

            # Existing user profile is preserved when re-bootstrapping
            profile_path.write_text("<profile><custom/></profile>", encoding="utf-8")
            bootstrap_makemkv_config(cfg, raw_key="", container_mode=True)
            self.assertEqual(
                profile_path.read_text(encoding="utf-8"),
                "<profile><custom/></profile>",
            )


if __name__ == "__main__":
    unittest.main()
