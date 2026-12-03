"""Smoke tests for shared domain contracts."""

from __future__ import annotations

import unittest

from mkv_hub import __version__
from mkv_hub.contracts import (
    DEFAULT_PRIORITY_PRESETS,
    LANGUAGE_LABELS,
    LANGUAGE_MAPPINGS,
    SUBTITLE_FORMAT_PRIORITY,
    AppSettings,
    EpisodePlan,
    MuxJob,
    MuxPreset,
    SubtitleBinding,
)


class ContractsSmokeTest(unittest.TestCase):
    def test_version_and_language_mappings_complete(self) -> None:
        self.assertEqual(__version__, "0.2.0")
        for label in LANGUAGE_LABELS:
            self.assertIn(label, LANGUAGE_MAPPINGS)
            bcp47, iso639_2 = LANGUAGE_MAPPINGS[label]
            self.assertTrue(bcp47)
            self.assertTrue(iso639_2)

    def test_priority_presets_cover_all_labels(self) -> None:
        for preset_name, order in DEFAULT_PRIORITY_PRESETS.items():
            self.assertEqual(
                set(order),
                set(LANGUAGE_LABELS),
                f"Preset {preset_name} missing or extra labels",
            )
        self.assertEqual(SUBTITLE_FORMAT_PRIORITY[0], ".ass")

    def test_core_dataclasses_instantiate(self) -> None:
        preset = MuxPreset(id="default", name="默认")
        settings = AppSettings()
        self.assertEqual(preset.duplicate_policy, "rename")
        self.assertEqual(settings.concurrency, 1)
        self.assertIsNotNone(SubtitleBinding)
        self.assertIsNotNone(EpisodePlan)
        self.assertIsNotNone(MuxJob)


if __name__ == "__main__":
    unittest.main()
