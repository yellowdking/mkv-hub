"""Tests for ConfigStore JSON persistence and presets."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mkv_hub.contracts import AppSettings, MuxPreset
from mkv_hub.mux_core import DEFAULT_PRESETS, ConfigStore, default_input_dir
from mkv_hub.mux_core.config import _default_config_path


class ConfigStoreTest(unittest.TestCase):
    def test_defaults_when_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "nested" / "config.json"
            with patch.dict(os.environ, {"MKV_HUB_INPUT_DIR": r"D:\MediaIn"}, clear=False):
                store = ConfigStore(cfg_path)
            settings = store.get_settings()
            presets = store.list_presets()

            self.assertEqual(settings.concurrency, 1)
            self.assertEqual(settings.duplicate_policy, "rename")
            self.assertEqual(settings.default_preset_id, "default")
            self.assertEqual(settings.input_dir, r"D:\MediaIn")
            self.assertEqual(len(presets), len(DEFAULT_PRESETS))
            self.assertEqual(len(presets), 5)
            self.assertEqual(presets[0].id, "default")
            self.assertEqual(presets[0].name, "双语优先")
            self.assertEqual(presets[0].default_priority_key, "双语优先")
            self.assertTrue(presets[0].drop_compat_audio)
            self.assertEqual(
                [p.name for p in presets],
                ["双语优先", "简体优先", "繁体优先", "简英优先", "简日优先"],
            )

    def test_default_input_dir_precedence(self) -> None:
        with patch.dict(
            os.environ,
            {"MKV_HUB_INPUT_DIR": "/in_dir", "MKV_HUB_MEDIA_DIR": "/media_dir"},
            clear=False,
        ):
            self.assertEqual(default_input_dir(), "/in_dir")

        with patch.dict(
            os.environ,
            {"MKV_HUB_INPUT_DIR": "", "MKV_HUB_MEDIA_DIR": "/media_dir"},
            clear=False,
        ):
            self.assertEqual(default_input_dir(), "/media_dir")

        with (
            patch.dict(
                os.environ,
                {"MKV_HUB_INPUT_DIR": "", "MKV_HUB_MEDIA_DIR": ""},
                clear=False,
            ),
            patch("mkv_hub.mux_core.config.os.name", "posix"),
            patch("mkv_hub.mux_core.config.Path.is_dir", return_value=True),
        ):
            self.assertEqual(default_input_dir(), "/output")

    def test_save_and_reload_settings_with_clamping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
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

            for valid_source in ("", "builtin", "beta", "registered"):
                saved_source = store.save_settings(AppSettings(makemkv_key_source=valid_source))
                self.assertEqual(saved_source.makemkv_key_source, valid_source)
                self.assertEqual(ConfigStore(cfg_path).get_settings().makemkv_key_source, valid_source)

            invalid_saved = store.save_settings(AppSettings(makemkv_key_source="permanent"))
            self.assertEqual(invalid_saved.makemkv_key_source, "")

            raw_json = cfg_path.read_text(encoding="utf-8")
            cfg_path.write_text(
                raw_json.replace('"makemkv_key_source": ""', '"makemkv_key_source": "invalid-src"'),
                encoding="utf-8",
            )
            self.assertEqual(ConfigStore(cfg_path).get_settings().makemkv_key_source, "")

            low = store.save_settings(AppSettings(concurrency=0))
            self.assertEqual(low.concurrency, 1)

    def test_preset_crud_and_default_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            store = ConfigStore(cfg_path)

            custom = MuxPreset(
                id="anime-4k",
                name="4K 简日",
                keep_original_audio=True,
                keep_original_subs=False,
                attach_fonts=True,
                default_priority_key="简日优先",
                duplicate_policy="skip",
                output_dir=r"D:\Muxed",
                filename_template="{name}_mux",
                drop_compat_audio=False,
            )
            store.save_preset(custom)
            loaded = ConfigStore(cfg_path).get_preset("anime-4k")
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.name, "4K 简日")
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
