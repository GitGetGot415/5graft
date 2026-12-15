"""Animation block icons follow the workspace text color."""

import pytest
from qt_helpers import flush

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor

from fivegraft.appearance import contrast_text
from fivegraft.block_registry import BLOCKS, PALETTE_KINDS
from fivegraft.block_style import BLOCK_ICONS
from script_helpers import block_icon_pixmap
from fivegraft.block_rows import StatementLabel
from fivegraft.resources import asset_path
from test_code_ui import window, reset


@pytest.mark.parametrize("kind,rich", [("set_x", False), ("switch_costume", False),
                                       ("go_to", True), ("graphics", True)])
def test_animation_icons_match_text_in_palette_workspace_and_preview(window, kind, rich):
    reset(window)
    editor = window.code_panel
    source = asset_path("Animation.png").read_bytes()
    expected = block_icon_pixmap("animation", "#ffffff").toImage()
    assert (expected.width(), expected.height()) == (BLOCK_ICONS["animation"].width, BLOCK_ICONS["animation"].height)
    ink = [(x, y) for y in range(expected.height()) for x in range(expected.width())
           if expected.pixelColor(x, y).alpha()]
    assert len(ink) == 58
    assert all(expected.pixelColor(x, y) == QColor("white") for x, y in ink)
    assert all(editor.palette_blocks[name].has_animation_icon
               for name in PALETTE_KINDS if BLOCKS[name].category == "Animation")

    editor.create_block(kind, QPointF(40, 40))
    flush()
    node = next(node for node in editor.program.nodes() if node.kind == kind)
    item = editor.items[node.id]
    label = item.header.findChild(StatementLabel) if rich else None
    assert label.has_animation_icon if rich else item.has_animation_icon
    if label is not None:
        assert label.accessibleName().startswith("Animation:")

    for accent in ("#654321", "#F5F5F5"):
        window.settings.appearance = "Custom"
        window.settings.custom_primary = accent
        window.settings.custom_block_text = contrast_text(QColor(accent)).name()
        window._apply_appearance()
        flush()
        foreground = contrast_text(QColor(accent))
        palette = editor.palette_blocks.get(kind)
        if palette is not None:
            image = palette.grab().toImage()
            top = 3 + (26 - BLOCK_ICONS["animation"].height) // 2
            assert all(image.pixelColor(3 + palette.label_padding + x, top + y) == foreground for x, y in ink)
        if label is not None:
            image = label.grab().toImage()
            top = (label.height() - BLOCK_ICONS["animation"].height) // 2
            assert all(image.pixelColor(x, top + y) == foreground for x, y in ink)
        preview, offset = editor.palette_drag_pixmap(kind)
        image = preview.toImage()
        ratio = preview.devicePixelRatioF()
        icon_x = 8 if rich else 10
        left = round((icon_x - offset.x()) * ratio)
        top = round((5 - offset.y()) * ratio)
        pixels = [(x, y) for y in range(top, top + round(BLOCK_ICONS["animation"].height * ratio))
                  for x in range(left, left + round(BLOCK_ICONS["animation"].width * ratio))
                  if image.pixelColor(x, y) == foreground]
        assert len(pixels) >= 50 * ratio * ratio
    assert asset_path("Animation.png").read_bytes() == source
