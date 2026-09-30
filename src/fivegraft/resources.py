"""Locate bundled and editable-install assets."""

from pathlib import Path
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import QStyle, QWidget


def resource_path(filename: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return base / filename


def asset_path(filename: str) -> Path:
    return resource_path("assets") / filename


def qt_standard_icon(widget: QWidget, symbol: QStyle.StandardPixmap, size: int = 16) -> QIcon:
    """Return a usable icon from the current Qt style, or a null icon."""
    icon = widget.style().standardIcon(symbol)
    return icon if not icon.isNull() and not icon.pixmap(size, size).isNull() else QIcon()


def recolor_accent_pixels(pixmap: QPixmap, accent: QColor, background: QColor | None = None) -> QPixmap:
    """Replace red markers with the accent and optional cyan markers with the background."""
    if pixmap.isNull() or not accent.isValid():
        return pixmap
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            replacement = (accent if (color.red(), color.green(), color.blue()) == (255, 0, 0)
                           else background if background is not None and background.isValid()
                           and (color.red(), color.green(), color.blue()) == (0, 255, 255) else None)
            if replacement is not None:
                color.setRed(replacement.red())
                color.setGreen(replacement.green())
                color.setBlue(replacement.blue())
                color.setAlpha(round(color.alpha() * replacement.alphaF()))
                image.setPixelColor(x, y, color)
    return QPixmap.fromImage(image)


def accent_asset_pixmap(filename: str, accent: QColor, size: int) -> QPixmap:
    """Load a red-marked icon at display size without smoothing its pixels."""
    pixmap = QPixmap(str(asset_path(filename)))
    if pixmap.isNull():
        return pixmap
    return recolor_accent_pixels(pixmap, accent).scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation)
