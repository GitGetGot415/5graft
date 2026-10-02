from pathlib import Path
import tempfile
import unittest

from fivegraft.settings import (DEFAULT_ROTATION_SNAP_RANGE, AppSettings, default_shortcuts,
                                load_settings, save_settings, shortcut_conflict)


class SettingsTests(unittest.TestCase):
    def test_defaults_persist_and_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings = AppSettings(appearance="Dark", font="Roboto-Regular.ttf", accent="#112233", secondary="#DD8899", grid_enabled=False,
                                   canvas_checker_dark=True, stage_checker_dark=False,
                                   rotation_snap_enabled=False, rotation_snap_range=10.5,
                                   project_folder=str(Path(folder)), onion_enabled=False,
                                   recent_colors=["#ABCDEF80"])
            save_settings(settings, path)
            loaded = load_settings(path)
            self.assertEqual(loaded.appearance, "Dark")
            self.assertEqual(loaded.font, "Roboto-Regular.ttf")
            self.assertEqual(loaded.accent, "#112233")
            self.assertEqual(loaded.secondary, "#DD8899")
            self.assertFalse(loaded.grid_enabled)
            self.assertTrue(loaded.canvas_checker_dark)
            self.assertFalse(loaded.stage_checker_dark)
            self.assertFalse(loaded.rotation_snap_enabled)
            self.assertEqual(loaded.rotation_snap_range, 10.5)
            self.assertEqual(loaded.project_folder, str(Path(folder)))
            self.assertFalse(loaded.onion_enabled)
            self.assertEqual(loaded.recent_colors, ["#ABCDEF80"])
            self.assertEqual(loaded.shortcuts, default_shortcuts())

    def test_rotation_snap_settings_reject_invalid_values(self):
        for value in (-1, 23, True, "five"):
            settings = AppSettings.from_json({"version": 1, "rotation_snap_range": value,
                                              "rotation_snap_enabled": "off"})
            self.assertTrue(settings.rotation_snap_enabled)
            self.assertEqual(settings.rotation_snap_range, DEFAULT_ROTATION_SNAP_RANGE)

    def test_font_defaults_to_w95f_and_rejects_invalid_values(self):
        self.assertEqual(AppSettings.from_json({"version": 1}).font, "W95F.otf")
        for value in ("../other.ttf", "native", 1, None):
            self.assertEqual(AppSettings.from_json({"version": 1, "font": value}).font, "W95F.otf")

    def test_block_tray_defaults_validates_and_persists(self):
        self.assertEqual(AppSettings().block_tray, "Full")
        for invalid in ("Wide", "full", None, 1):
            self.assertEqual(AppSettings.from_json({"version": 1, "block_tray": invalid}).block_tray,
                             "Full")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            for mode in ("Full", "Lite", "Compact"):
                save_settings(AppSettings(block_tray=mode), path)
                self.assertEqual(load_settings(path).block_tray, mode)

    def test_named_appearances_follow_the_preset_registry(self):
        from unittest.mock import patch
        from fivegraft.appearance import APPEARANCE_PRESETS, LIGHT_COLORS
        self.assertEqual(AppSettings.from_json({"version": 1, "appearance": "Midnight"}).appearance,
                         "Midnight")
        with patch.dict(APPEARANCE_PRESETS, {"Dawn": LIGHT_COLORS}):
            self.assertEqual(AppSettings.from_json({"version": 1, "appearance": "Dawn"}).appearance,
                             "Dawn")

    def test_category_colors_validate_and_persist(self):
        from copy import deepcopy
        from fivegraft.block_registry import CATEGORIES
        from fivegraft.appearance import LIGHT_COLORS
        defaults = AppSettings().custom_block_colors
        for name in CATEGORIES:
            self.assertEqual(defaults[name]["source"],
                             "custom" if name == "Custom" else "primary" if name in ("Animation", "Sound") else "secondary")
        self.assertEqual(defaults["Custom"]["color"], LIGHT_COLORS["block_colors"]["Custom"])
        settings = AppSettings(appearance="Custom")
        settings.custom_block_colors["Sound"] = {"source": "custom", "color": "#12345680"}
        settings.custom_block_colors["Control"]["source"] = "primary"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_settings(settings, path)
            self.assertEqual(load_settings(path).custom_block_colors, settings.custom_block_colors)
        for entry in ({"source": "unknown", "color": "#123456"},
                      {"source": "custom", "color": "invalid"},
                      {"source": [], "color": "#123456"}, None):
            invalid = deepcopy(defaults)
            invalid["Sound"] = entry
            loaded = AppSettings.from_json({"version": 1, "custom_block_colors": invalid})
            self.assertEqual(loaded.custom_block_colors, defaults)
        self.assertEqual(AppSettings().custom_block_colors, defaults)

    def test_block_icons_default_validate_and_persist(self):
        self.assertTrue(AppSettings().block_icons)
        for invalid in ("Hide", None, 1, []):
            self.assertTrue(AppSettings.from_json({"version": 1, "block_icons": invalid}).block_icons)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_settings(AppSettings(block_icons=False), path)
            self.assertFalse(load_settings(path).block_icons)

    def test_secondary_color_defaults_for_existing_settings_and_rejects_invalid_values(self):
        self.assertEqual(AppSettings().accent, "#AA7FFF")
        self.assertEqual(AppSettings().secondary, "#D47FFF")
        self.assertEqual(AppSettings.from_json({"version": 1}).accent, "#AA7FFF")
        self.assertEqual(AppSettings.from_json({"version": 1, "accent": "#123456"}).secondary, "#D47FFF")
        self.assertEqual(AppSettings.from_json({"version": 1, "secondary": "#a1b2c3"}).secondary, "#A1B2C3")
        for value in ("green", "#1234", "#12345678", None, 123):
            self.assertEqual(AppSettings.from_json({"version": 1, "secondary": value}).secondary, "#D47FFF")

    def test_custom_colors_validate_alpha(self):
        loaded = AppSettings.from_json({
            "version": 1, "appearance": "Custom",
            "custom_background": "#11223300", "custom_primary": "#abcdef80",
            "custom_secondary": "transparent", "custom_text": "#123",
            "custom_block_text": "#010203FF",
        })
        self.assertEqual(loaded.appearance, "Custom")
        self.assertEqual(loaded.custom_background, "#11223300")
        self.assertEqual(loaded.custom_primary, "#ABCDEF80")
        self.assertEqual(loaded.custom_secondary, "#D47FFF")
        self.assertEqual(loaded.custom_text, "#202026")
        self.assertEqual(loaded.custom_block_text, "#010203FF")

    def test_collapsible_section_preferences_are_local_and_validated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings = AppSettings()
            self.assertFalse(settings.section_expanded["image_align"])
            self.assertTrue(settings.section_expanded["timeline"])
            settings.section_expanded["image_align"] = True
            save_settings(settings, path)
            loaded = load_settings(path)
            self.assertTrue(loaded.section_expanded["image_align"])
            self.assertTrue(loaded.section_expanded["timeline"])
            invalid = AppSettings.from_json({"version": 1, "section_expanded": {
                "image_align": "yes", "timeline": True, "unknown": True}})
            self.assertFalse(invalid.section_expanded["image_align"])
            self.assertTrue(invalid.section_expanded["timeline"])
            self.assertNotIn("unknown", invalid.section_expanded)

    def test_duplicate_shortcut_rejected(self):
        settings = AppSettings()
        settings.shortcuts["eraser"] = settings.shortcuts["brush"]
        self.assertEqual(shortcut_conflict(settings.shortcuts), ("brush", "eraser"))
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                save_settings(settings, Path(folder) / "settings.json")


if __name__ == "__main__":
    unittest.main()
