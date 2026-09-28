"""Shared application palette and window icon for browser and editor."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from .resources import asset_path, recolor_accent_pixels
from .settings import AppSettings


def apply_palette(settings: AppSettings) -> bool:
    """Apply interface colors and return whether the effective appearance is dark."""
    dark = settings.appearance == "Dark" or (
        settings.appearance == "System" and QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    )
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#242429" if dark else "#F3F3F6"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#F5F5F7" if dark else "#202026"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#1B1B20" if dark else "#FFFFFF"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#303036" if dark else "#E8E8EE"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#F5F5F7" if dark else "#202026"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#35353C" if dark else "#E8E8EE"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#F5F5F7" if dark else "#202026"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText,
                     QColor("#85858F" if dark else "#85858B"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(settings.accent))
    palette.setColor(QPalette.ColorRole.Accent, QColor(settings.secondary))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#111111"))
    QApplication.instance().setPalette(palette)
    return dark


def apply_window_icon(window: QWidget, settings: AppSettings, dark: bool) -> None:
    icon_path = asset_path("5graft_icon_darkmode.png" if dark else "5graft_icon_lightmode.png")
    if icon_path.is_file():
        pixmap = recolor_accent_pixels(QPixmap(str(icon_path)), QColor(settings.accent))
        if not pixmap.isNull():
            icon = QIcon(pixmap)
            window.setWindowIcon(icon)
            QApplication.instance().setWindowIcon(icon)
