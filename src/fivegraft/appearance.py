"""Pure appearance resolution and explicit Qt palette/window-icon application."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Mapping
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from .resources import accent_asset_pixmap

if TYPE_CHECKING:
    from .settings import AppSettings

# Each block_colors entry accepts primary, secondary, or a hex color.
LIGHT_COLORS = {"background": "#EEEEEE", "primary": "#AA7FFF", "secondary": "#D47FFF",
                "text": "#000000", "block_text": "#FFFFFF",
                "block_colors": {"Animation": "primary", "Sound": "secondary", "Control": "#F0A000",
                                 "Booleans": "#4AB435", "Reporters": "#00AAFF", "Arrays": "#0080FF", "Variables": "#FF8000", 
                                 "Temporary": "#FF69FF", "Custom": "#F55FAA"}}
DARK_COLORS = {"background": "#242424", "primary": "#9B69FF", "secondary": "#CD69FF",
               "text": "#F5F5F7", "block_text": "#FFFFFF",
               "block_colors": {"Animation": "primary", "Sound": "secondary", "Control": "#E6AA32",
                                "Booleans": "#4C963E", "Reporters": "#0099E6", "Arrays": "#0078F0", "Variables": "#E67300", 
                                "Temporary": "#DC5BDC", "Custom": "#FF4BA5"}}
MIDNIGHT_COLORS = {"background": "#240024", "primary": "#865BDC", "secondary": "#A152C8",
                   "text": "#F5F5F7", "block_text": "#FFFFFF",
                   "block_colors": {"Animation": "primary", "Sound": "secondary", "Control": "#C8942B",
                                    "Booleans": "#428236", "Reporters": "#008CD2", "Arrays": "#006EDC", "Variables": "#D26900", 
                                    "Temporary": "#C852C8", "Custom": "#C82B7A"}}

# Add or remove a named appearance here. System and Custom are always available.
APPEARANCE_PRESETS = {"Light": LIGHT_COLORS, "Dark": DARK_COLORS, "Midnight": MIDNIGHT_COLORS}




def appearance_options() -> tuple[str, ...]:
    return ("System", *APPEARANCE_PRESETS, "Custom")



def shifted(color: QColor, red: int, green: int | None = None, blue: int | None = None) -> QColor:
    """Shift RGB channels without changing the requested opacity."""
    green = red if green is None else green
    blue = red if blue is None else blue
    return QColor(*(max(0, min(255, value + offset)) for value, offset in
                    zip(color.getRgb()[:3], (red, green, blue))), color.alpha())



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



@dataclass(frozen=True)
class Theme:
    colors: Mapping[str, str]
    block_colors: Mapping[str, str]
    block_sources: Mapping[str, str]
    surfaces: Mapping[str, QColor]
    dark: bool
    code_background: QColor
    block_text: QColor

    @property
    def accent(self) -> str:
        return self.colors["primary"]

    @property
    def secondary(self) -> str:
        return self.colors["secondary"]


def system_is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def resolve_theme(settings: AppSettings, *, system_dark: bool = False) -> Theme:
    """Resolve preferences and an explicit system appearance, with no Qt or settings side effects."""
    if settings.appearance == "Custom":
        colors = {name: getattr(settings, f"custom_{name}")
                  for name in ("background", "primary", "secondary", "text", "block_text")}
        blocks = {name: entry["color"] if entry["source"] == "custom" else colors[entry["source"]]
                  for name, entry in settings.custom_block_colors.items()}
        sources = {name: entry["source"] for name, entry in settings.custom_block_colors.items()}
    else:
        preset = (DARK_COLORS if system_dark else LIGHT_COLORS) if settings.appearance == "System" else APPEARANCE_PRESETS[settings.appearance]
        colors = {name: value for name, value in preset.items() if name != "block_colors"}
        blocks = {name: colors[value] if value in ("primary", "secondary") else value
                  for name, value in preset["block_colors"].items()}
        sources = {name: value if value in ("primary", "secondary") else "custom"
                   for name, value in preset["block_colors"].items()}
    background = color_from_hex(colors["background"])
    dark = contrast_text(QColor(background.red(), background.green(), background.blue())) == QColor("white")
    offsets = ({"base": (-9, -9, -9), "alternate": (12, 12, 13),
                "button": (17, 17, 19), "border": (49, 49, 54),
                "hover": (34, 34, 39), "pressed": (1, 1, 2),
                "section": (29, 29, 30), "section_border": (55, 55, 59)} if dark else
               {"base": (12, 12, 9), "alternate": (-11, -11, -8),
                "button": (-11, -11, -8), "border": (-52, -51, -45),
                "hover": (2, 2, 2), "pressed": (-30, -30, -24),
                "section": (-2, -2, -1), "section_border": (-52, -51, -45)})
    return Theme(MappingProxyType(colors),
                 MappingProxyType(blocks), MappingProxyType(sources),
                 MappingProxyType({name: shifted(background, *offset) for name, offset in offsets.items()}),
                 dark, shifted(background, -12), color_from_hex(colors["block_text"]))



def apply_palette(theme: Theme) -> None:
    """Apply an already resolved theme without changing preferences."""
    colors = theme.colors
    palette = QPalette()
    background = color_from_hex(colors["background"])
    foreground = color_from_hex(colors["text"])
    palette.setColor(QPalette.ColorRole.Window, background)
    palette.setColor(QPalette.ColorRole.WindowText, foreground)
    surfaces = theme.surfaces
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
                     theme.block_text)
    QApplication.instance().setPalette(palette)



def apply_window_icon(window: QWidget, theme: Theme) -> None:
    pixmap = accent_asset_pixmap("live-icon.png", color_from_hex(theme.accent), None,
                                 background=color_from_hex(theme.colors["background"]))
    if pixmap.isNull():
        return
    icon = QIcon()
    # Native window/taskbar sizes stay explicit and use nearest-neighbor pixels.
    for size in (12, 16, 20, 24, 32, 40, 48, 60, 64, 96, 128, 256):
        icon.addPixmap(pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.FastTransformation))
    window.setWindowIcon(icon)
    QApplication.instance().setWindowIcon(icon)
