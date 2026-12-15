"""Variable artwork in tray previews, placed calls, and nested reporters."""

import pytest
from qt_helpers import flush

from PySide6.QtGui import QColor

from fivegraft.code import CodeStack, EventHat, Program, make_block, new_id
from fivegraft.block_style import BLOCK_ICONS
from script_helpers import block_icon_pixmap
from fivegraft.block_rows import BlockLabel
from fivegraft.resources import asset_path
from test_code_ui import window, reset


@pytest.mark.parametrize("temporary", [False, True])
@pytest.mark.parametrize("tray", ["Full", "Lite", "Compact"])
def test_variable_icons_follow_block_text_in_tray_workspace_nested_reporters_and_drag(window, temporary, tray):
    reset(window)
    editor = window.code_panel
    filename = "Temp Variable.png" if temporary else "Variable.png"
    source = asset_path(filename).read_bytes()
    window.settings.block_tray = tray
    editor.refresh_block_tray()
    getter, setter = ("get_temp_var", "temp_var") if temporary else ("get_var", "var")
    window.project.variables = ["score"]
    standalone = make_block(getter, variable="score")
    nested = make_block(getter, variable="score")
    statement = make_block(setter, variable="score", value=nested)
    stacks = [CodeStack(new_id(), 40, 40, EventHat(new_id()), [statement]),
              CodeStack(new_id(), 40, 180, commands=[standalone])]
    editor.window.project.active_track.sprite.program = Program(stacks, [s.id for s in stacks])
    editor.sync(rebuild_now=True)
    flush()
    labels = [label for item in editor.items.values() if hasattr(item, "header")
              for label in item.header.findChildren(BlockLabel) if getattr(label, "has_variable_icon", False)]
    assert len(labels) == 3
    prefix = "Temporary variables:" if temporary else "Variables:"
    assert all(label.accessibleName().startswith(prefix) for label in labels)
    for foreground in ("#FFFFFF", "#000000", "#28C97D"):
        window.settings.appearance = "Custom"
        window.settings.custom_block_text = foreground
        window._apply_appearance()
        flush()
        expected = block_icon_pixmap("temporary" if temporary else "variable", foreground).toImage()
        assert (expected.width(), expected.height()) == (BLOCK_ICONS["variable"].width, BLOCK_ICONS["variable"].height)
        ink = [(x, y) for y in range(expected.height()) for x in range(expected.width())
               if expected.pixelColor(x, y).alpha()]
        assert ink and all(expected.pixelColor(x, y) == QColor(foreground) for x, y in ink)
        for label in labels:
            image = label.grab().toImage()
            top = (label.height() - BLOCK_ICONS["variable"].height) // 2
            assert all(image.pixelColor(x, top + y) == QColor(foreground) for x, y in ink)
        for kind in (getter, setter):
            palette = editor.palette_blocks[kind]
            assert palette.has_variable_icon
            image = palette.grab().toImage()
            left = 3 + palette.label_padding
            top = 3 + (26 - BLOCK_ICONS["variable"].height) // 2
            assert all(image.pixelColor(left + x, top + y) == QColor(foreground) for x, y in ink)
            preview, offset = editor.palette_drag_pixmap(kind)
            ratio = preview.devicePixelRatioF()
            image = preview.toImage()
            left = round(((14 if kind == getter else 8) - offset.x()) * ratio)
            # The label's icon stays visible in the full block drag preview.
            assert sum(image.pixelColor(x, y) == QColor(foreground)
                       for x in range(left, min(image.width(), left + round(BLOCK_ICONS["variable"].width * ratio)))
                       for y in range(image.height())) >= .75 * len(ink) * ratio * ratio
    assert asset_path(filename).read_bytes() == source
    window.settings.block_icons = False
    editor.refresh_block_tray()
    window._apply_appearance(font_changed=True)
    flush()
    assert all(not editor.palette_blocks[kind].has_variable_icon for kind in (getter, setter))
    assert not any(getattr(label, "has_variable_icon", False)
                   for item in editor.items.values() if hasattr(item, "header")
                   for label in item.header.findChildren(BlockLabel))
