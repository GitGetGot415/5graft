from copy import deepcopy
from dataclasses import asdict
from unittest.mock import patch

import pytest
from PySide6.QtGui import QColor

from fivegraft.appearance import resolve_theme, color_from_hex
from fivegraft.settings import AppSettings


@pytest.mark.parametrize("appearance", ["System", "Light", "Dark", "Midnight", "Custom"])
def test_theme_resolution_leaves_preferences_and_qt_untouched(appearance):
    settings = AppSettings(appearance=appearance, custom_primary="#12345680")
    before = deepcopy(asdict(settings))
    with patch("fivegraft.appearance.QGuiApplication.styleHints", side_effect=AssertionError("Qt lookup")):
        theme = resolve_theme(settings, system_dark=True)
    assert asdict(settings) == before
    assert theme.colors["primary"] == theme.accent
    assert "accent" not in asdict(settings)
    settings.custom_primary = "#ABCDEF"
    if appearance == "Custom":
        assert theme.accent == "#12345680"


def test_system_appearance_uses_explicit_detection_result():
    settings = AppSettings(appearance="System")
    assert resolve_theme(settings, system_dark=False) == resolve_theme(AppSettings(appearance="Light"))
    assert resolve_theme(settings, system_dark=True) == resolve_theme(AppSettings(appearance="Dark"))


def test_custom_theme_preserves_opacity_in_colors_and_surfaces():
    settings = AppSettings(appearance="Custom", custom_background="#12345680",
                           custom_primary="#10203040", custom_secondary="#40506070",
                           custom_block_text="#ABCDEF90")
    settings.custom_block_colors["Sound"] = {"source": "secondary", "color": "#000000"}
    settings.custom_block_colors["Custom"] = {"source": "custom", "color": "#FEDCBA20"}
    theme = resolve_theme(settings)
    assert color_from_hex(theme.accent).getRgb() == (16, 32, 48, 64)
    assert theme.block_colors["Sound"] == theme.secondary
    assert color_from_hex(theme.block_colors["Custom"]).getRgb() == (254, 220, 186, 32)
    assert theme.block_text == QColor(171, 205, 239, 144)
    assert theme.code_background.alpha() == 128
    assert all(color.alpha() == 128 for color in theme.surfaces.values())
