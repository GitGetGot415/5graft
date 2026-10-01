import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication
from fivegraft.code_ui import OperandInput, ReferenceInput

from fivegraft.animation import Sprite, new_id
from fivegraft.code import CodeStack, EventHat, Program, make_block
from fivegraft.main_window import MainWindow
from fivegraft.project import Project, SpriteTrack
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings


def program(*stacks):
    return Program(list(stacks), [stack.id for stack in stacks])


def stack(tick, *commands, mode="tick", broadcast=""):
    return CodeStack(new_id(), event=EventHat(new_id(), tick, mode, broadcast), commands=list(commands))


def test_variables_set_change_glide_and_seek(tmp_path):
    project = Project.create(width=2, height=2)
    project.variables = ["score"]
    sprite = project.active_track.sprite
    sprite.program = program(stack(0, make_block("var", mode="set", variable="score", value=4),
                                   make_block("var", mode="change", variable="score", value=2),
                                   make_block("var", mode="glide", variable="score", value=14, ticks=8)))
    project.validate()
    evaluator = project.evaluator()
    assert evaluator.evaluate(0).variables["score"] == 6
    assert evaluator.evaluate(4).variables["score"] == 10
    assert evaluator.evaluate(8).variables["score"] == 14
    assert evaluator.evaluate(2).variables["score"] == 8
    path = tmp_path / "variables.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.variables == ["score"]
    assert loaded.evaluator().evaluate(8).variables["score"] == 14


def test_broadcast_reaches_same_and_other_sprite_and_get_of_other(tmp_path):
    project = Project.create(width=2, height=2)
    project.variables = ["count"]
    project.broadcasts = ["go"]
    first = project.active_track.sprite
    second = Sprite(new_id(), "Second", 2, 2)
    project.add_visual_track(SpriteTrack(new_id(), "Second", second))
    first.program = program(
        stack(0, make_block("set_x", value=7), make_block("broadcast", broadcast="go")),
        stack(0, make_block("var", mode="change", variable="count", value=1),
              mode="receive", broadcast="go"))
    second.program = program(stack(0,
                                   make_block("var", mode="change", variable="count", value=1),
                                   make_block("set_y", value=make_block("get", property="x position",
                                                                        sprite_id=first.id)),
                                   mode="receive", broadcast="go"))
    project.validate()
    state = project.evaluator().evaluate(0)
    assert state.variables["count"] == 2
    assert state.sprites[second.id].y == 7
    path = tmp_path / "broadcast.5graft"
    save_project(path, project)
    loaded = load_project(path)
    assert loaded.broadcasts == ["go"]
    assert loaded.evaluator().evaluate(0).variables["count"] == 2


def test_variables_tab_creates_project_names_and_undoes():
    app = QApplication.instance() or QApplication([])
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(Project.create(initially_saved=True))
    try:
        window.show()
        app.processEvents()
        assert window.editor_tabs.tabText(3) == "Variables"
        window.editor_tabs.setCurrentWidget(window.variables_panel)
        window.variables_panel.add_name("variables", "score")
        window.variables_panel.add_name("broadcasts", "go")
        assert window.project.variables == ["score"]
        assert window.project.broadcasts == ["go"]
        assert window.project.dirty
        window.undo()
        assert window.project.broadcasts == []
        assert window.variables_panel.lists["broadcasts"].count() == 0
    finally:
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()


def test_receive_hat_and_variable_dropdowns_in_code_workspace():
    app = QApplication.instance() or QApplication([])
    project = Project.create(width=2, height=2)
    project.variables = ["score"]
    project.broadcasts = ["go"]
    sprite = project.active_track.sprite
    other = Sprite(new_id(), "Other", 2, 2)
    project.add_visual_track(SpriteTrack(new_id(), "Other", other), select=False)
    tick_stack = stack(0)
    receiver = stack(0, make_block("var", variable="score", value=make_block("get")),
                     mode="receive")
    sprite.program = program(tick_stack, receiver)
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(project)
    try:
        window.show()
        app.processEvents()
        editor = window.code_panel
        tick_hat = editor.items[tick_stack.event.id]
        assert isinstance(tick_hat.input, OperandInput)
        assert tick_hat.mode_input is None
        assert editor.palette_blocks["receive"].label == "receive"
        signal = editor.items[receiver.event.id].input
        assert isinstance(signal, ReferenceInput)
        signal.setCurrentIndex(signal.findData("go"))
        signal.activated.emit(signal.currentIndex())
        app.processEvents()
        assert editor.program.stacks[1].event.broadcast == "go"
        assert signal.itemText(signal.findData("go")) == "go"
        variable = next(control for control in editor.items[receiver.commands[0].id].header.findChildren(ReferenceInput)
                        if control.input_name == "variable")
        assert variable.findData("score") >= 0
        source = next(control for control in editor.items[receiver.commands[0].id].header.findChildren(ReferenceInput)
                      if control.input_name == "sprite_id")
        assert source.itemText(source.findData(other.id)) == "Other"
        count = len(editor.program.stacks)
        editor.create_block("receive", QPointF(600, 600))
        app.processEvents()
        assert len(editor.program.stacks) == count + 1
        assert editor.program.stacks[-1].event.mode == "receive"
    finally:
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()


def test_receive_dropdown_updates_when_broadcast_is_created_later():
    app = QApplication.instance() or QApplication([])
    project = Project.create(width=2, height=2, initially_saved=True)
    receiver = stack(0, mode="receive")
    project.active_track.sprite.program = program(receiver)
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(project)
    try:
        window.show()
        app.processEvents()
        editor = window.code_panel
        assert editor.items[receiver.event.id].input.findData("go") == -1
        window.editor_tabs.setCurrentWidget(window.variables_panel)
        window.variables_panel.add_name("broadcasts", "go")
        window.editor_tabs.setCurrentWidget(editor)
        app.processEvents()
        app.processEvents()
        selector = editor.items[receiver.event.id].input
        assert selector.findData("go") >= 0
        selector.setCurrentIndex(selector.findData("go"))
        selector.activated.emit(selector.currentIndex())
        app.processEvents()
        assert editor.program.stacks[0].event.broadcast == "go"
    finally:
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()
