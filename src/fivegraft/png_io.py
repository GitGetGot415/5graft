"""PNG-only import and atomic export."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import tempfile

from PIL import Image, UnidentifiedImageError

from .model import MAX_SIZE, PixelDocument

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class PngError(ValueError):
    pass


def load_png(path: str | Path) -> PixelDocument:
    source = Path(path)
    try:
        with source.open("rb") as stream:
            header = stream.read(29)
        if len(header) < 29 or header[:8] != PNG_SIGNATURE or header[12:16] != b"IHDR":
            raise PngError("Choose a valid PNG image.")
        width, height = struct.unpack(">II", header[16:24])
        bit_depth = header[24]
        if not 1 <= width <= MAX_SIZE or not 1 <= height <= MAX_SIZE:
            raise PngError(f"PNG dimensions must each be between 1 and {MAX_SIZE} pixels. The image was not opened.")
        if bit_depth == 16:
            raise PngError("16-bit PNG channels are not supported. The image was not opened.")
        with Image.open(source) as image:
            if image.format != "PNG":
                raise PngError("Choose a valid PNG image.")
            if getattr(image, "n_frames", 1) != 1:
                raise PngError("Animated PNG files are not supported. The image was not opened.")
            rgba = image if image.mode == "RGBA" else image.convert("RGBA")
            rgba.load()
            return PixelDocument(width, height, rgba.tobytes())
    except (OSError, UnidentifiedImageError) as error:
        raise PngError(f"Could not open PNG: {error}") from error


def save_png(path: str | Path, document: PixelDocument) -> None:
    destination = Path(path)
    temporary: str | None = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".pixel-save-", suffix=".png", dir=destination.parent)
        os.close(descriptor)
        image = Image.frombytes("RGBA", (document.width, document.height), bytes(document.pixels))
        image.save(temporary, format="PNG")
        os.replace(temporary, destination)
    except OSError as error:
        raise PngError(f"Could not save PNG: {error}") from error
    finally:
        if temporary is not None and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass
