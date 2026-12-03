"""Tests for ConfigStore JSON persistence and presets."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mkv_hub.contracts import AppSettings, MuxPreset
from mkv_hub.mux_core import DEFAULT_PRESETS, ConfigStore
from mkv_hub.mux_core.config import _default_config_path


class ConfigStoreTest(unittest.TestCase):
    def test_defaults_when_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "nested" / "config.json"
            store = ConfigStore(cfg_path)
            settings = store.get_settings()
            presets = store.list_presets()

            self.assertEqual(settings.concurrency, 1)
            self.assertEqual(settings.duplicate_policy, "rename")
            self.assertEqual(settings.default_preset_id, "default")
            self.assertEqual(len(presets), len(DEFAULT_PRESETS))
            self.assertEqual(presets[0].id, "default")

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
                )
            )
            self.assertEqual(saved.concurrency, 4)

            reloaded = ConfigStore(cfg_path).get_settings()
            self.assertEqual(reloaded.mkvmerge_path, r"C:\Tools\mkvmerge.exe")
            self.assertEqual(reloaded.concurrency, 4)
            self.assertEqual(reloaded.duplicate_policy, "overwrite")
            self.assertEqual(reloaded.output_dir, r"D:\Output")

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
            )
            store.save_preset(custom)
            loaded = ConfigStore(cfg_path).get_preset("anime-4k")
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.name, "4K 简日")
            self.assertEqual(loaded.duplicate_policy, "skip")
            self.assertEqual(loaded.filename_template, "{name}_mux")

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
