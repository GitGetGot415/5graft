import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from fivegraft.resources import accent_asset_pixmap


def test_shared_asset_cache_preserves_pixels_and_separates_colors_sizes_and_opacity(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "markers.png"
    source = QImage(3, 1, QImage.Format.Format_RGBA8888)
    source.setPixelColor(0, 0, QColor(255, 0, 0, 128))
    source.setPixelColor(1, 0, QColor(0, 255, 255))
    source.setPixelColor(2, 0, QColor(10, 20, 30))
    assert source.save(str(path))
    before = path.read_bytes()
    with patch("fivegraft.resources.asset_path", return_value=path):
        color = QColor(40, 60, 80, 128)
        background = QColor(90, 100, 110)
        first = accent_asset_pixmap(path.name, color, QSize(6, 2), background=background)
        result = first.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        # Every original pixel becomes an exact two-by-two group.
        assert result.pixelColor(0, 0) == result.pixelColor(1, 1) == QColor(40, 60, 80, 64)
        assert result.pixelColor(2, 0) == background
        assert result.pixelColor(4, 0) == QColor(10, 20, 30)
        small = accent_asset_pixmap(path.name, QColor("white"), QSize(3, 1))
        assert small.size() == QSize(3, 1)
        assert small.toImage().pixelColor(0, 0).getRgb() == (255, 255, 255, 128)
        first.fill(QColor("black"))
        again = accent_asset_pixmap(path.name, color, QSize(6, 2), background=background)
        assert again.toImage().convertToFormat(QImage.Format.Format_RGBA8888) == result
    assert path.read_bytes() == before
