"""Tests for ConfigStore JSON persistence, fixed container dirs, and legacy migration."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mkv_hub.contracts import AppSettings, MuxPreset
from mkv_hub.mux_core import (
    DEFAULT_PRESETS,
    ConfigStore,
    default_input_dir,
    default_output_dir,
    is_container_mode,
)
from mkv_hub.mux_core.config import _default_config_path


class ConfigStoreTest(unittest.TestCase):
    def test_defaults_when_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "nested" / "config.json"
            with patch.dict(
                os.environ,
                {
                    "MKV_HUB_CONTAINER": "",
                    "MKV_HUB_MEDIA_DIR": "",
                    "MKV_HUB_INPUT_DIR": r"D:\MediaIn",
                    "MKV_HUB_OUTPUT_DIR": "",
                },
                clear=False,
            ):
                store = ConfigStore(cfg_path)
            settings = store.get_settings()
            presets = store.list_presets()

            self.assertEqual(settings.concurrency, 1)
            self.assertEqual(settings.duplicate_policy, "rename")
            self.assertEqual(settings.default_preset_id, "default")
            self.assertEqual(settings.default_priority_key, "双语优先")
            self.assertTrue(settings.keep_original_audio)
            self.assertTrue(settings.keep_original_subs)
            self.assertFalse(settings.attach_fonts)
            self.assertFalse(settings.drop_compat_audio)
            self.assertEqual(settings.input_dir, r"D:\MediaIn")
            self.assertEqual(len(presets), len(DEFAULT_PRESETS))
            self.assertEqual(len(presets), 4)
            self.assertEqual(presets[0].id, "default")
            self.assertEqual(presets[0].name, "双语优先")
            self.assertEqual(presets[0].default_priority_key, "双语优先")
            self.assertTrue(presets[0].keep_original_subs)
            self.assertFalse(presets[0].attach_fonts)
            self.assertFalse(presets[0].drop_compat_audio)
            self.assertEqual(
                [p.name for p in presets],
                ["双语优先", "简体优先", "繁体优先", "原样保留"],
            )

    def test_default_input_and_output_dir_precedence(self) -> None:
        with patch.dict(os.environ, {"MKV_HUB_CONTAINER": "1"}, clear=False):
            self.assertTrue(is_container_mode())
        with patch.dict(os.environ, {"MKV_HUB_CONTAINER": ""}, clear=False):
            self.assertFalse(is_container_mode())

        with patch.dict(
            os.environ,
            {"MKV_HUB_MEDIA_DIR": "/media_dir", "MKV_HUB_INPUT_DIR": "/in_dir"},
            clear=False,
        ):
            self.assertEqual(default_input_dir(), "/media_dir")

        with patch.dict(
            os.environ,
            {"MKV_HUB_MEDIA_DIR": "", "MKV_HUB_INPUT_DIR": "/in_dir"},
            clear=False,
        ):
            self.assertEqual(default_input_dir(), "/in_dir")

        def _fake_is_dir(self_path: Path) -> bool:
            return str(self_path).replace("\\", "/") in ("/media", "/output")

        with (
            patch.dict(
                os.environ,
                {
                    "MKV_HUB_MEDIA_DIR": "",
                    "MKV_HUB_INPUT_DIR": "",
                    "MKV_HUB_OUTPUT_DIR": "",
                },
                clear=False,
            ),
            patch("mkv_hub.mux_core.config.os.name", "posix"),
            patch.object(Path, "is_dir", _fake_is_dir),
        ):
            self.assertEqual(default_input_dir(), "/media")
            self.assertEqual(default_output_dir(), "/output")

        # Verify input_dir NEVER falls back to /output when /media does not exist
        with (
            patch.dict(
                os.environ,
                {
                    "MKV_HUB_MEDIA_DIR": "",
                    "MKV_HUB_INPUT_DIR": "",
                    "MKV_HUB_OUTPUT_DIR": "",
                },
                clear=False,
            ),
            patch("mkv_hub.mux_core.config.os.name", "posix"),
            patch.object(
                Path,
                "is_dir",
                lambda p: str(p).replace("\\", "/") == "/output",
            ),
        ):
            self.assertEqual(default_input_dir(), "")
            self.assertEqual(default_output_dir(), "/output")

    def test_container_mode_locks_fixed_dirs_on_upgrade_and_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            # Simulate legacy v0.3/v0.4 container config without schema_version
            legacy_payload = {
                "settings": {
                    "concurrency": 2,
                    "default_preset_id": "chs-en",
                    "duplicate_policy": "skip",
                    "input_dir": "/output",
                    "output_dir": "",
                    "password_hash": "scrypt:keepme",
                    "auth_setup_done": True,
                    "makemkv_key": "T-SynthBetaKey1234567890",
                    "makemkv_key_source": "beta",
                    "keep_original_subs": False,
                    "attach_fonts": True,
                    "drop_compat_audio": True,
                }
            }
            cfg_path.write_text(json.dumps(legacy_payload), encoding="utf-8")

            with patch.dict(
                os.environ,
                {
                    "MKV_HUB_CONTAINER": "1",
                    "MKV_HUB_MEDIA_DIR": "/media",
                    "MKV_HUB_INPUT_DIR": "/media",
                    "MKV_HUB_OUTPUT_DIR": "/output",
                },
                clear=False,
            ):
                store = ConfigStore(cfg_path)
                loaded = store.get_settings()
                self.assertEqual(loaded.input_dir, "/media")
                self.assertEqual(loaded.output_dir, "/output")
                self.assertEqual(loaded.default_priority_key, "双语优先")
                self.assertTrue(loaded.keep_original_subs)
                self.assertFalse(loaded.attach_fonts)
                self.assertFalse(loaded.drop_compat_audio)
                self.assertEqual(loaded.password_hash, "scrypt:keepme")
                self.assertTrue(loaded.auth_setup_done)
                self.assertEqual(loaded.makemkv_key, "T-SynthBetaKey1234567890")
                self.assertEqual(loaded.makemkv_key_source, "beta")

                # Attempting to save different input/output dirs in container mode stays locked;
                # legacy priority key "简日优先" normalizes to "双语优先", and schema_version=2 persists explicit flags.
                saved = store.save_settings(
                    AppSettings(
                        input_dir="/custom/in",
                        output_dir="/custom/out",
                        default_priority_key="简日优先",
                        keep_original_audio=False,
                        keep_original_subs=False,
                        attach_fonts=True,
                        drop_compat_audio=True,
                        password_hash="scrypt:keepme",
                        auth_setup_done=True,
                        makemkv_key="T-SynthBetaKey1234567890",
                        makemkv_key_source="beta",
                    )
                )
                self.assertEqual(saved.input_dir, "/media")
                self.assertEqual(saved.output_dir, "/output")
                self.assertEqual(saved.default_priority_key, "双语优先")
                self.assertFalse(saved.keep_original_audio)
                self.assertFalse(saved.keep_original_subs)
                self.assertTrue(saved.attach_fonts)
                self.assertTrue(saved.drop_compat_audio)

                raw_saved = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertEqual(raw_saved.get("schema_version"), 2)
                reloaded_v2 = ConfigStore(cfg_path).get_settings()
                self.assertFalse(reloaded_v2.keep_original_subs)
                self.assertTrue(reloaded_v2.attach_fonts)
                self.assertTrue(reloaded_v2.drop_compat_audio)

    def test_save_and_reload_settings_with_clamping_and_legacy_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            with patch.dict(os.environ, {"MKV_HUB_CONTAINER": ""}, clear=False):
                store = ConfigStore(cfg_path)
                saved = store.save_settings(
                    AppSettings(
                        mkvmerge_path=r"C:\Tools\mkvmerge.exe",
                        concurrency=10,
                        default_preset_id="chs",
                        duplicate_policy="overwrite",
                        output_dir=r"D:\Output",
                        input_dir=r"D:\Input",
                        password_hash="scrypt:abc",
                        auth_setup_done=True,
                        makemkv_key="T-test-key",
                        makemkv_key_source="beta",
                        default_priority_key="繁体优先",
                        keep_original_audio=False,
                        keep_original_subs=True,
                        attach_fonts=False,
                        drop_compat_audio=False,
                    )
                )
                self.assertEqual(saved.concurrency, 4)

                reloaded = ConfigStore(cfg_path).get_settings()
                self.assertEqual(reloaded.mkvmerge_path, r"C:\Tools\mkvmerge.exe")
                self.assertEqual(reloaded.concurrency, 4)
                self.assertEqual(reloaded.duplicate_policy, "overwrite")
                self.assertEqual(reloaded.output_dir, r"D:\Output")
                self.assertEqual(reloaded.input_dir, r"D:\Input")
                self.assertEqual(reloaded.password_hash, "scrypt:abc")
                self.assertTrue(reloaded.auth_setup_done)
                self.assertEqual(reloaded.makemkv_key, "T-test-key")
                self.assertEqual(reloaded.makemkv_key_source, "beta")
                self.assertEqual(reloaded.default_priority_key, "繁体优先")
                self.assertFalse(reloaded.keep_original_audio)
                self.assertTrue(reloaded.keep_original_subs)
                self.assertFalse(reloaded.attach_fonts)
                self.assertFalse(reloaded.drop_compat_audio)

                for legacy_id, expected_prio in (
                    ("chs", "简体优先"),
                    ("cht", "繁体优先"),
                    ("keep", "原样保留"),
                    ("chs-en", "双语优先"),
                    ("chs-jp", "双语优先"),
                ):
                    cfg_path.write_text(
                        json.dumps({"settings": {"default_preset_id": legacy_id}}),
                        encoding="utf-8",
                    )
                    migrated = ConfigStore(cfg_path).get_settings()
                    self.assertEqual(migrated.default_priority_key, expected_prio)
                    self.assertTrue(migrated.keep_original_subs)
                    self.assertFalse(migrated.attach_fonts)
                    self.assertFalse(migrated.drop_compat_audio)

                for legacy_prio in ("简英优先", "简日优先", "繁日优先", "繁英优先"):
                    normalized = store.save_settings(
                        AppSettings(default_priority_key=legacy_prio)
                    )
                    self.assertEqual(normalized.default_priority_key, "双语优先")

                invalid_prio = store.save_settings(
                    AppSettings(default_priority_key="不存在优先")
                )
                self.assertEqual(invalid_prio.default_priority_key, "双语优先")

                for valid_source in ("", "builtin", "beta", "registered"):
                    saved_source = store.save_settings(
                        AppSettings(makemkv_key_source=valid_source)
                    )
                    self.assertEqual(saved_source.makemkv_key_source, valid_source)
                    self.assertEqual(
                        ConfigStore(cfg_path).get_settings().makemkv_key_source,
                        valid_source,
                    )

                invalid_saved = store.save_settings(
                    AppSettings(makemkv_key_source="permanent")
                )
                self.assertEqual(invalid_saved.makemkv_key_source, "")

                raw_json = cfg_path.read_text(encoding="utf-8")
                cfg_path.write_text(
                    raw_json.replace(
                        '"makemkv_key_source": ""',
                        '"makemkv_key_source": "invalid-src"',
                    ),
                    encoding="utf-8",
                )
                self.assertEqual(
                    ConfigStore(cfg_path).get_settings().makemkv_key_source, ""
                )

                low = store.save_settings(AppSettings(concurrency=0))
                self.assertEqual(low.concurrency, 1)

    def test_preset_crud_and_default_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            store = ConfigStore(cfg_path)

            custom = MuxPreset(
                id="anime-4k",
                name="4K 双语",
                keep_original_audio=True,
                keep_original_subs=False,
                attach_fonts=True,
                default_priority_key="双语优先",
                duplicate_policy="skip",
                output_dir=r"D:\Muxed",
                filename_template="{name}_mux",
                drop_compat_audio=False,
            )
            store.save_preset(custom)
            loaded = ConfigStore(cfg_path).get_preset("anime-4k")
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.name, "4K 双语")
            self.assertEqual(loaded.default_priority_key, "双语优先")
            self.assertFalse(loaded.keep_original_subs)
            self.assertTrue(loaded.attach_fonts)
            self.assertEqual(loaded.duplicate_policy, "skip")
            self.assertEqual(loaded.filename_template, "{name}_mux")
            self.assertFalse(loaded.drop_compat_audio)

            store.save_settings(AppSettings(default_preset_id="anime-4k"))
            self.assertFalse(store.delete_preset("default"))
            self.assertTrue(store.delete_preset("anime-4k"))
            self.assertIsNone(store.get_preset("anime-4k"))
            self.assertEqual(store.get_settings().default_preset_id, "default")

    def test_corrupt_json_falls_back_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text("{not valid json", encoding="utf-8")
            store = ConfigStore(cfg_path)
            self.assertEqual(store.get_settings().concurrency, 1)
            self.assertEqual(store.list_presets()[0].id, "default")

    def test_env_mkv_hub_config_override_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            custom_cfg = Path(tmp) / "custom" / "config.json"
            with patch.dict(os.environ, {"MKV_HUB_CONFIG": f"  {custom_cfg}  "}):
                self.assertEqual(_default_config_path(), custom_cfg)
                store = ConfigStore()
                self.assertEqual(store.path, custom_cfg)
                store.save_settings(AppSettings(concurrency=2))
                self.assertTrue(custom_cfg.exists())

            with patch.dict(os.environ, {"MKV_HUB_CONFIG": "   "}):
                self.assertEqual(
                    _default_config_path(), Path.home() / ".mkv-hub" / "config.json"
                )


if __name__ == "__main__":
    unittest.main()
