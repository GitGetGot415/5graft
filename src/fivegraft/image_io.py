"""Still-image costume imports, including SVG rasterization."""

from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from .values import size_text
from .model import PixelDocument
from .png_io import PngError, load_png

IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.jfif *.webp *.bmp *.svg *.gif)"
MAX_IMAGE_FILE_BYTES = 256 * 1024 * 1024


class ImageError(ValueError):
    pass


def load_image(path) -> PixelDocument:
    source = Path(path)
    try:
        if not source.is_file() or not 0 < source.stat().st_size <= MAX_IMAGE_FILE_BYTES:
            raise ImageError(f"Choose an image of at most {size_text(MAX_IMAGE_FILE_BYTES)}")
        if source.suffix.lower() == ".svg":
            renderer = QSvgRenderer(QByteArray(source.read_bytes()))
            if not renderer.isValid():
                raise ImageError("Choose a valid SVG image")
            renderer.setAnimationEnabled(False)
            size = renderer.defaultSize()
            PixelDocument._validate_size(size.width(), size.height())
            image = QImage(size, QImage.Format.Format_RGBA8888)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            try:
                renderer.render(painter)
            finally:
                painter.end()
            return PixelDocument(image.width(), image.height(), bytes(image.constBits()))
        with Image.open(source) as image:
            if image.format == "PNG":
                return load_png(source)
            if image.format not in ("JPEG", "WEBP", "BMP", "GIF"):
                raise ImageError("Choose a PNG, JPEG, JFIF, WebP, BMP, SVG, or still GIF image")
            PixelDocument._validate_size(*image.size)
            if getattr(image, "n_frames", 1) != 1:
                raise ImageError("Import animated images with Add sprite instead of Import costumes")
            rgba = ImageOps.exif_transpose(image).convert("RGBA")
            return PixelDocument(rgba.width, rgba.height, rgba.tobytes())
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, PngError, ValueError) as error:
        if isinstance(error, ImageError):
            raise
        raise ImageError(f"Could not import image: {error}") from error
