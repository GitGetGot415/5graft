import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from fivegraft.image_io import ImageError, load_image
from fivegraft.model import MAX_SIZE


@pytest.mark.parametrize("suffix,format", [("jpg", "JPEG"), ("jpeg", "JPEG"), ("jfif", "JPEG"),
                                           ("webp", "WEBP"), ("bmp", "BMP"), ("png", "PNG")])
def test_costume_image_formats_decode_into_rgba(tmp_path, suffix, format):
    path = tmp_path / ("costume." + suffix)
    source = Image.new("RGB", (3, 2), (20, 60, 100))
    source.save(path, format=format)
    drawing = load_image(path)
    assert (drawing.width, drawing.height) == (3, 2)
    assert drawing.pixel(0, 0)[3] == 255
    assert all(abs(a - b) < 5 for a, b in zip(drawing.pixel(0, 0)[:3], (20, 60, 100)))


def test_image_import_preserves_png_alpha_and_rgba(tmp_path):
    path = tmp_path / "exact.png"
    Image.new("RGBA", (2, 2), (12, 34, 56, 78)).save(path)
    assert load_image(path).pixel(1, 1) == (12, 34, 56, 78)


def test_svg_is_rasterized_at_its_dimensions_with_transparency(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "vector.svg"
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="3" height="2">'
                    '<rect width="2" height="2" fill="#123456"/></svg>', encoding="utf-8")
    drawing = load_image(path)
    assert (drawing.width, drawing.height) == (3, 2)
    assert drawing.pixel(0, 0) == (18, 52, 86, 255)
    assert drawing.pixel(2, 0)[3] == 0
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 3"/>', encoding="utf-8")
    assert (load_image(path).width, load_image(path).height) == (4, 3)


@pytest.mark.parametrize("suffix", ["svg", "bmp", "png"])
@pytest.mark.parametrize("size", [(8192, 1), (1, 8192)])
def test_image_import_accepts_8192_pixel_dimensions(tmp_path, suffix, size):
    path = tmp_path / ("large." + suffix)
    if suffix == "svg":
        path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{size[0]}" height="{size[1]}"/>')
    else:
        Image.new("RGBA" if suffix == "png" else "RGB", size).save(path)
    drawing = load_image(path)
    assert (drawing.width, drawing.height) == size


@pytest.mark.parametrize("suffix", ["svg", "bmp", "png"])
@pytest.mark.parametrize("size", [(MAX_SIZE + 1, 1), (1, MAX_SIZE + 1)])
def test_image_import_enforces_canvas_size_before_allocation(tmp_path, suffix, size):
    path = tmp_path / ("oversize." + suffix)
    if suffix == "svg":
        path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{size[0]}" height="{size[1]}"/>')
    else:
        Image.new("RGB", size).save(path)
    with pytest.raises(ImageError, match=str(MAX_SIZE)):
        load_image(path)


def test_image_import_rejects_invalid_images_and_animation(tmp_path):
    path = tmp_path / "broken.svg"
    path.write_text("invalid")
    with pytest.raises(ImageError, match="SVG"):
        load_image(path)
    path = tmp_path / "animated.gif"
    Image.new("RGB", (1, 1), "red").save(path, save_all=True,
        append_images=[Image.new("RGB", (1, 1), "blue")], duration=100)
    with pytest.raises(ImageError, match="Add sprite"):
        load_image(path)
