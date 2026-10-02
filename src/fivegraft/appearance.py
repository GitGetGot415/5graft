"""Shared application palette and window icon for browser and editor."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from .resources import asset_path, recolor_accent_pixels
from .settings import AppSettings


# Each block_colors entry accepts primary, secondary, or a hex color.
LIGHT_COLORS = {"background": "#EEEEEE", "primary": "#AA7FFF", "secondary": "#D47FFF",
                "text": "#000000", "block_text": "#FFFFFF",
                "block_colors": {"Animation": "primary", "Sound": "primary", "Control": "secondary",
                                 "Booleans": "secondary", "Reporters": "secondary", "Variables": "secondary", "Temporary": "secondary",
                                 "Arrays": "secondary", "Custom": "#F55FAF"}}
DARK_COLORS = {"background": "#242424", "primary": "#9B69FF", "secondary": "#CD69FF",
               "text": "#F5F5F7", "block_text": "#FFFFFF",
               "block_colors": {"Animation": "primary", "Sound": "primary", "Control": "secondary",
                                "Booleans": "secondary", "Reporters": "secondary", "Variables": "secondary", "Temporary": "secondary",
                                "Arrays": "secondary", "Custom": "#FF4BA5"}}
MIDNIGHT_COLORS = {"background": "#200020", "primary": "#865BDC", "secondary": "#A152C8",
                   "text": "#F5F5F7", "block_text": "#FFFFFF",
                   "block_colors": {"Animation": "primary", "Sound": "primary", "Control": "secondary",
                                    "Booleans": "secondary", "Reporters": "secondary", "Variables": "secondary", "Temporary": "secondary",
                                    "Arrays": "secondary", "Custom": "#C82B7A"}}

# Add or remove a named appearance here. System and Custom are always available.
APPEARANCE_PRESETS = {"Light": LIGHT_COLORS, "Dark": DARK_COLORS, "Midnight": MIDNIGHT_COLORS}


def appearance_options() -> tuple[str, ...]:
    return ("System", *APPEARANCE_PRESETS, "Custom")

def appearance_colors(settings: AppSettings) -> tuple[dict[str, str | dict[str, str]], bool]:
    if settings.appearance == "Custom":
        colors = {name: getattr(settings, f"custom_{name}")
                  for name in ("background", "primary", "secondary", "text", "block_text")}
    elif settings.appearance == "System":
        colors = DARK_COLORS if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark else LIGHT_COLORS
    else:
        colors = APPEARANCE_PRESETS.get(settings.appearance, LIGHT_COLORS)
    background = color_from_hex(colors["background"])
    dark = contrast_text(QColor(background.red(), background.green(), background.blue())) == QColor("white")
    return dict(colors), dark


def shifted(color: QColor, red: int, green: int | None = None, blue: int | None = None) -> QColor:
    """Shift RGB channels without changing the requested opacity."""
    green = red if green is None else green
    blue = red if blue is None else blue
    return QColor(*(max(0, min(255, value + offset)) for value, offset in
                    zip(color.getRgb()[:3], (red, green, blue))), color.alpha())


def surface_colors(settings: AppSettings) -> dict[str, QColor]:
    """Derive controls and panels from the chosen appearance background."""
    colors, dark = appearance_colors(settings)
    background = color_from_hex(colors["background"])
    offsets = ({"base": (-9, -9, -9), "alternate": (12, 12, 13),
                "button": (17, 17, 19), "border": (49, 49, 54),
                "hover": (34, 34, 39), "pressed": (1, 1, 2),
                "section": (29, 29, 30), "section_border": (55, 55, 59)} if dark else
               {"base": (12, 12, 9), "alternate": (-11, -11, -8),
                "button": (-11, -11, -8), "border": (-52, -51, -45),
                "hover": (2, 2, 2), "pressed": (-30, -30, -24),
                "section": (-2, -2, -1), "section_border": (-52, -51, -45)})
    return {name: shifted(background, *offset) for name, offset in offsets.items()}


def code_background(settings: AppSettings) -> QColor:
    """The code workspace follows the selected background with a small shade shift."""
    return shifted(color_from_hex(appearance_colors(settings)[0]["background"]), -12)


def block_text_color(settings: AppSettings) -> QColor:
    return color_from_hex(appearance_colors(settings)[0]["block_text"])


def color_from_hex(value: str) -> QColor:
    if re.fullmatch(r"#[0-9A-Fa-f]{8}", value):
        return QColor(*(int(value[i:i + 2], 16) for i in (1, 3, 5, 7)))
    return QColor(value)


def css_color(value: str | QColor) -> str:
    color = color_from_hex(value) if isinstance(value, str) else value
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {color.alpha()})"


def contrast_text(background: QColor, backdrop: QColor | None = None) -> QColor:
    """Choose black or white for the color as displayed over its backdrop."""
    alpha = background.alphaF()
    if alpha < 1:
        backdrop = backdrop or QColor("white")
        channels = [background.redF() * alpha + backdrop.redF() * (1 - alpha),
                    background.greenF() * alpha + backdrop.greenF() * (1 - alpha),
                    background.blueF() * alpha + backdrop.blueF() * (1 - alpha)]
    else:
        channels = [background.redF(), background.greenF(), background.blueF()]
    linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
              for value in channels]
    luminance = sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))
    return QColor("black" if luminance > .179 else "white")


def apply_palette(settings: AppSettings) -> bool:
    """Apply interface colors and return whether the effective appearance is dark."""
    colors, dark = appearance_colors(settings)
    settings.accent = colors["primary"]
    settings.secondary = colors["secondary"]
    palette = QPalette()
    background = color_from_hex(colors["background"])
    foreground = color_from_hex(colors["text"])
    palette.setColor(QPalette.ColorRole.Window, background)
    palette.setColor(QPalette.ColorRole.WindowText, foreground)
    surfaces = surface_colors(settings)
    palette.setColor(QPalette.ColorRole.Base, surfaces["base"])
    palette.setColor(QPalette.ColorRole.AlternateBase, surfaces["alternate"])
    palette.setColor(QPalette.ColorRole.Text, foreground)
    palette.setColor(QPalette.ColorRole.Button, surfaces["button"])
    palette.setColor(QPalette.ColorRole.ButtonText, foreground)
    palette.setColor(QPalette.ColorRole.Mid, surfaces["border"])
    disabled = QColor(*(round(foreground.getRgb()[i] * .5 + surfaces["button"].getRgb()[i] * .5)
                        for i in range(3)), foreground.alpha())
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled)
    palette.setColor(QPalette.ColorRole.Highlight, color_from_hex(colors["primary"]))
    palette.setColor(QPalette.ColorRole.Accent, color_from_hex(colors["secondary"]))
    palette.setColor(QPalette.ColorRole.HighlightedText,
                     block_text_color(settings))
    QApplication.instance().setPalette(palette)
    return dark


def apply_window_icon(window: QWidget, settings: AppSettings, dark: bool) -> None:
    icon_path = asset_path("live-icon.png")
    if icon_path.is_file():
        background = color_from_hex(appearance_colors(settings)[0]["background"])
        pixmap = recolor_accent_pixels(QPixmap(str(icon_path)), color_from_hex(settings.accent), background)
        if not pixmap.isNull():
            icon = QIcon()
            # Supply native window and taskbar sizes with nearest-neighbor pixels.
            # Qt otherwise scales the tiny source icon with smoothing.
            for size in (12, 16, 20, 24, 32, 40, 48, 60, 64, 96, 128, 256):
                icon.addPixmap(pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.FastTransformation))
            window.setWindowIcon(icon)
            QApplication.instance().setWindowIcon(icon)
