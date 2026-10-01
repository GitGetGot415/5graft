"""Variable artwork in tray previews, placed calls, and nested reporters."""

from PySide6.QtGui import QColor

from fivegraft.code import CodeStack, EventHat, Program, make_block, new_id
from fivegraft.code_ui import VARIABLE_ICON_HEIGHT, VARIABLE_ICON_WIDTH, variable_block_pixmap
from fivegraft.nested_code_ui import BlockLabel
from fivegraft.resources import asset_path
from test_code_ui import window, reset, flush


def test_variable_icons_follow_block_text_in_tray_workspace_nested_reporters_and_drag(window):
    reset(window)
    editor = window.code_panel
    source = asset_path("Variable.png").read_bytes()
    window.project.variables = ["score"]
    standalone = make_block("get_var", variable="score")
    nested = make_block("get_var", variable="score")
    statement = make_block("var", variable="score", value=nested)
    stacks = [CodeStack(new_id(), 40, 40, EventHat(new_id()), [statement]),
              CodeStack(new_id(), 40, 180, commands=[standalone])]
    editor.window.project.active_track.sprite.program = Program(stacks, [s.id for s in stacks])
    editor.sync(rebuild_now=True)
    flush()
    labels = [label for item in editor.items.values() if hasattr(item, "header")
              for label in item.header.findChildren(BlockLabel) if getattr(label, "has_variable_icon", False)]
    assert len(labels) == 3
    assert all(label.accessibleName().startswith("Variables:") for label in labels)
    for foreground in ("#FFFFFF", "#000000", "#28C97D"):
        window.settings.appearance = "Custom"
        window.settings.custom_block_text = foreground
        window._apply_appearance()
        flush()
        expected = variable_block_pixmap(foreground).toImage()
        assert (expected.width(), expected.height()) == (VARIABLE_ICON_WIDTH, VARIABLE_ICON_HEIGHT)
        ink = [(x, y) for y in range(expected.height()) for x in range(expected.width())
               if expected.pixelColor(x, y).alpha()]
        assert ink and all(expected.pixelColor(x, y) == QColor(foreground) for x, y in ink)
        for label in labels:
            image = label.grab().toImage()
            top = (label.height() - VARIABLE_ICON_HEIGHT) // 2
            assert all(image.pixelColor(x, top + y) == QColor(foreground) for x, y in ink)
        for kind in ("get_var", "var"):
            palette = editor.palette_blocks[kind]
            assert palette.has_variable_icon
            image = palette.grab().toImage()
            left = 3 + palette.label_padding
            top = 3 + (26 - VARIABLE_ICON_HEIGHT) // 2
            assert all(image.pixelColor(left + x, top + y) == QColor(foreground) for x, y in ink)
            preview, offset = editor.palette_drag_pixmap(kind)
            ratio = preview.devicePixelRatioF()
            image = preview.toImage()
            left = round(((14 if kind == "get_var" else 8) - offset.x()) * ratio)
            # The label's icon stays visible in the full block drag preview.
            assert sum(image.pixelColor(x, y) == QColor(foreground)
                       for x in range(left, min(image.width(), left + round(VARIABLE_ICON_WIDTH * ratio)))
                       for y in range(image.height())) >= .75 * len(ink) * ratio * ratio
    assert asset_path("Variable.png").read_bytes() == source
