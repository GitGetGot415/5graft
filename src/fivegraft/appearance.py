"""Shared application palette and window icon for browser and editor."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from .resources import asset_path, recolor_accent_pixels
from .settings import AppSettings


LIGHT_COLORS = {"background": "#F3F3F6", "primary": "#AA7FFF", "secondary": "#D47FFF",
                "text": "#202026", "block_text": "#000000"}
DARK_COLORS = {"background": "#242429", "primary": "#865BDC", "secondary": "#A152C8",
               "text": "#F5F5F7", "block_text": "#FFFFFF"}


def appearance_colors(settings: AppSettings) -> tuple[dict[str, str], bool]:
    dark = settings.appearance == "Dark" or (
        settings.appearance == "System" and QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark)
    if settings.appearance == "Custom":
        colors = {name: getattr(settings, f"custom_{name}")
                  for name in ("background", "primary", "secondary", "text", "block_text")}
        return colors, settings.custom_dark
    return dict(DARK_COLORS if dark else LIGHT_COLORS), dark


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
    palette.setColor(QPalette.ColorRole.Base, QColor("#1B1B20" if dark else "#FFFFFF"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#303036" if dark else "#E8E8EE"))
    palette.setColor(QPalette.ColorRole.Text, foreground)
    palette.setColor(QPalette.ColorRole.Button, QColor("#35353C" if dark else "#E8E8EE"))
    palette.setColor(QPalette.ColorRole.ButtonText, foreground)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText,
                     QColor("#85858F" if dark else "#85858B"))
    palette.setColor(QPalette.ColorRole.Highlight, color_from_hex(colors["primary"]))
    palette.setColor(QPalette.ColorRole.Accent, color_from_hex(colors["secondary"]))
    palette.setColor(QPalette.ColorRole.HighlightedText,
                     block_text_color(settings))
    QApplication.instance().setPalette(palette)
    return dark


def apply_window_icon(window: QWidget, settings: AppSettings, dark: bool) -> None:
    icon_path = asset_path("5graft_icon_darkmode.png" if dark else "5graft_icon_lightmode.png")
    if icon_path.is_file():
        pixmap = recolor_accent_pixels(QPixmap(str(icon_path)), color_from_hex(settings.accent))
        if not pixmap.isNull():
            icon = QIcon(pixmap)
            window.setWindowIcon(icon)
            QApplication.instance().setWindowIcon(icon)
