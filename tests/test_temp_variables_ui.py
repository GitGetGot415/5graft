import pytest
from qt_helpers import flush

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fivegraft.app import apply_app_font
from fivegraft.code import CodeStack, EventHat, Program, locate_node, make_block, new_id
from fivegraft.block_inputs import ReferenceInput
from fivegraft.block_inputs import LiteralInput
from fivegraft.block_rows import BlockLabel
from fivegraft.project_io import load_project, save_project
from test_code_ui import window, reset


@pytest.mark.parametrize("name", ["count", "123", "true", "total points", "é🙂"])
def test_temp_variable_names_are_plain_text_fields_with_undo_and_save(window, tmp_path, name):
    reset(window)
    editor = window.code_panel
    reporter = make_block("get_temp_var")
    statement = make_block("temp_var", value=reporter)
    stack = CodeStack(new_id(), 40, 40, EventHat(new_id()), [statement])
    editor.commit(Program([stack], [stack.id]))
    flush()
    assert {"get_temp_var", "temp_var"} <= set(editor.palette_blocks)
    assert not window.project.variables

    def field(node):
        return next(child for child in editor.items[statement.id].header.findChildren(LiteralInput)
                    if child.node_id == node.id and child.spec.type == "temp_variable")

    for node in (statement, reporter):
        widget = field(node)
        assert widget.text() == "temp"
        assert not any(child.block_id == node.id and child.input_name == "variable"
                       for child in editor.items[statement.id].header.findChildren(ReferenceInput))
        widget.setText(name)
        widget.commit()
        flush()
        assert locate_node(editor.program, node.id)[3].inputs["variable"] == name
        assert field(node).text() == name
        window.undo()
        flush()
        assert field(node).text() == "temp"
        window.redo()
        flush()
        assert field(node).text() == name
    field(reporter).setText(" ")
    field(reporter).commit()
    flush()
    assert field(reporter).text() == name
    assert "Temporary variable names" in editor.diagnostic.text()
    destination = tmp_path / "typed-temp-name.5graft"
    save_project(destination, window.project)
    loaded = load_project(destination)
    assert loaded.active_track.sprite.program.content() == editor.program.content()


def test_temp_var_modes_names_and_icons_follow_live_font_and_appearance_settings(window):
    reset(window)
    editor = window.code_panel
    statement = make_block("temp_var", variable="counter", value=make_block("get_temp_var", variable="counter"))
    stack = CodeStack(new_id(), 40, 40, EventHat(new_id()), [statement])
    editor.commit(Program([stack], [stack.id]))
    app = QApplication.instance()
    original_font = app.font()
    try:
        for font in ("W95F.otf", "Roboto-Regular.ttf"):
            apply_app_font(app, font)
            window._apply_appearance(font_changed=True)
            for mode in ("tween", "change", "set"):
                editor.edit_input(statement.id, "mode", mode)
                flush()
                row = editor.items[statement.id].header
                names = {child.spec.name for child in row.findChildren(LiteralInput) if child.node_id == statement.id}
                assert ("ticks" in names) is (mode == "tween")
                selectors = {child.input_name for child in row.findChildren(ReferenceInput) if child.block_id == statement.id}
                assert selectors == ({"mode", "curve", "easing"} if mode == "tween" else {"mode"})
                for child in row.findChildren(LiteralInput):
                    if child.spec.type == "temp_variable":
                        assert child.text() == "counter"
                        child.setText("canceled")
                        QTest.keyClick(child, Qt.Key.Key_Escape)
                        assert child.text() == "counter"
                labels = row.findChildren(BlockLabel)
                assert all(label.has_variable_icon and label.temporary_variable_icon for label in labels)
                assert editor.palette_blocks["temp_var"].has_variable_icon
                assert editor.palette_blocks["get_temp_var"].has_variable_icon
                assert "Temporary" in editor.palette_headers
    finally:
        app.setFont(original_font)
