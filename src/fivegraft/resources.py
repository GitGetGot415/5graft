"""Locate bundled and editable-install assets."""

from pathlib import Path
import sys

from PySide6.QtGui import QColor, QImage, QPixmap


def resource_path(filename: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / filename


def asset_path(filename: str) -> Path:
    return resource_path("assets") / filename


def recolor_accent_pixels(pixmap: QPixmap, accent: QColor) -> QPixmap:
    """Replace exact red marker pixels with the UI accent, preserving alpha."""
    if pixmap.isNull() or not accent.isValid():
        return pixmap
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.red() == 255 and color.green() == 0 and color.blue() == 0:
                color.setRed(accent.red())
                color.setGreen(accent.green())
                color.setBlue(accent.blue())
                image.setPixelColor(x, y, color)
    return QPixmap.fromImage(image)
