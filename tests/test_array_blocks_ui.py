import pytest
from qt_helpers import flush

from PySide6.QtWidgets import QApplication, QLabel

from fivegraft.app import apply_app_font
from fivegraft.block_registry import BLOCKS, CATEGORIES, PALETTE_KINDS
from fivegraft.code import CodeStack, Program, make_block, new_id
from fivegraft.block_inputs import LiteralInput
from fivegraft.block_rows import ReporterLabel
from test_code_ui import window, reset


ARRAY_BLOCKS = [
    ("array_length", "length of array", ["length of array"], ["array"]),
    ("array_item", "item of array", ["item", "of array"], ["index", "array"]),
    ("array_items", "items of array", ["items", "to", "of array"], ["start", "end", "array"]),
    ("array_insert", "insert in array", ["insert", "at", "of array"], ["item", "index", "array"]),
    ("array_replace", "replace in array", ["replace item", "of", "with"], ["index", "array", "item"]),
    ("array_delete", "delete item of array", ["delete item", "of array"], ["index", "array"]),
    ("array_delete_all", "delete all in array", ["delete all", "in array"], ["item", "array"]),
    ("array_index", "item # in array", ["item # of", "in array"], ["item", "array"]),
    ("array_from_text", "array from text", ["array from text"], ["text"]),
    ("array_reverse", "reverse array", ["reverse array"], ["array"]),
    ("array_flat", "flat array", ["flat array", "by depth"], ["array", "depth"]),
    ("array_concat", "array concat", ["array concat"], ["array", "other"]),
    ("array_create", "create array", ["create array by", "with delimiter"], ["text", "delimiter"]),
]


@pytest.mark.parametrize("kind, compact, labels, sockets", ARRAY_BLOCKS)
def test_array_palette_and_workspace_follow_live_appearance(window, kind, compact, labels, sockets):
    reset(window)
    editor = window.code_panel
    node = make_block(kind)
    stack = CodeStack(new_id(), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    app = QApplication.instance()
    original_font = app.font()
    try:
        for font, theme, tray in (("W95F.otf", "Dark", "Full"), ("Roboto-Regular.ttf", "Light", "Compact"),
                                 ("W95F.otf", "Custom", "Lite")):
            apply_app_font(app, font)
            window.settings.appearance = theme
            window.settings.block_tray = tray
            window._apply_appearance(font_changed=True)
            flush()
            palette = editor.palette_blocks[kind]
            assert palette.label == compact
            assert palette.accessibleName() == compact + " palette block"
            assert [content for part, content in palette.preview_parts if part == "label"] == (labels if tray == "Full" else [])
            row = editor.items[node.id].header
            children = [row.layout().itemAt(i).widget() for i in range(row.layout().count())]
            assert [child.text() for child in children if isinstance(child, QLabel)] == labels
            assert [spec.name for nid, spec, widget in editor.sockets if nid == node.id] == sockets
            assert all(isinstance(child, (LiteralInput, ReporterLabel, QLabel)) for child in children)
            assert row.result == ("number" if kind in ("array_length", "array_index") else "value" if kind == "array_item" else "text")
            assert row.grab().width() >= row.sizeHint().width()
    finally:
        app.setFont(original_font)


def test_array_category_and_blocks_follow_requested_order(window):
    editor = window.code_panel
    categories = [editor.categories.item(i).text() for i in range(editor.categories.count())]
    assert categories == list(CATEGORIES)
    assert categories[categories.index("Reporters") + 1] == "Arrays"
    assert categories[categories.index("Arrays") + 1] == "Variables"
    assert [kind for kind in PALETTE_KINDS if BLOCKS[kind].category == "Arrays"] == [entry[0] for entry in ARRAY_BLOCKS]
    assert [kind for kind in editor.palette_blocks if BLOCKS[kind].category == "Arrays"] == [entry[0] for entry in ARRAY_BLOCKS]


def test_array_reporter_can_replace_an_array_socket_and_undo(window):
    from fivegraft.code import locate_node
    from test_nested_code_ui import socket_point

    reset(window)
    editor = window.code_panel
    node = make_block("array_length")
    stack = CodeStack(new_id(), 40, 40, commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    before = editor.program.content()
    editor.create_block("array_create", socket_point(editor, node.id, "array"))
    flush()
    assert locate_node(editor.program, node.id)[3].inputs["array"].kind == "array_create"
    window.undo()
    flush()
    assert editor.program.content() == before
    window.redo()
    flush()
    assert locate_node(editor.program, node.id)[3].inputs["array"].kind == "array_create"
