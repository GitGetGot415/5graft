import pytest
from qt_helpers import flush

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from fivegraft.app import apply_app_font
from fivegraft.block_registry import BLOCKS, INPUT_CHOICES, PALETTE_KINDS, palette_label, DROPDOWN_TYPES
from fivegraft.code import CodeStack, Program, locate_node, make_block, new_id
from fivegraft.block_inputs import ReferenceInput
from fivegraft.block_inputs import LiteralInput
from fivegraft.block_rows import ReporterLabel
from fivegraft.project_io import load_project, save_project
from test_code_ui import window, reset


@pytest.mark.parametrize("kind, labels, sockets", [
    ("length", ["length of"], ["text"]),
    ("join", ["join"], ["value_0", "value_1"]),
    ("contains", ["contains", "?"], ["text", "search"]),
    ("letter", ["letter", "of"], ["index", "text"]),
    ("extract", ["letters", "to", "of"], ["start", "end", "text"]),
    ("replace", ["replace", "with", "in"], ["search", "replacement", "text"]),
    ("index", ["index of", "in"], ["search", "text"]),
    ("get_item", ["get item", "of", "split by"], ["index", "text", "separator"]),
    ("convert", ["convert", "to"], ["text"]),
    ("is", ["is", "?"], ["value"]),
])
def test_text_palette_labels_workspace_words_and_sockets_with_live_appearance(window, kind, labels, sockets):
    reset(window)
    editor = window.code_panel
    node = make_block(kind)
    stack = CodeStack(new_id(), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    assert editor.palette_blocks[kind].label == palette_label(kind) == ("letters" if kind == "extract" else kind.replace("_", " "))
    assert editor.palette_blocks[kind].accessibleName() == palette_label(kind) + " palette block"
    app = QApplication.instance()
    original_font = app.font()
    try:
        for font, theme, tray in (("W95F.otf", "Dark", "Full"), ("Roboto-Regular.ttf", "Light", "Compact")):
            apply_app_font(app, font)
            window.settings.appearance = theme
            window.settings.block_tray = tray
            window._apply_appearance(font_changed=True)
            flush()
            row = editor.items[node.id].header
            assert row.result == ("boolean" if kind in ("contains", "is") else "number" if kind in ("length", "index") else "text")
            children = [row.layout().itemAt(i).widget() for i in range(row.layout().count())]
            assert [child.text() for child in children if isinstance(child, QLabel)] == labels
            assert [spec.name for nid, spec, widget in editor.sockets if nid == node.id and spec.type not in DROPDOWN_TYPES] == sockets
            if kind == "contains":
                assert isinstance(children[0], LiteralInput) and isinstance(children[1], ReporterLabel)
            for child in children:
                if isinstance(child, ReferenceInput):
                    assert tuple(child.itemData(i) for i in range(child.count())) == INPUT_CHOICES[child.reference_type]
            assert row.grab().width() >= row.sizeHint().width()
    finally:
        app.setFont(original_font)


def test_text_blocks_keep_reference_order_within_categories(window):
    editor = window.code_panel
    assert [kind for kind in PALETTE_KINDS if kind in ("length", "join", "letter", "extract", "replace", "index", "get_item", "convert")] == [
        "length", "join", "letter", "extract", "replace", "index", "get_item", "convert"]
    assert BLOCKS[editor.palette_blocks["contains"].kind].category == "Booleans"
    assert BLOCKS[editor.palette_blocks["is"].kind].category == "Booleans"


@pytest.mark.parametrize("nested", [False, True])
def test_join_buttons_detach_removed_reporter_and_undo_save(window, tmp_path, nested):
    reset(window)
    editor = window.code_panel
    join = make_block("join")
    owner = make_block("length", text=join) if nested else join
    stack = CodeStack(new_id(), 40, 40, commands=[owner])
    editor.commit(Program([stack], [stack.id]))
    flush()

    def row():
        return next(label.parentWidget() for label in editor.items[owner.id].header.findChildren(ReporterLabel)
                    if label.node.id == join.id)

    def click(attribute):
        button = getattr(row(), attribute)
        header = editor.items[owner.id].header
        point = header.graphicsProxyWidget().mapToScene(QPointF(button.mapTo(header, button.rect().center())))
        editor.view._center_with_space(point)
        flush()
        QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(point))
        flush()

    assert not row().remove_input_button.isEnabled()
    click("add_input_button")
    click("add_input_button")
    assert [spec.name for nid, spec, widget in editor.sockets if nid == join.id] == [f"value_{i}" for i in range(4)]
    assert not row().findChildren(ReferenceInput)
    removed = make_block("convert", text="c")
    editor.edit_input(join.id, "value_3", removed)
    flush()
    before = editor.program.content()
    click("remove_input_button")
    assert "value_3" not in locate_node(editor.program, join.id)[3].inputs
    assert any(stack.event is None and stack.commands[0].id == removed.id for stack in editor.program.stacks)
    after = editor.program.content()
    window.undo()
    flush()
    assert editor.program.content() == before
    window.redo()
    flush()
    assert editor.program.content() == after
    click("remove_input_button")
    assert not row().remove_input_button.isEnabled()
    destination = tmp_path / "joined-text.5graft"
    save_project(destination, window.project)
    loaded = load_project(destination)
    assert loaded.active_track.sprite.program.content() == editor.program.content()
