import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication
from fivegraft.block_inputs import EventModeInput, OperandInput, ReferenceInput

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


def test_variables_set_change_tween_and_seek(tmp_path):
    project = Project.create(width=2, height=2)
    project.variables = ["score"]
    sprite = project.active_track.sprite
    sprite.program = program(stack(0, make_block("var", mode="set", variable="score", value=4),
                                   make_block("var", mode="change", variable="score", value=2),
                                   make_block("var", mode="tween", variable="score", value=14, ticks=8)))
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
        assert isinstance(tick_hat.mode_input, EventModeInput)
        assert tick_hat.mode_input.currentData() == "tick"
        assert editor.items[receiver.event.id].mode_input.currentData() == "receive"
        assert editor.palette_blocks["event"].label == "when"
        assert "receive" not in editor.palette_blocks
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
        editor.create_block("event", QPointF(600, 600))
        app.processEvents()
        assert len(editor.program.stacks) == count + 1
        mode = editor.items[editor.program.stacks[-1].event.id].mode_input
        mode.setCurrentIndex(mode.findData("receive"))
        mode.activated.emit(mode.currentIndex())
        app.processEvents()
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


def test_when_modes_preserve_inputs_nested_commands_undo_and_save(tmp_path):
    from copy import deepcopy
    from fivegraft.app import apply_app_font
    from fivegraft.block_style import LABELS

    app = QApplication.instance() or QApplication([])
    project = Project.create(width=2, height=2, initially_saved=True)
    project.broadcasts = ["go"]
    conditional = make_block("if", condition=True)
    conditional.bodies["body"] = [make_block("set_x", value=9)]
    receiver = stack(12, conditional)
    receiver.x, receiver.y = 300, 160
    sender = stack(0, make_block("broadcast", broadcast="go"))
    project.active_track.sprite.program = program(sender, receiver)
    commands = deepcopy(receiver.commands)
    original_font = app.font()
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(project)
    try:
        window.show()
        window.editor_tabs.setCurrentWidget(window.code_panel)
        app.processEvents()
        editor = window.code_panel

        def current_stack():
            return next(s for s in editor.program.stacks if s.id == receiver.id)

        def switch(mode):
            control = editor.items[receiver.event.id].mode_input
            assert [control.itemText(i) for i in range(control.count())] == ["tick", "broadcast"]
            before = len(window._sprite_undo)
            control.setCurrentIndex(control.findData(mode))
            control.activated.emit(control.currentIndex())
            app.processEvents()
            assert len(window._sprite_undo) == before + 1
            assert current_stack().event.mode == mode
            assert current_stack().commands == commands
            assert (current_stack().x, current_stack().y) == (300, 160)
            assert editor.selected_id == receiver.event.id

        numeric = editor.items[receiver.event.id].input
        numeric.setValue(34)
        numeric.editingFinished.emit()
        app.processEvents()
        switch("receive")
        selector = editor.items[receiver.event.id].input
        assert isinstance(selector, ReferenceInput)
        selector.setCurrentIndex(selector.findData("go"))
        selector.activated.emit(selector.currentIndex())
        app.processEvents()
        assert current_stack().event.broadcast == "go"
        assert current_stack().event.tick == 34
        assert project.evaluator().evaluate(0).sprites[project.active_track.sprite.id].x == 9

        for font in ("Roboto-Regular.ttf", "W95F.otf"):
            window.settings.font = font
            apply_app_font(app, font)
            window._apply_appearance(font_changed=True)
            app.processEvents()
            for mode in ("tick", "receive"):
                switch(mode)
                hat = editor.items[receiver.event.id]
                assert LABELS[hat.kind] == "when"
                assert hat.mode_input.graphicsProxyWidget().pos().x() > hat.label_rect.right()
                assert hat.input.graphicsProxyWidget().pos().x() > (
                    hat.mode_input.graphicsProxyWidget().pos().x() + hat.mode_input.width())
                assert hat.width > hat.input.graphicsProxyWidget().pos().x() + hat.input.width()
                assert current_stack().event.tick == 34
                assert current_stack().event.broadcast == "go"
                if mode == "tick":
                    assert isinstance(hat.input, OperandInput)
                    assert hat.input.value() == 34
                    assert project.evaluator().evaluate(0).sprites[project.active_track.sprite.id].x == 0
                    assert project.evaluator().evaluate(34).sprites[project.active_track.sprite.id].x == 9
                else:
                    assert isinstance(hat.input, ReferenceInput)
                    assert hat.input.currentData() == "go"
                window.undo()
                app.processEvents()
                assert current_stack().event.mode == ("receive" if mode == "tick" else "tick")
                assert current_stack().commands == commands
                window.redo()
                app.processEvents()
                assert current_stack().event.mode == mode
        path = tmp_path / "when.5graft"
        save_project(path, project)
        loaded = load_project(path)
        restored = next(s for s in loaded.active_track.sprite.program.stacks if s.id == receiver.id)
        assert restored == current_stack()
        assert restored.event.mode == "receive"
        assert loaded.evaluator().evaluate(0).sprites[loaded.active_track.sprite.id].x == 9
    finally:
        app.setFont(original_font)
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()
