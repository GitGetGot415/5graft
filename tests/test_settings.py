import pytest
from pathlib import Path
import tempfile

from fivegraft.settings import (DEFAULT_ROTATION_SNAP_RANGE, AppSettings, default_shortcuts,
                                load_settings, save_settings, shortcut_conflict)


class TestSettings:
    def test_defaults_persist_and_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings = AppSettings(appearance="Dark", font="Roboto-Regular.ttf", custom_primary="#112233", custom_secondary="#DD8899", grid_enabled=False,
                                   canvas_checker_dark=True, stage_checker_dark=False,
                                   rotation_snap_enabled=False, rotation_snap_range=10.5,
                                   project_folder=str(Path(folder)), onion_enabled=False,
                                   recent_colors=["#ABCDEF80"])
            save_settings(settings, path)
            loaded = load_settings(path)
            assert loaded.appearance == "Dark"
            assert loaded.font == "Roboto-Regular.ttf"
            assert loaded.custom_primary == "#112233"
            assert loaded.custom_secondary == "#DD8899"
            assert not loaded.grid_enabled
            assert loaded.canvas_checker_dark
            assert not loaded.stage_checker_dark
            assert not loaded.rotation_snap_enabled
            assert loaded.rotation_snap_range == 10.5
            assert loaded.project_folder == str(Path(folder))
            assert not loaded.onion_enabled
            assert loaded.recent_colors == ["#ABCDEF80"]
            assert loaded.shortcuts == default_shortcuts()

    def test_rotation_snap_settings_reject_invalid_values(self):
        for value in (-1, 23, True, "five"):
            settings = AppSettings.from_json({"version": 1, "rotation_snap_range": value,
                                              "rotation_snap_enabled": "off"})
            assert settings.rotation_snap_enabled
            assert settings.rotation_snap_range == DEFAULT_ROTATION_SNAP_RANGE

    def test_font_defaults_to_w95f_and_rejects_invalid_values(self):
        assert AppSettings.from_json({"version": 1}).font == "W95F.otf"
        for value in ("../other.ttf", "native", 1, None):
            assert AppSettings.from_json({"version": 1, "font": value}).font == "W95F.otf"

    def test_block_tray_defaults_validates_and_persists(self):
        assert AppSettings().block_tray == "Full"
        for invalid in ("Wide", "full", None, 1):
            assert AppSettings.from_json({"version": 1, "block_tray": invalid}).block_tray == "Full"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            for mode in ("Full", "Lite", "Compact"):
                save_settings(AppSettings(block_tray=mode), path)
                assert load_settings(path).block_tray == mode

    def test_named_appearances_follow_the_preset_registry(self):
        from unittest.mock import patch
        from fivegraft.appearance import APPEARANCE_PRESETS, LIGHT_COLORS
        assert AppSettings.from_json({"version": 1, "appearance": "Midnight"}).appearance == "Midnight"
        with patch.dict(APPEARANCE_PRESETS, {"Dawn": LIGHT_COLORS}):
            assert AppSettings.from_json({"version": 1, "appearance": "Dawn"}).appearance == "Dawn"

    def test_category_colors_validate_and_persist(self):
        from copy import deepcopy
        from fivegraft.block_registry import CATEGORIES
        from fivegraft.appearance import LIGHT_COLORS
        defaults = AppSettings().custom_block_colors
        for name in CATEGORIES:
            assert defaults[name]["source"] == (LIGHT_COLORS["block_colors"][name] if LIGHT_COLORS["block_colors"][name] in ("primary", "secondary") else "custom")
        assert defaults["Custom"]["color"] == LIGHT_COLORS["block_colors"]["Custom"]
        settings = AppSettings(appearance="Custom")
        settings.custom_block_colors["Sound"] = {"source": "custom", "color": "#12345680"}
        settings.custom_block_colors["Control"]["source"] = "primary"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_settings(settings, path)
            assert load_settings(path).custom_block_colors == settings.custom_block_colors
        for entry in ({"source": "unknown", "color": "#123456"},
                      {"source": "custom", "color": "invalid"},
                      {"source": [], "color": "#123456"}, None):
            invalid = deepcopy(defaults)
            invalid["Sound"] = entry
            loaded = AppSettings.from_json({"version": 1, "custom_block_colors": invalid})
            assert loaded.custom_block_colors == defaults
        assert AppSettings().custom_block_colors == defaults

    def test_block_icons_default_validate_and_persist(self):
        assert AppSettings().block_icons
        for invalid in ("Hide", None, 1, []):
            assert AppSettings.from_json({"version": 1, "block_icons": invalid}).block_icons
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            save_settings(AppSettings(block_icons=False), path)
            assert not load_settings(path).block_icons


    def test_custom_colors_validate_alpha(self):
        loaded = AppSettings.from_json({
            "version": 1, "appearance": "Custom",
            "custom_background": "#11223300", "custom_primary": "#abcdef80",
            "custom_secondary": "transparent", "custom_text": "#123",
            "custom_block_text": "#010203FF",
        })
        assert loaded.appearance == "Custom"
        assert loaded.custom_background == "#11223300"
        assert loaded.custom_primary == "#ABCDEF80"
        assert loaded.custom_secondary == "#D47FFF"
        assert loaded.custom_text == "#202026"
        assert loaded.custom_block_text == "#010203FF"

    def test_collapsible_section_preferences_are_local_and_validated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings = AppSettings()
            assert not settings.section_expanded["image_align"]
            assert settings.section_expanded["timeline"]
            settings.section_expanded["image_align"] = True
            save_settings(settings, path)
            loaded = load_settings(path)
            assert loaded.section_expanded["image_align"]
            assert loaded.section_expanded["timeline"]
            invalid = AppSettings.from_json({"version": 1, "section_expanded": {
                "image_align": "yes", "timeline": True, "unknown": True}})
            assert not invalid.section_expanded["image_align"]
            assert invalid.section_expanded["timeline"]
            assert "unknown" not in invalid.section_expanded

    def test_duplicate_shortcut_rejected(self):
        settings = AppSettings()
        settings.shortcuts["eraser"] = settings.shortcuts["brush"]
        assert shortcut_conflict(settings.shortcuts) == ("brush", "eraser")
        with tempfile.TemporaryDirectory() as folder:
            with pytest.raises(ValueError, match="Duplicate"):
                save_settings(settings, Path(folder) / "settings.json")
