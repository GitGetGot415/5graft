"""Locate bundled and editable-install assets."""

from pathlib import Path
from functools import lru_cache
import sys

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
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


def accent_asset_pixmap(filename: str, accent: QColor, size: int | QSize | None,
                        *, background: QColor | None = None) -> QPixmap:
    """Load a red-marked icon at display size without smoothing its pixels."""
    dimensions = QSize(size, size) if isinstance(size, int) else size or QSize(0, 0)
    path = asset_path(filename)
    if not path.is_file():
        return QPixmap()
    return QPixmap(_asset_pixmap(str(path), path.stat().st_mtime_ns, accent.rgba(),
                               dimensions.width(), dimensions.height(),
                               background.rgba() if background is not None else None))


@lru_cache(maxsize=128)
def _asset_pixmap(path, modified, accent, width, height, background):
    pixmap = QPixmap(path)
    if pixmap.isNull():
        return pixmap
    pixmap = recolor_accent_pixels(pixmap, QColor.fromRgba(accent),
                                  QColor.fromRgba(background) if background is not None else None)
    if width == height == 0:
        return pixmap
    return pixmap.scaled(
        width, height, Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation)


def paint_asset_icon(painter: QPainter, rect, filename: str, color: QColor, fallback: str) -> None:
    """Paint a pixel icon or its caller's accessible text fallback."""
    pixmap = accent_asset_pixmap(filename, color, QSize(round(rect.width()), round(rect.height())))
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    if pixmap.isNull():
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, fallback)
    else:
        painter.drawPixmap(rect.topLeft(), pixmap)
    painter.restore()
