from pathlib import Path
import tempfile
import unittest

from fivegraft.settings import (DEFAULT_ROTATION_SNAP_RANGE, AppSettings, default_shortcuts,
                                load_settings, save_settings, shortcut_conflict)


class SettingsTests(unittest.TestCase):
    def test_defaults_persist_and_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings = AppSettings(appearance="Dark", accent="#112233", secondary="#DD8899", grid_enabled=False,
                                   canvas_checker_dark=True, stage_checker_dark=False,
                                   code_background_dark=True,
                                   rotation_snap_enabled=False, rotation_snap_range=10.5,
                                   project_folder=str(Path(folder)), onion_enabled=False,
                                   recent_colors=["#ABCDEF80"])
            settings.block_colors.update(Booleans="#123456", Animation="#654321", Control="#ABCDEF", Reporters="#FEDCBA")
            save_settings(settings, path)
            loaded = load_settings(path)
            self.assertEqual(loaded.appearance, "Dark")
            self.assertEqual(loaded.accent, "#112233")
            self.assertEqual(loaded.secondary, "#DD8899")
            self.assertEqual(loaded.block_colors, settings.block_colors)
            self.assertFalse(loaded.grid_enabled)
            self.assertTrue(loaded.canvas_checker_dark)
            self.assertFalse(loaded.stage_checker_dark)
            self.assertTrue(loaded.code_background_dark)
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

    def test_code_background_preserves_old_settings_and_validates_choice(self):
        old = AppSettings.from_json({"version": 1, "appearance": "Dark", "accent": "#123456"})
        self.assertIsNone(old.code_background_dark)
        self.assertEqual(old.appearance, "Dark")
        self.assertEqual(old.accent, "#123456")
        for value in (True, False):
            self.assertIs(AppSettings.from_json({"version": 1, "code_background_dark": value}).code_background_dark, value)
        for value in (1, "dark", [], None):
            self.assertIsNone(AppSettings.from_json({"version": 1, "code_background_dark": value}).code_background_dark)

    def test_block_color_defaults_and_validation(self):
        defaults = {"Animation": "#9956CA", "Sound": "#CF63CF", "Control": "#AE7026", "Booleans": "#4C69D1", "Reporters": "#397D44"}
        self.assertEqual(AppSettings().block_colors, defaults)
        loaded = AppSettings.from_json({"version": 1, "block_colors": {
            "Booleans": "#aabbcc", "Animation": "#12345678", "Control": None, "Unknown": "#123456"}})
        self.assertEqual(loaded.block_colors, defaults | {"Booleans": "#AABBCC"})
        loaded.block_colors["Animation"] = "#FFFFFF"
        self.assertEqual(AppSettings().block_colors, defaults)

    def test_secondary_color_defaults_for_existing_settings_and_rejects_invalid_values(self):
        self.assertEqual(AppSettings().accent, "#AA7FFF")
        self.assertEqual(AppSettings().secondary, "#D47FFF")
        self.assertEqual(AppSettings.from_json({"version": 1}).accent, "#AA7FFF")
        self.assertEqual(AppSettings.from_json({"version": 1, "accent": "#123456"}).secondary, "#D47FFF")
        self.assertEqual(AppSettings.from_json({"version": 1, "secondary": "#a1b2c3"}).secondary, "#A1B2C3")
        for value in ("green", "#1234", "#12345678", None, 123):
            self.assertEqual(AppSettings.from_json({"version": 1, "secondary": value}).secondary, "#D47FFF")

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
