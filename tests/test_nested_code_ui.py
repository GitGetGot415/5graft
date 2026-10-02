import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy

import pytest

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtWidgets import QApplication, QMenu
from PySide6.QtTest import QTest

from fivegraft.code import Block, locate_node, make_block, node_inputs
from fivegraft.block_registry import BLOCKS, PALETTE_KINDS, DROPDOWN_TYPES
from fivegraft.block_inputs import LiteralInput
from test_code_ui import window, flush, reset


@pytest.mark.parametrize("target_kind", ["statement", "reporter", "literal", "dropdown"])
def test_block_context_menus_are_above_overlapping_blocks(window, target_kind):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QContextMenuEvent
    from fivegraft.code import CodeStack, Program, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.block_rows import ReporterLabel, StatementLabel

    reset(window)
    editor = window.code_panel
    node = make_block("go_to", x=make_block("add", a=1, b=2), y=3)
    blocker = make_block("wait", ticks=30)
    stacks = [CodeStack(new_id(), 40, 40, commands=[node]),
              CodeStack(new_id(), 40, 40, commands=[blocker])]
    editor.commit(Program(stacks, [stack.id for stack in stacks]))
    flush()
    editor.items[blocker.id].setZValue(10000)
    types = {"statement": StatementLabel, "reporter": ReporterLabel,
             "literal": LiteralInput, "dropdown": ReferenceInput}
    control = editor.items[node.id].header.findChild(types[target_kind])
    observations = {}

    def inspect_popup():
        menus = [w for w in QApplication.allWidgets() if isinstance(w, QMenu) and w.isVisible()]
        try:
            if menus:
                menu = menus[0]
                point = menu.mapToGlobal(menu.actionGeometry(menu.actions()[0]).center())
                top = QApplication.widgetAt(point)
                observations["above_blocks"] = top is menu or menu.isAncestorOf(top) if top is not None else False
                observations["native"] = menu.graphicsProxyWidget() is None
        finally:
            for menu in menus:
                menu.close()

    point = control.rect().center()
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, control.mapToGlobal(point))
    QTimer.singleShot(20, inspect_popup)
    control.contextMenuEvent(event)
    assert observations == {"above_blocks": True, "native": True}


def test_block_selectors_and_literals_fit_their_contents(window):
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput, MathInput

    reset(window)
    editor = window.code_panel
    node = make_block("go_to", mode="tween", x=make_block("math", value=1))
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    header = editor.items[node.id].header
    for combo in header.findChildren(ReferenceInput) + header.findChildren(MathInput):
        widths = {}
        for index in range(combo.count()):
            combo.setCurrentIndex(index)
            widths[combo.currentText()] = combo.width()
        shortest, longest = min(widths, key=len), max(widths, key=len)
        if len(shortest) < len(longest):
            assert widths[shortest] < widths[longest]
    literal = next(w for w in header.findChildren(LiteralInput) if w.spec.name == "value")
    assert literal.width() < 40
    compact = literal.width()
    literal.setText("1234567")
    flush()
    assert literal.width() > compact
    assert literal.width() >= literal.fontMetrics().horizontalAdvance(literal.text()) + 12
    literal.setText("1")
    flush()
    assert literal.width() == compact


def test_seed_button_cancel_undo_redo_and_save(window, tmp_path):
    from unittest.mock import patch
    from fivegraft.project_io import load_project, save_project

    reset(window)
    editor = window.code_panel
    window.project.mark_saved()
    before = len(window._sprite_undo)
    assert window.project.random_seed == 0
    for result in ((99, False), (0, True)):
        with patch("fivegraft.nested_code_ui.QInputDialog.getInt", return_value=result):
            QTest.mouseClick(editor.seed_button, Qt.MouseButton.LeftButton)
        assert window.project.random_seed == 0 and not window.project.dirty
        assert len(window._sprite_undo) == before
    with patch("fivegraft.nested_code_ui.QInputDialog.getInt", return_value=(-12345, True)):
        QTest.mouseClick(editor.seed_button, Qt.MouseButton.LeftButton)
    flush()
    assert window.project.random_seed == -12345 and window.project.dirty
    assert editor.seed_label.text() == "Seed: -12345"
    assert len(window._sprite_undo) == before + 1
    window.undo()
    flush()
    assert window.project.random_seed == 0 and not window.project.dirty
    assert editor.seed_label.text() == "Seed: 0"
    window.redo()
    flush()
    assert window.project.random_seed == -12345
    path = tmp_path / "seed.5graft"
    save_project(path, window.project)
    assert load_project(path).random_seed == -12345


def test_graphics_dropdowns_numeric_socket_reset_undo_and_save(window, tmp_path):
    from PySide6.QtWidgets import QLabel
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.project_io import load_project, save_project

    reset(window)
    editor = window.code_panel
    sprite = window.project.active_track.sprite
    sprite.active_costume.drawing.set_pixel(0, 0, (100, 120, 140, 255))
    graphics = make_block("graphics", value=25)
    clear = make_block("graphics", mode="reset")
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[
        make_block("switch_costume", costume_id=sprite.active_costume_id), make_block("graphics", mode="show"),
        graphics, make_block("wait", ticks=1), clear])
    editor.commit(Program([stack], [stack.id]))
    flush()
    header = editor.items[graphics.id].header
    assert [w.text() for w in header.findChildren(QLabel)] == ["graphics", "effect to"]
    assert BLOCKS["graphics"].category == "Animation"
    assert "reset_graphics" not in BLOCKS
    assert "show" not in BLOCKS and "hide" not in BLOCKS
    assert "graphics" in editor.palette_blocks
    assert "reset_graphics" not in editor.palette_blocks
    assert any(node == graphics.id and spec.name == "value" and spec.type == "number"
               for node, spec, _ in editor.sockets)
    for name, choices, selection in (("mode", ["change", "set", "tween", "reset", "show", "hide"], "change"),
                                      ("effect", ["color", "fisheye", "whirl", "pixelate", "mosaic", "brightness", "opacity"], "opacity")):
        combo = next(c for c in editor.items[graphics.id].header.findChildren(ReferenceInput)
                     if c.input_name == name)
        assert [combo.itemText(i) for i in range(combo.count())] == choices
        before = len(window._sprite_undo)
        combo.setCurrentIndex(combo.findData(selection))
        combo.activated.emit(combo.currentIndex())
        flush()
        assert len(window._sprite_undo) == before + 1
        assert locate_node(editor.program, graphics.id)[3].inputs[name] == selection
        window.undo()
        flush()
        assert locate_node(editor.program, graphics.id)[3].inputs[name] != selection
        window.redo()
        flush()
    sprite = window.project.active_track.sprite
    assert window.project.state_at(sprite, 0).opacity_effect == 25
    assert window.project.state_at(sprite, 1).opacity_effect == 0
    window._hover_tick = 0
    assert window._sprite_display().pixel(0, 0) == (100, 120, 140, 191)
    window._hover_tick = None
    assert window._sprite_display().pixel(0, 0) == (100, 120, 140, 255)
    path = tmp_path / "graphics.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == editor.program.content()
    assert loaded.state_at(loaded.active_track.sprite, 0).opacity_effect == 25


def test_rotation_palette_and_workspace_modes(window):
    from PySide6.QtWidgets import QLabel
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.block_registry import palette_label

    reset(window)
    editor = window.code_panel
    assert palette_label("rotation") == "rotate"
    assert "rotation" in editor.palette_blocks
    node = make_block("rotation", value=-10)
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()

    def controls():
        header = editor.items[node.id].header
        labels = [label.text() for label in header.findChildren(QLabel)]
        mode = next(combo for combo in header.findChildren(ReferenceInput) if combo.input_name == "mode")
        return labels, mode

    labels, mode = controls()
    assert labels == ["rotation", "to"]
    assert [mode.itemText(i) for i in range(mode.count())] == ["set", "change", "tween"]
    mode.setCurrentIndex(mode.findData("change"))
    mode.activated.emit(mode.currentIndex())
    flush()
    assert controls()[0] == ["rotation", "by"]
    mode = controls()[1]
    mode.setCurrentIndex(mode.findData("tween"))
    mode.activated.emit(mode.currentIndex())
    flush()
    assert controls()[0] == ["rotation", "to", "ticks", "type", "easing"]
    assert locate_node(editor.program, node.id)[3].inputs["value"] == -10


@pytest.mark.parametrize("input_name", ["effect", "mode", "value"])
@pytest.mark.parametrize("queued_rebuild", [False, True])
def test_graphics_edit_keeps_active_controls_alive_during_nested_qt_events(window, input_name, queued_rebuild):
    from unittest.mock import patch
    from shiboken6 import isValid
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from PySide6.QtCore import QTimer

    reset(window)
    editor = window.code_panel
    node = make_block("graphics")
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    header = editor.items[node.id].header
    control = (header.findChild(LiteralInput) if input_name == "value" else
               next(widget for widget in header.findChildren(ReferenceInput) if widget.input_name == input_name))
    original_edited = window._sprite_edited
    observations = []

    def edit_with_events():
        # Animation evaluation pumps Qt events when a graphics edit changes
        # a long-running program. A queued refresh must not delete the
        # dropdown whose activation signal is still being handled.
        editor.sync()
        flush()
        observations.append(isValid(control))
        original_edited()

    changed = {"effect": "opacity", "mode": "change", "value": 64}[input_name]
    if input_name == "value":
        control.setText(str(changed))
    else:
        control.setCurrentIndex(control.findData(changed))
    if queued_rebuild:
        QTimer.singleShot(0, editor._rebuild_if_visible)
    with patch.object(window, "_sprite_edited", side_effect=edit_with_events):
        if input_name == "value":
            control.editingFinished.emit()
        else:
            control.activated.emit(control.currentIndex())
    assert observations == [True]
    flush()
    assert locate_node(editor.program, node.id)[3].inputs[input_name] == changed
    assert not editor._rebuilding and editor.isEnabled()
    assert editor._commit_depth == 0


def socket_point(editor, node_id, name):
    widget = next(w for n, s, w in editor.sockets if n == node_id and s.name == name)
    parent = widget
    while parent.graphicsProxyWidget() is None:
        parent = parent.parentWidget()
    point = QPoint(8, widget.height() // 2) if not isinstance(widget, LiteralInput) and widget is not parent else widget.rect().center()
    return parent.graphicsProxyWidget().mapToScene(QPointF(widget.mapTo(parent, point)))


@pytest.mark.parametrize("mode", ["if", "repeat", "repeat_until", "forever"])
def test_c_block_palette_modes_body_undo_and_execution(window, tmp_path, mode):
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import CBlockInput
    from fivegraft.project_io import load_project, save_project

    reset(window)
    editor = window.code_panel
    assert editor.palette_blocks["if"].label == "c-block"
    assert editor.palette_blocks["if"].accessibleName() == "c-block palette block"
    assert not {"repeat", "repeat_until", "forever", "if_else"} & editor.palette_blocks.keys()
    condition = make_block("compare", value_0=make_block("get", property="x position"),
                           operator_0=">", value_1=2)
    node = make_block("if", condition=condition)
    child = make_block("change_x", value=1)
    node.bodies["body"] = [child]
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[node, make_block("set_y", value=9)])
    editor.commit(Program([stack], [stack.id]))
    flush()
    before = editor.program.content()
    control = editor.items[node.id].header.findChild(CBlockInput)
    assert [control.itemText(i) for i in range(control.count())] == ["if", "loop", "loop until", "forever"]
    assert control.currentData() == "if"
    history = len(window._sprite_undo)
    control.setCurrentIndex(control.findData(mode))
    control.activated.emit(control.currentIndex())
    flush()
    assert len(window._sprite_undo) == history + (mode != "if")
    if mode != "if":
        after = editor.program.content()
        window.undo()
        flush()
        assert editor.program.content() == before
        window.redo()
        flush()
        assert editor.program.content() == after
    if mode == "repeat":
        editor.edit_input(node.id, "count", 3)
        flush()
    current = locate_node(editor.program, node.id)[3]
    assert current.kind == mode
    assert [command.id for command in current.bodies["body"]] == [child.id]
    names = {spec.name for owner, spec, _ in editor.sockets if owner == node.id and spec.type not in DROPDOWN_TYPES}
    assert names == ({"condition"} if mode in ("if", "repeat_until") else {"count"} if mode == "repeat" else set())
    assert hasattr(editor.items[node.id], "branch_button") == (mode == "if")
    state = window.project.state_at(window.project.active_track.sprite, 5)
    assert (state.x, state.y) == ((0, 9) if mode == "if" else (6, 0) if mode == "forever" else (3, 9))
    path = tmp_path / "c-block.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == editor.program.content()
    assert loaded.state_at(loaded.active_track.sprite, 5) == state


def test_c_block_switch_detaches_extra_if_branches_and_preserves_shared_condition(window):
    from fivegraft.code import Program, CodeStack, new_id, add_conditional_branch
    from fivegraft.block_inputs import CBlockInput

    reset(window)
    editor = window.code_panel
    node = make_block("if", condition=make_block("not", value=False))
    main = make_block("wait")
    node.bodies["body"] = [main]
    add_conditional_branch(node)
    add_conditional_branch(node)
    extra_condition = make_block("not", value=True)
    node.inputs["condition_1"] = extra_condition
    extra = [make_block("wait", ticks=2), make_block("wait", ticks=3)]
    final = make_block("wait", ticks=4)
    node.bodies["else_if_1"] = extra
    node.bodies["else"] = [final]
    stack = CodeStack(new_id(), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    before = editor.program.content()
    control = editor.items[node.id].header.findChild(CBlockInput)
    control.setCurrentIndex(control.findData("repeat_until"))
    control.activated.emit(control.currentIndex())
    flush()
    current = locate_node(editor.program, node.id)[3]
    assert current.inputs == {"condition": node.inputs["condition"]}
    assert current.bodies == {"body": [main]}
    detached = editor.program.stacks[1:]
    assert all(s.event is None for s in detached)
    assert [s.commands for s in detached] == [[extra_condition], extra, [final]]
    window.project.validate()
    window.undo()
    flush()
    assert editor.program.content() == before


def test_c_block_switch_to_forever_detaches_count_reporter(window):
    from fivegraft.code import Program, CodeStack, new_id

    reset(window)
    editor = window.code_panel
    count = make_block("add", a=2, b=3)
    node = make_block("repeat", count=count)
    child = make_block("wait")
    node.bodies["body"] = [child]
    stack = CodeStack(new_id(), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    editor.edit_c_block(node.id, "forever")
    flush()
    current = locate_node(editor.program, node.id)[3]
    assert current.inputs == {} and current.bodies == {"body": [child]}
    assert editor.program.stacks[1].event is None
    assert editor.program.stacks[1].commands == [count]
    window.project.validate()


def test_nested_bodies_reporter_drops_replacement_and_atomic_undo(window):
    reset(window)
    e = window.code_panel
    e.create_block("event", QPointF(40, 40))
    flush()
    e.create_block("repeat", QPointF(40, 88))
    flush()
    repeat = e.program.stacks[0].commands[0]
    target = next(t[2] for t in e.targets if t[0] == (repeat.id, "body") and t[1] == 0)
    e.create_block("set_x", target)
    flush()
    repeat = e.program.stacks[0].commands[0]
    motion = repeat.bodies["body"][0]
    history = len(window._sprite_undo)
    e.create_block("add", socket_point(e, motion.id, "value"))
    flush()
    expression = node_inputs(locate_node(e.program, motion.id)[3])["value"]
    assert isinstance(expression, Block) and expression.kind == "add"
    assert len(window._sprite_undo) == history + 1
    e.create_block("get", socket_point(e, expression.id, "a"))
    flush()
    expr = node_inputs(locate_node(e.program, motion.id)[3])["value"]
    assert expr.inputs["a"].kind == "get"
    before = e.program.content()
    e.create_block("get", socket_point(e, motion.id, "value"))
    flush()
    assert any(s.event is None and s.commands[0].id == expr.id for s in e.program.stacks)
    window.undo()
    flush()
    assert e.program.content() == before
    window.redo()
    flush()
    window.project.validate()


def test_nested_drag_cancel_detach_and_no_self_nesting(window):
    reset(window)
    e = window.code_panel
    e.create_block("event", QPointF(40, 40))
    flush()
    e.create_block("if_else", QPointF(40, 88))
    flush()
    branch = e.program.stacks[0].commands[0]
    target = next(t[2] for t in e.targets if t[0] == (branch.id, "else") and t[1] == 0)
    e.create_block("graphics", target)
    flush()
    branch = e.program.stacks[0].commands[0]
    child = branch.bodies["else"][0]
    before = e.program.content()
    origin = e.items[branch.id].pos()
    e.begin_move(branch.id, origin)
    e.preview_move(origin + QPointF(100, 100))
    assert branch.id in e.drag["positions"] and child.id in e.drag["positions"]
    assert e.snap_target(target, excluded=e.drag["positions"]) is None
    e.cancel_move()
    assert before == e.program.content()
    origin = e.items[child.id].pos()
    e.begin_move(child.id, origin)
    e.finish_move(QPointF(700, 400))
    flush()
    assert not e.program.stacks[0].commands[0].bodies["else"]
    assert e.program.stacks[1].commands[0].id == child.id
    window.undo()
    flush()
    assert e.program.content() == before


def test_high_zoom_reporter_drag_preserves_camera(window):
    reset(window)
    e = window.code_panel
    e.create_block("add", QPointF(300, 300))
    flush()
    node = e.program.stacks[0].commands[0]
    item = e.items[node.id]
    e.view.set_zoom(4)
    e.view._center_with_space(item.sceneBoundingRect().center())
    flush()
    viewport = e.view.viewport()
    before = e.view.mapToScene(viewport.rect().center())
    origin = QPointF(item.pos())
    e.begin_reporter_move(node.id, origin, item.header)
    for point in (QPoint(3, viewport.height() // 2), QPoint(viewport.width() - 3, viewport.height() // 2)):
        e.preview_move(e.view.mapToScene(point), viewport.mapToGlobal(point))
        flush()
        assert e.view.mapToScene(viewport.rect().center()) == before
    destination = e.view.mapToScene(QPoint(viewport.width() // 2, 20))
    e.finish_move(destination)
    flush()
    assert e.view.mapToScene(viewport.rect().center()) == before
    assert e.items[node.id].pos() == QPointF(*e.workspace_position(destination))


@pytest.mark.parametrize("zoom", [.5, 1, 4])
@pytest.mark.parametrize("nested", [False, True])
def test_operator_mouse_drop_preserves_grab_offset(window, zoom, nested):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from fivegraft.block_rows import ReporterLabel
    reset(window)
    e = window.code_panel
    e.create_block("set_x" if nested else "add", QPointF(300, 300))
    flush()
    owner = e.program.stacks[0].commands[0]
    if nested:
        e.insert_reporter(owner.id, "value", "add")
        flush()
        node = node_inputs(locate_node(e.program, owner.id)[3])["value"]
    else:
        node = owner
    label = next(w for w in e.items[owner.id].header.findChildren(ReporterLabel) if w.node.id == node.id)
    view = e.view
    view.set_zoom(zoom)
    header = e.items[owner.id].header
    grip = header.graphicsProxyWidget().mapToScene(QPointF(label.mapTo(header, label.rect().center())))
    view._center_with_space(grip + QPointF(0, 20))
    flush()
    viewport = view.viewport()
    start = view.mapFromScene(grip)
    end = start + QPoint(64, 112)
    before = e.program.content()
    history = len(window._sprite_undo)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    assert e.drag["reporter"] == node.id
    assert (e.drag["press"] - view.mapToScene(start)).manhattanLength() < 1 / zoom
    assert e.drag["press"] != e.drag["origin"]
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)
    expected = QPointF(*e.workspace_position(e.drag["position"]))
    if nested:
        assert label.parentWidget().graphicsEffect().opacity() == 0
        assert e.items[owner.id].opacity() == 1
    else:
        assert e.items[node.id].opacity() == 0
    assert e.drag["preview"].opacity() == 1
    assert not viewport.grab().isNull()
    assert e.program.content() == before
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    flush()
    assert e.items[node.id].pos() == expected
    assert e.items[node.id].opacity() == 1
    assert len(window._sprite_undo) == history + 1
    if nested:
        assert node_inputs(locate_node(e.program, owner.id)[3])["value"] == 0
    after = e.program.content()
    window.undo()
    flush()
    assert e.program.content() == before
    window.redo()
    flush()
    assert e.program.content() == after


@pytest.mark.parametrize("nested", [False, True])
def test_operator_cancel_restores_hidden_original_without_relayout(window, nested):
    from fivegraft.block_rows import InputRow
    reset(window)
    e = window.code_panel
    e.create_block("set_x" if nested else "add", QPointF(300, 300))
    flush()
    owner = e.program.stacks[0].commands[0]
    if nested:
        e.insert_reporter(owner.id, "value", "add")
        flush()
        node = node_inputs(locate_node(e.program, owner.id)[3])["value"]
        widget = e.items[owner.id].header.findChild(InputRow)
    else:
        node = owner
        widget = e.items[owner.id].header
    before = e.program.content()
    geometry = widget.geometry()
    e.begin_reporter_move(node.id, QPointF(320, 315), widget)
    e.preview_move(QPointF(500, 500))
    assert widget.geometry() == geometry
    e.cancel_move()
    assert e.drag is None
    assert widget.graphicsEffect() is None
    assert e.items[owner.id].opacity() == 1
    assert e.program.content() == before
    assert widget.geometry() == geometry


def test_operator_drop_targets_pointer_socket_independently_of_free_position(window):
    reset(window)
    e = window.code_panel
    e.create_block("add", QPointF(40, 40))
    flush()
    operator = e.program.stacks[0].commands[0]
    e.create_block("set_x", QPointF(400, 200))
    flush()
    motion = e.program.stacks[1].commands[0]
    e.drop_reporter(operator.id, socket_point(e, motion.id, "value"), position=QPointF(700, 600))
    flush()
    assert len(e.program.stacks) == 1
    assert node_inputs(locate_node(e.program, motion.id)[3])["value"].id == operator.id


@pytest.mark.parametrize("under_pointer", [False, True])
def test_zoomed_operator_drop_uses_visible_socket_not_phantom_coordinates(window, under_pointer):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from fivegraft.block_rows import ReporterLabel
    reset(window)
    e = window.code_panel
    e.create_block("add", QPointF(300, 300))
    flush()
    operator = e.program.stacks[0].commands[0]
    e.create_block("set_x", QPointF(600, 200))
    flush()
    target = e.program.stacks[1]
    motion = target.commands[0]
    view = e.view
    view.set_zoom(4)
    header = e.items[operator.id].header
    label = header.findChild(ReporterLabel)
    grip = header.graphicsProxyWidget().mapToScene(QPointF(label.mapTo(header, label.rect().center())))
    view._center_with_space(grip + QPointF(0, 20))
    flush()
    viewport = view.viewport()
    start = view.mapFromScene(grip)
    end = start + QPoint(64, 112)
    release = view.mapToScene(end)
    # The old global-coordinate path misread this release by 225 scene units
    # on each axis. Put a real socket there to reproduce the remote attachment.
    target_center = release if under_pointer else release - QPointF(225, 225)
    offset = target_center - socket_point(e, motion.id, "value")
    target.x += round(offset.x())
    target.y += round(offset.y())
    e.rebuild()
    flush()
    assert (socket_point(e, motion.id, "value") - target_center).manhattanLength() < 2
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)
    expected = QPointF(*e.workspace_position(e.drag["position"]))
    assert (e.insertion is not None) == under_pointer
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    flush()
    value = node_inputs(locate_node(e.program, motion.id)[3])["value"]
    if under_pointer:
        assert isinstance(value, Block) and value.id == operator.id
    else:
        assert value == 0
        assert e.items[operator.id].pos() == expected


@pytest.mark.parametrize("zoom", [.5, 1, 4])
def test_socket_snap_margin_stays_in_screen_pixels(window, zoom):
    reset(window)
    e = window.code_panel
    e.create_block("set_x", QPointF(300, 300))
    flush()
    node = e.program.stacks[0].commands[0]
    e.view.set_zoom(zoom)
    control = e.items[node.id].input
    rect = control.graphicsProxyWidget().mapRectToScene(control.rect())
    assert e.socket_target(QPointF(rect.right() + 7 / zoom, rect.center().y()), "number") is not None
    assert e.socket_target(QPointF(rect.right() + 10 / zoom, rect.center().y()), "number") is None


def test_ctrl_drag_nested_control_keeps_children_but_leaves_following_siblings(window):
    reset(window)
    e = window.code_panel
    e.create_block("event", QPointF(40, 40))
    flush()
    e.create_block("repeat", QPointF(40, 88))
    flush()
    outer = e.program.stacks[0].commands[0]
    target = next(t[2] for t in e.targets if t[:2] == ((outer.id, "body"), 0))
    e.create_block("repeat", target)
    flush()
    inner = locate_node(e.program, outer.id)[3].bodies["body"][0]
    target = next(t[2] for t in e.targets if t[:2] == ((inner.id, "body"), 0))
    e.create_block("graphics", target)
    flush()
    child = locate_node(e.program, inner.id)[3].bodies["body"][0]
    target = next(t[2] for t in e.targets if t[:2] == ((outer.id, "body"), 1))
    e.create_block("graphics", target)
    flush()
    sibling = locate_node(e.program, outer.id)[3].bodies["body"][1]
    item = e.items[inner.id]
    viewport = e.view.viewport()
    point = e.view.mapFromScene(item.mapToScene(QPointF(3, item.header_height / 2)))
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, pos=point)
    assert e.drag["single"]
    assert set(e.drag["positions"]) == {inner.id, child.id}
    e.cancel_move()
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=point)
    origin = e.items[inner.id].pos()
    e.begin_move(inner.id, origin, single=True)
    e.finish_move(origin + QPointF(400, 120))
    flush()
    assert [n.id for n in locate_node(e.program, outer.id)[3].bodies["body"]] == [sibling.id]
    assert e.program.stacks[1].commands[0].id == inner.id
    assert e.program.stacks[1].commands[0].bodies["body"][0].id == child.id
    window.project.validate()


def test_literal_keyboard_commit_cancel_and_boolean_socket_types(window):
    reset(window)
    e = window.code_panel
    e.create_block("go_to", QPointF(40, 40))
    flush()
    node = e.program.stacks[0].commands[0]
    control = next(w for n, s, w in e.sockets if n == node.id and s.name == "x")
    assert isinstance(control, LiteralInput)
    control.setFocus()
    control.selectAll()
    QTest.keyClicks(control, "12.5")
    QTest.keyClick(control, Qt.Key.Key_Escape)
    flush()
    assert node.inputs["x"] == 0
    control.setFocus()
    control.selectAll()
    QTest.keyClicks(control, "12.5")
    QTest.keyClick(control, Qt.Key.Key_Return)
    flush()
    assert e.program.stacks[0].commands[0].inputs["x"] == 12.5
    e.create_block("if", QPointF(400, 400))
    flush()
    branch = e.program.stacks[-1].commands[0]
    point = socket_point(e, branch.id, "condition")
    assert e.socket_target(point, "number") is None
    assert e.socket_target(point, "boolean") is not None


def test_every_palette_block_is_accessible_and_creates_valid_code(window):
    reset(window)
    e = window.code_panel
    flush()
    for i, kind in enumerate(PALETTE_KINDS):
        e.create_block(kind, QPointF(600 + i * 1000, 500))
        flush()
        assert e.palette_blocks[kind].accessibleName()
        window.project.validate()
    assert set(PALETTE_KINDS) == set(e.palette_blocks)
    assert {"add", "compare", "logic", "go_to", "math", "get"} <= set(e.palette_blocks)
    assert not {"subtract", "multiply", "divide", "power", "equals", "greater",
                "greater_equal", "less_equal", "not_equals", "or",
                "set_x", "set_y", "change_x", "change_y",
                "repeat_until", "forever", "wait_until", "mod", "random",
                "x_position", "y_position", "costume_name"} & set(e.palette_blocks)
    assert "if" in e.palette_blocks and "if_else" not in e.palette_blocks


def test_palette_scrolls_through_all_categories_and_category_clicks_jump(window):
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QFrame
    from fivegraft.block_registry import CATEGORIES

    e = window.code_panel
    scrollbar = e.palette_scroll.verticalScrollBar()
    assert scrollbar.maximum() > 0
    assert len(e.palette_dividers) == len(CATEGORIES) - 1
    assert all(divider.frameShape() == QFrame.Shape.HLine for divider in e.palette_dividers)
    assert all(not block.isHidden() for block in e.palette_blocks.values())
    before = window.project._content()
    for index, name in enumerate(CATEGORIES):
        item = e.categories.item(index)
        point = e.categories.visualItemRect(item).center()
        QTest.mouseClick(e.categories.viewport(), Qt.MouseButton.LeftButton, pos=point)
        flush()
        header = e.palette_headers[name]
        top = header.mapTo(e.palette_scroll.viewport(), QPoint()).y()
        assert top == 0
        assert e.categories.currentRow() == index
        assert all(not block.isHidden() for block in e.palette_blocks.values())
    last_header = e.palette_headers[CATEGORIES[-1]]
    window.resize(window.width(), window.height() + 250)
    flush()
    e.set_category(len(CATEGORIES) - 1)
    flush()
    assert last_header.mapTo(e.palette_scroll.viewport(), QPoint()).y() == 0
    assert e.palette_end_space.height() > 0
    scrollbar.setValue(e.palette_headers["Sound"].y() + 10)
    flush()
    assert e.categories.currentRow() == 1
    # Clicking the already highlighted category must jump back to its heading.
    QTest.mouseClick(e.categories.viewport(), Qt.MouseButton.LeftButton,
                    pos=e.categories.visualItemRect(e.categories.item(1)).center())
    flush()
    assert scrollbar.value() == e.palette_headers["Sound"].y()
    scrollbar.setValue(0)
    flush()
    assert e.categories.currentRow() == 0
    viewport = e.palette_scroll.viewport()
    point = QPoint(60, 60)
    wheel = QWheelEvent(QPointF(point), QPointF(viewport.mapToGlobal(point)),
                        QPoint(), QPoint(0, -1200), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(viewport, wheel)
    flush()
    assert scrollbar.value() > e.palette_headers["Sound"].y()
    assert e.categories.currentRow() > 0
    assert window.project._content() == before


def test_simplified_categories_and_control_timeline_hat(window):
    from PySide6.QtWidgets import QPushButton
    from fivegraft.block_style import BLOCK_HEIGHT, LABELS, category
    reset(window)
    e = window.code_panel
    window.settings.block_tray = "Compact"
    e.refresh_block_tray()
    assert [e.categories.item(i).text() for i in range(e.categories.count())] == [
        "Animation", "Sound", "Control", "Booleans", "Reporters", "Arrays", "Variables", "Temporary", "Custom"]
    assert not hasattr(window.settings, "block_colors")
    assert all(definition.category == ("Booleans" if definition.result == "boolean" else "Reporters")
               for definition in BLOCKS.values() if definition.result and definition.category not in ("Variables", "Temporary", "Arrays", "Custom"))
    assert e.palette_blocks["compare"].accessibleName() == "compare palette block"
    assert e.palette_blocks["logic"].accessibleName() == "logic palette block"
    assert e.palette_blocks["switch_costume"].label == "costume"
    assert e.palette_blocks["add"].accessibleName() == "calculate palette block"
    assert e.palette_blocks["get"].accessibleName() == "get palette block"
    assert e.palette_blocks["switch_costume"].accessibleName() == "costume palette block"
    assert window.editor_tabs.tabText(window.editor_tabs.indexOf(e)) == "Code"
    assert window.editor_tabs.tabText(window.editor_tabs.indexOf(window.editor_panel)) == "Costumes"
    assert {"get_var", "var", "broadcast", "event"} <= set(e.palette_blocks)
    assert "receive" not in e.palette_blocks
    assert category("broadcast") == "Control"
    assert not any("Variables" in button.text() for button in e.findChildren(QPushButton))
    assert not hasattr(e, "inspector")
    e.categories.setCurrentRow(2)
    assert not e.palette_blocks["event"].isHidden()
    assert category("event") == "Control"
    c_block, preview, wait = (e.palette_blocks[kind] for kind in ("if", "event", "wait"))
    assert c_block.label == "c-block"
    assert c_block.block_height == BLOCK_HEIGHT
    assert c_block.outline.contains(QPointF(c_block.block_width / 2, c_block.block_height / 2))
    assert preview.label == "when"
    assert not preview.hat and preview.block_height == wait.block_height
    assert c_block.y() == preview.y() == wait.y()
    assert preview.geometry().right() < wait.x() < wait.geometry().right() < c_block.x()
    e.create_block("event", QPointF(40, 40))
    flush()
    hat = e.items[e.program.stacks[0].event.id]
    assert LABELS["event"] == "when"
    assert hat.hat and hat.height > preview.block_height
    assert hat.input is not None and not hasattr(hat, "suffix")
    assert hat.brush().color().name().upper() == window.theme.block_colors["Control"]
    assert not e.grab().isNull()


def test_wait_dropdown_changes_socket_and_saves_with_undo(window, tmp_path):
    from fivegraft.code import CodeStack, EventHat, Program, new_id
    from fivegraft.block_inputs import WaitModeInput
    from fivegraft.project_io import load_project, save_project

    reset(window)
    e = window.code_panel
    wait = Block(new_id(), "wait", {"ticks": 2})
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[wait])
    e.commit(Program([stack], [stack.id]))
    flush()
    item = e.items[wait.id]
    assert item.mode_input.currentText() == "ticks"
    assert item.mode_input.graphicsProxyWidget().pos().x() < item.input.graphicsProxyWidget().pos().x()
    assert [spec.name for owner, spec, _ in e.sockets if owner == wait.id and spec.type not in DROPDOWN_TYPES] == ["ticks"]

    mode = item.mode_input
    mode.setCurrentIndex(mode.findData("wait_until"))
    mode.activated.emit(mode.currentIndex())
    flush()
    node = locate_node(e.program, wait.id)[3]
    assert node.kind == "wait_until" and node.inputs == {"condition": False}
    header = e.items[wait.id].header
    mode = header.findChild(WaitModeInput)
    boolean_input = next(w for w in header.findChildren(LiteralInput) if w.spec.name == "condition")
    assert mode.currentText() == "until"
    assert boolean_input.x() > mode.x()
    assert [spec.name for owner, spec, _ in e.sockets if owner == wait.id and spec.type not in DROPDOWN_TYPES] == ["condition"]
    assert not any(w.spec.name == "ticks" for w in header.findChildren(LiteralInput))

    path = tmp_path / "wait-mode.5graft"
    save_project(path, window.project)
    assert locate_node(load_project(path).active_track.sprite.program, wait.id)[3].kind == "wait_until"
    window.undo()
    flush()
    assert locate_node(e.program, wait.id)[3].inputs["ticks"] == 2
    window.redo()
    flush()
    assert locate_node(e.program, wait.id)[3].kind == "wait_until"

    mode = e.items[wait.id].header.findChild(WaitModeInput)
    mode.setCurrentIndex(mode.findData("wait"))
    mode.activated.emit(mode.currentIndex())
    flush()
    assert locate_node(e.program, wait.id)[3].inputs["ticks"] == 30
    assert e.items[wait.id].mode_input.currentText() == "ticks"


def test_wait_with_nested_reporter_keeps_dropdown_and_detaches_reporter(window):
    from fivegraft.code import CodeStack, EventHat, Program, new_id
    from fivegraft.block_inputs import WaitModeInput
    from fivegraft.block_rows import InputRow

    reset(window)
    e = window.code_panel
    reporter = make_block("math", value=3)
    wait = Block(new_id(), "wait", {"ticks": reporter})
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[wait])
    e.commit(Program([stack], [stack.id]))
    flush()
    header = e.items[wait.id].header
    mode = header.findChild(WaitModeInput)
    assert mode.currentText() == "ticks"
    assert mode.x() < next(row for row in header.findChildren(InputRow) if row.reporter).x()
    mode.setCurrentIndex(mode.findData("wait_until"))
    mode.activated.emit(mode.currentIndex())
    flush()
    assert locate_node(e.program, wait.id)[3].kind == "wait_until"
    assert locate_node(e.program, reporter.id) is not None
    assert len(e.program.stacks) == 2


def test_math_always_keeps_one_input_preserves_reporter_and_undo(window, tmp_path):
    from fivegraft.block_registry import MATH_FUNCTIONS
    from fivegraft.block_inputs import MathInput
    from fivegraft.project_io import load_project, save_project
    reset(window)
    e = window.code_panel
    e.create_block("math", QPointF(80, 80))
    flush()
    node_id = e.program.stacks[0].commands[0].id
    first = make_block("add", a=2, b=3)
    e.edit_input(node_id, "value", first)
    flush()

    def choose(function):
        control = e.items[node_id].header.findChild(MathInput)
        index = control.findData(function)
        control.setCurrentIndex(index)
        control.activated.emit(index)
        flush()

    control = e.items[node_id].header.findChild(MathInput)
    assert tuple(control.itemData(i) for i in range(control.count())) == MATH_FUNCTIONS
    for function in MATH_FUNCTIONS:
        before = e.program.content()
        choose(function)
        node = locate_node(e.program, node_id)[3]
        assert node.kind == "math" and node.inputs["function"] == function
        assert node.inputs["value"].id == first.id and set(node.inputs) == {"function", "value"}
        assert [spec.name for owner, spec, _ in e.sockets if owner == node_id and spec.type not in DROPDOWN_TYPES] == ["value"]
    after = e.program.content()
    window.undo()
    flush()
    assert e.program.content() == before
    window.redo()
    flush()
    assert e.program.content() == after
    path = tmp_path / "math.5graft"
    save_project(path, window.project)
    assert load_project(path).active_track.sprite.program.content() == after


def test_custom_block_colors_refresh_palette_workspace_and_nested_reporters(window):
    from PySide6.QtGui import QColor
    from fivegraft.block_rows import InputRow
    reset(window)
    e = window.code_panel
    e.create_block("set_x", QPointF(40, 40))
    flush()
    motion = e.program.stacks[0].commands[0]
    e.create_block("add", socket_point(e, motion.id, "value"))
    flush()
    items = dict(e.items)
    window.project.mark_saved()
    for primary, secondary in (("#654321", "#AB3456"), ("#55CC66", "#889922")):
        window.settings.appearance = "Custom"
        window.settings.custom_primary, window.settings.custom_secondary = primary, secondary
        window.settings.custom_block_colors["Animation"]["source"] = "secondary"
        window.settings.custom_block_colors["Sound"]["source"] = "primary"
        window.settings.custom_block_colors["Control"]["source"] = "primary"
        window.settings.custom_block_colors["Booleans"] = {"source": "custom", "color": "#227788"}
        window.settings.custom_block_colors["Reporters"] = {"source": "custom", "color": "#338844"}
        colors = {"Animation": secondary, "Sound": primary, "Control": primary,
                  "Booleans": "#227788", "Reporters": "#338844"}
        window._apply_appearance()
        flush()
        from fivegraft.block_registry import CATEGORIES
        for category_name, kind in zip(colors, ("go_to", "sound", "if", "logic", "add")):
            expected = QColor(colors[category_name])
            assert e.categories.item(CATEGORIES.index(category_name)).foreground().color() == expected
            block = e.palette_blocks[kind]
            point = QPoint(12, 16) if category_name == "Booleans" else QPoint(8, 10)
            assert block.grab().toImage().pixelColor(point) == expected
        e.view.viewport().grab()
        assert e.items[motion.id].brush().color() == QColor(colors["Animation"])
        row = e.items[motion.id].header.findChild(InputRow)
        assert row.grab().toImage().pixelColor(3, row.height() // 2) == QColor(colors["Reporters"])
        assert e.items == items
        assert not window.project.dirty


def test_if_plus_adds_ordered_branches_and_preserves_code_undo_save(window, tmp_path):
    from fivegraft.code import block_body_names
    from fivegraft.project_io import load_project, save_project
    reset(window)
    e = window.code_panel
    e.create_block("if", QPointF(40, 40))
    flush()
    node_id = e.program.stacks[0].commands[0].id

    def add_branch():
        button = e.items[node_id].branch_button
        viewport = e.view.viewport()
        origin = viewport.mapFromGlobal(button.mapToGlobal(button.rect().center()))
        before = e.program.content()
        history = len(window._sprite_undo)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=origin)
        flush()
        assert e.drag is None
        assert len(window._sprite_undo) == history + 1
        after = e.program.content()
        window.undo()
        flush()
        assert e.program.content() == before
        window.redo()
        flush()
        assert e.program.content() == after

    add_branch()
    node = locate_node(e.program, node_id)[3]
    assert block_body_names(node) == ("body", "else")
    # The existing final else retains its commands as more branches are added.
    target = next(t[2] for t in e.targets if t[0] == (node_id, "else") and t[1] == 0)
    e.create_block("graphics", target)
    flush()
    final_else = deepcopy(locate_node(e.program, node_id)[3].bodies["else"])
    add_branch()
    add_branch()
    node = locate_node(e.program, node_id)[3]
    assert block_body_names(node) == ("body", "else_if_1", "else_if_2", "else")
    assert node.bodies["else"] == final_else
    assert all(any(t[0] == (node_id, name) for t in e.targets) for name in block_body_names(node))
    e.create_block("compare", socket_point(e, node_id, "condition_2"))
    flush()
    reporter = locate_node(e.program, node_id)[3].inputs["condition_2"]
    assert reporter.kind == "compare"
    e.delete_node(reporter.id)
    flush()
    assert locate_node(e.program, node_id)[3].inputs["condition_2"] is False
    window.undo()
    flush()
    path = tmp_path / "branches.5graft"
    save_project(path, window.project)
    assert load_project(path).active_track.sprite.program.content() == e.program.content()


@pytest.mark.parametrize("kind", ["if", "if_else"])
def test_if_minus_preserves_blocks_and_undoes_each_reduction(window, tmp_path, kind):
    from fivegraft.code import Program, CodeStack, new_id, add_conditional_branch, block_body_names
    from fivegraft.project_io import load_project, save_project
    reset(window)
    e = window.code_panel
    branch = make_block(kind, condition=True)
    while len(block_body_names(branch)) < 4:
        add_conditional_branch(branch)
    expression = make_block("compare", value_0=make_block("add", a=1, b=2), value_1=4, operator_0='<')
    branch.inputs["condition_2"] = expression
    loop = make_block("repeat", count=2)
    loop.bodies["body"] = [make_block("change_x", value=5)]
    branch.bodies["else_if_2"] = [loop, make_block("wait", ticks=3)]
    branch.bodies["else_if_1"] = [make_block("graphics", mode="show")]
    branch.bodies["else"] = [make_block("graphics", mode="hide")]
    stack = CodeStack(new_id(), 40, 40, commands=[branch])
    e.commit(Program([stack], [stack.id]))
    flush()
    ids = {node.id for node in e.program.nodes()}
    final_else = deepcopy(branch.bodies["else"])

    for expected in (("body", "else_if_1", "else"), ("body", "else"), ("body",)):
        button = e.items[branch.id].remove_branch_button
        assert button.isEnabled()
        before = e.program.content()
        history = len(window._sprite_undo)
        viewport = e.view.viewport()
        point = viewport.mapFromGlobal(button.mapToGlobal(button.rect().center()))
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
        flush()
        assert e.drag is None
        reduced = locate_node(e.program, branch.id)[3]
        assert block_body_names(reduced) == expected
        assert {node.id for node in e.program.nodes()} == ids
        assert len(window._sprite_undo) == history + 1
        assert any(s.event is None and s.commands[0].id == expression.id for s in e.program.stacks)
        assert any(s.event is None and [c.id for c in s.commands] == [loop.id, branch.bodies["else_if_2"][1].id]
                   for s in e.program.stacks)
        if "else" in expected:
            assert reduced.bodies["else"] == final_else
        window.project.validate()
        after = e.program.content()
        window.undo()
        flush()
        assert e.program.content() == before
        window.redo()
        flush()
        assert e.program.content() == after

    assert locate_node(e.program, branch.id)[3].kind == "if"
    assert not e.items[branch.id].remove_branch_button.isEnabled()
    before = e.program.content()
    history = len(window._sprite_undo)
    e.remove_else_branch(branch.id)
    assert e.program.content() == before and len(window._sprite_undo) == history
    e.add_else_branch(branch.id)
    flush()
    assert e.items[branch.id].remove_branch_button.isEnabled()
    assert block_body_names(locate_node(e.program, branch.id)[3]) == ("body", "else")
    path = tmp_path / "reduced.5graft"
    save_project(path, window.project)
    assert load_project(path).active_track.sprite.program.content() == e.program.content()


@pytest.mark.parametrize("kind", ["compare", "logic", "add"])
@pytest.mark.parametrize("nesting", ["detached", "condition", "condition_1"])
def test_chain_controls_sockets_detachment_undo_save(window, tmp_path, kind, nesting):
    from fivegraft.code import Program, CodeStack, new_id, add_conditional_branch, block_input_specs
    from fivegraft.block_inputs import ReferenceInput, OperatorInput
    from fivegraft.block_registry import INPUT_CHOICES, CALCULATE_KINDS, CALCULATE_OPERATORS
    from fivegraft.block_rows import ReporterLabel
    from fivegraft.project_io import save_project, load_project
    reset(window)
    e = window.code_panel
    chain = make_block(kind)
    owner = chain
    if nesting != "detached":
        owner = make_block("if")
        if nesting == "condition_1":
            add_conditional_branch(owner)
            add_conditional_branch(owner)
        owner.inputs[nesting] = make_block("compare", value_0=chain) if kind == "add" else chain
    stack = CodeStack(new_id(), 40, 40, commands=[owner])
    e.commit(Program([stack], [stack.id]))
    flush()

    def row():
        item = e.items[owner.id]
        if nesting == "detached":
            return item.header
        return next(label.parentWidget() for header in item.headers for label in header.findChildren(ReporterLabel)
                    if label.node.id == chain.id)

    def click(attribute):
        widget = row()
        button = getattr(widget, attribute)
        header = widget
        while header.graphicsProxyWidget() is None:
            header = header.parentWidget()
        point = header.graphicsProxyWidget().mapToScene(QPointF(button.mapTo(header, button.rect().center())))
        e.view._center_with_space(point)
        flush()
        before = e.program.content()
        history = len(window._sprite_undo)
        QTest.mouseClick(e.view.viewport(), Qt.MouseButton.LeftButton, pos=e.view.mapFromScene(point))
        flush()
        assert e.drag is None
        assert len(window._sprite_undo) == history + 1
        after = e.program.content()
        window.undo()
        flush()
        assert e.program.content() == before
        window.redo()
        flush()
        assert e.program.content() == after

    assert not row().remove_input_button.isEnabled()
    before = e.program.content()
    e.remove_reporter_input(chain.id)
    assert e.program.content() == before
    click("add_input_button")
    click("add_input_button")
    controls = row().input_controls.layout()
    assert [controls.itemAt(i).widget() for i in range(controls.count())] == [row().add_input_button, row().remove_input_button]
    assert controls.spacing() == 2
    assert [spec.name for node_id, spec, widget in e.sockets if node_id == chain.id and spec.type not in DROPDOWN_TYPES] == (
        ["a", "b", "value_2", "value_3"] if kind == "add" else [f"value_{i}" for i in range(4)])
    choices = INPUT_CHOICES["calculate_operator" if kind == "add" else kind + "_operator"]
    selected = ("*", "+", "^") if kind == "add" else choices[-3:] if kind == "compare" else ("or", "and", "or")
    for index, choice in enumerate(selected):
        if kind == "add" and index == 0:
            selector = next(c for c in row().findChildren(OperatorInput) if c.block_id == chain.id)
            assert tuple(selector.itemData(i) for i in range(selector.count())) == CALCULATE_KINDS
            choice = CALCULATE_KINDS[CALCULATE_OPERATORS.index(choice)]
        else:
            selector = next(c for c in row().findChildren(ReferenceInput)
                            if c.block_id == chain.id and c.input_name == f"operator_{index}")
            assert tuple(selector.itemData(i) for i in range(selector.count())) == choices
        selector.setCurrentIndex(selector.findData(choice))
        selector.activated.emit(selector.currentIndex())
        flush()
    saved = locate_node(e.program, chain.id)[3]
    if kind == "add":
        assert saved.kind == "multiply"
        assert [saved.inputs[f"operator_{i}"] for i in (1, 2)] == ["+", "^"]
    else:
        assert [saved.inputs[f"operator_{i}"] for i in range(3)] == list(selected)
    assert [spec.name for spec in block_input_specs(saved)] == (
        ["a", "b", "operator_1", "value_2", "operator_2", "value_3"] if kind == "add" else
        ["value_0", "operator_0", "value_1", "operator_1", "value_2", "operator_2", "value_3"])
    removed = make_block("get") if kind != "logic" else make_block("not", value=False)
    e.edit_input(chain.id, "value_3", removed)
    flush()
    expanded_path = tmp_path / "expanded-chains.5graft"
    save_project(expanded_path, window.project)
    expanded = load_project(expanded_path)
    assert expanded.active_track.sprite.program.content() == e.program.content()
    ids = {node.id for node in e.program.nodes()}
    click("remove_input_button")
    assert {node.id for node in e.program.nodes()} == ids
    assert any(s.commands[0].id == removed.id and s.event is None for s in e.program.stacks)
    assert "value_3" not in locate_node(e.program, chain.id)[3].inputs
    click("remove_input_button")
    assert set(locate_node(e.program, chain.id)[3].inputs) == ({"a", "b"} if kind == "add" else {"value_0", "operator_0", "value_1"})
    assert not row().remove_input_button.isEnabled()
    path = tmp_path / "chains.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == e.program.content()
    loaded.validate()


@pytest.mark.parametrize("kind", ["if", "repeat"])
@pytest.mark.parametrize("filled", [False, True])
def test_control_footers_and_following_block_position(window, kind, filled):
    from fivegraft.code import Program, CodeStack, new_id
    from fivegraft.block_style import CONTROL_FOOTER_HEIGHT
    from fivegraft.block_rows import BODY_INSET
    reset(window)
    e = window.code_panel
    control = make_block(kind)
    if filled:
        loop = make_block("repeat")
        loop.bodies["body"] = [make_block("wait", ticks=2)]
        control.bodies["body"] = [loop, make_block("graphics", mode="show")]
    following = make_block("graphics", mode="hide")
    stack = CodeStack(new_id(), 40, 40, commands=[control, following])
    e.commit(Program([stack], [stack.id]))
    flush()
    item = e.items[control.id]
    assert CONTROL_FOOTER_HEIGHT == 16
    assert e.items[following.id].pos() == item.pos() + QPointF(0, item.height)
    assert item.path().contains(QPointF(BODY_INSET + 1, item.height - CONTROL_FOOTER_HEIGHT + .5))
    assert not item.path().contains(QPointF(BODY_INSET + 1, item.height - CONTROL_FOOTER_HEIGHT - .5))
    target = next(t for t in e.targets if t[0] == stack.id and t[1] == 1)
    assert target[2] == e.items[following.id].pos()
    if kind == "if":
        controls = item.branch_button.parentWidget()
        assert item.remove_branch_button.parentWidget() is controls
        assert controls is not item.header
        proxy = controls.graphicsProxyWidget()
        assert proxy.pos() == QPointF(item.width - controls.width() - 2, item.height - 15)
        assert controls.height() == 14


@pytest.mark.parametrize("initial, choices, results", [
    ("add", ("add", "subtract", "multiply", "divide", "power", "mod"), (15, 9, 36, 4, 1728, 0)),
    ("compare", ("<", "=", ">", "≥", "≤", "!="),
     (False, False, True, True, False, True)),
    ("logic", ("and", "or"), (False, True)),
])
def test_operator_selector_preserves_nested_inputs_undo_and_save(window, tmp_path, initial, choices, results):
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import OperatorInput, ReferenceInput
    from fivegraft.project_io import save_project, load_project

    reset(window)
    e = window.code_panel
    expression = (make_block(initial, value_0=make_block("add", a=8, b=4), value_1=3) if initial == "compare"
                  else make_block("add", a=make_block("add", a=8, b=4), b=3))
    if initial == "logic":
        expression = make_block(initial, value_0=make_block("compare", value_0=8, value_1=8, operator_0='='), value_1=False)
    if initial in ("compare", "logic"):
        command = make_block("if_else", condition=expression)
        command.bodies["body"] = [make_block("go_to", x=1)]
        command.bodies["else"] = [make_block("go_to", x=0)]
    else:
        command = make_block("go_to", x=expression)
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[command])
    e.commit(Program([stack], [stack.id]))
    flush()
    original_inputs = deepcopy(expression.inputs)

    for kind, expected in zip(choices, results):
        combo = next(c for c in e.items[command.id].header.findChildren(OperatorInput if initial == "add" else ReferenceInput)
                     if c.block_id == expression.id)
        assert tuple(combo.itemData(i) for i in range(combo.count())) == choices
        before = e.program.content()
        previous = combo.currentData()
        history = len(window._sprite_undo)
        combo.setCurrentIndex(combo.findData(kind))
        combo.activated.emit(combo.currentIndex())
        flush()
        node = locate_node(e.program, expression.id)[3]
        assert node.kind == (kind if initial == "add" else initial)
        assert node.inputs == (original_inputs if initial == "add" else {**original_inputs, "operator_0": kind})
        assert window.project.evaluator(fresh=True).evaluate(0).sprites[window.project.active_track.sprite.id].x == expected
        assert len(window._sprite_undo) == history + (kind != previous)
        if kind != previous:
            after = e.program.content()
            window.undo()
            flush()
            assert e.program.content() == before
            window.redo()
            flush()
            assert e.program.content() == after

    path = tmp_path / "operators.5graft"
    save_project(path, window.project)
    restored = load_project(path)
    assert restored.active_track.sprite.program.content() == e.program.content()
    assert restored.evaluator().evaluate(0).sprites[window.project.active_track.sprite.id].x == results[-1]


def test_go_to_mode_input_order_undo_and_save(window, tmp_path):
    from PySide6.QtWidgets import QLabel
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.project_io import load_project, save_project

    reset(window)
    e = window.code_panel
    motion = make_block("go_to", x=make_block("get", property="y position"), y=-3)
    window.project.active_track.sprite.set_position(10, 20)
    origin = deepcopy(e.program)
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[motion])
    e.commit(Program([stack, *origin.stacks], [*origin.execution_order, stack.id]))
    flush()
    header = e.items[motion.id].header
    controls = [header.layout().itemAt(i).widget() for i in range(header.layout().count())]
    assert isinstance(controls[1], ReferenceInput)
    assert [w.text() for w in controls if isinstance(w, QLabel)] == ["position", "x", "y"]
    combo = controls[1]
    assert combo.accessibleName() == "position: mode"
    assert [combo.itemText(i) for i in range(combo.count())] == ["set", "change", "tween"]
    assert combo.currentData() == "set"
    sprite = window.project.active_track.sprite
    state = window.project.state_at(sprite, 0)
    assert (state.x, state.y) == (20, -3)
    before = e.program.content()
    history = len(window._sprite_undo)
    combo.setCurrentIndex(combo.findData("change"))
    combo.activated.emit(combo.currentIndex())
    flush()
    assert len(window._sprite_undo) == history + 1
    node = locate_node(e.program, motion.id)[3]
    assert node.inputs == {**motion.inputs, "mode": "change"}
    state = window.project.state_at(window.project.active_track.sprite, 0)
    assert (state.x, state.y) == (30, 17)
    after = e.program.content()
    window.undo()
    flush()
    assert e.program.content() == before
    window.redo()
    flush()
    assert e.program.content() == after
    path = tmp_path / "coordinate-mode.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == after
    assert loaded.state_at(loaded.active_track.sprite, 0) == state


@pytest.mark.parametrize("kind, choice", [("go_to", "change"), ("go_to", "sine"),
                                         ("math", "floor"), ("math", "ceiling"),
                                         ("add", "mod"), ("get", "costume name"), ("logic", "or"),
                                         ("graphics", "change"), ("graphics", "opacity"), ("graphics", "brightness"),
                                         ("sound", "play until done")])
@pytest.mark.parametrize("zoom", [.25, 1, 2])
def test_embedded_dropdown_clicks_above_other_blocks(window, kind, choice, zoom, monkeypatch):
    from fivegraft.code import Program, CodeStack, new_id
    from fivegraft.block_inputs import CostumeInput

    reset(window)
    e = window.code_panel
    selector_node = make_block(kind, mode="tween") if choice == "sine" else make_block(kind)
    # Exercise an extra QWidget parent for selectors inside reporter sockets.
    node = (make_block("go_to", x=selector_node) if kind in ("math", "add", "get") else
            make_block("if", condition=selector_node) if kind == "logic" else selector_node)
    other_node = make_block("wait")
    stacks = [CodeStack(new_id(), 80, 80, commands=[node]),
              CodeStack(new_id(), 600, 500, commands=[other_node])]
    e.commit(Program(stacks, [s.id for s in stacks]))
    flush()
    e.view.set_zoom(zoom)
    block, other = e.items[node.id], e.items[other_node.id]
    e.view.ensureVisible(block)
    flush()
    selector = next(w for w in block.header.findChildren(CostumeInput)
                    if w.block_id == selector_node.id and w.findData(choice) >= 0)
    input_name = getattr(selector, "input_name", None)
    if kind == "graphics":
        original_edited = window._sprite_edited

        def edit_with_events():
            e.sync()
            flush()
            original_edited()

        monkeypatch.setattr(window, "_sprite_edited", edit_with_events)
    original_z = block.zValue()
    before = e.program.content()
    history = len(window._sprite_undo)
    viewport = e.view.viewport()
    for dismiss in ("escape", "select"):
        other.setPos(600, 500)
        local = selector.mapTo(block.header, selector.rect().center())
        point = e.view.mapFromScene(block.header.graphicsProxyWidget().mapToScene(QPointF(local)))
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
        flush()
        assert selector.view().isVisible()
        assert e.selected_id is None
        assert not block.isSelected()
        assert e.drag is None
        popup_widget = selector.view().window()
        popup = popup_widget.graphicsProxyWidget()
        index = selector.model().index(selector.findData(choice), 0)
        selector.view().scrollTo(index)
        row = selector.view().visualRect(index).intersected(selector.view().viewport().rect()).center()
        scene_point = popup.mapToScene(QPointF(selector.view().viewport().mapTo(popup_widget, row)))
        # A neighboring block must not paint over the menu or intercept clicks.
        other.setPos(scene_point - QPointF(other.width / 2, other.height / 2))
        assert other.contains(other.mapFromScene(scene_point))
        hit = e.view.itemAt(e.view.mapFromScene(scene_point))
        assert hit is popup or popup.isAncestorOf(hit)
        if dismiss == "escape":
            QTest.keyClick(selector.view(), Qt.Key.Key_Escape)
            flush()
            assert not selector.view().isVisible()
            assert block.zValue() == original_z
            assert e.program.content() == before
            assert len(window._sprite_undo) == history
        else:
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=e.view.mapFromScene(scene_point))
            flush()
            saved = locate_node(e.program, selector_node.id)[3]
            assert (saved.kind if kind == "add" else saved.inputs[input_name]) == choice
            assert e.drag is None
            assert e.view.scene().mouseGrabberItem() is None
            assert len(window._sprite_undo) == history + 1


@pytest.mark.parametrize("zoom", [.25, 1, 2])
def test_c_block_dropdown_stays_above_else_header(window, zoom):
    from fivegraft.code import CodeStack, Program, new_id
    from fivegraft.block_inputs import CostumeInput

    reset(window)
    editor = window.code_panel
    node = make_block("if_else")
    stack = CodeStack(new_id(), 80, 80, commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    editor.view.set_zoom(zoom)
    item = editor.items[node.id]
    editor.view.ensureVisible(item)
    flush()
    selector = item.header.findChild(CostumeInput)
    header_proxy = item.header.graphicsProxyWidget()
    else_proxy = item.headers[1].graphicsProxyWidget()
    original_z = item.zValue(), header_proxy.zValue()
    before = editor.program.content()
    for _ in range(2):
        selector.showPopup()
        flush()
        popup = selector.view().window().graphicsProxyWidget()
        try:
            overlap = popup.sceneBoundingRect().intersected(else_proxy.sceneBoundingRect())
            assert not overlap.isEmpty()
            hit = editor.view.itemAt(editor.view.mapFromScene(overlap.center()))
            assert hit is popup or popup.isAncestorOf(hit)
        finally:
            selector.hidePopup()
            flush()
        assert (item.zValue(), header_proxy.zValue()) == original_z
        assert editor.program.content() == before


@pytest.mark.parametrize("zoom", [.25, 1, 3])
@pytest.mark.parametrize("edge", [False, True])
@pytest.mark.parametrize("corner", ["left", "right"])
def test_position_dropdown_repeated_native_option_clicks(window, zoom, edge, corner):
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.block_rows import widget_scene_point

    reset(window)
    e = window.code_panel
    sprite = window.project.active_track.sprite
    sprite.set_position(10, 20)
    node = make_block("go_to", x=40, y=10)
    origin = deepcopy(e.program)
    origin.stacks[0].commands += [make_block("graphics", mode="show"), make_block("switch_costume", costume_id=sprite.active_costume_id)]
    # Keep the target selector clear of the origin stack's costume field.
    stack = CodeStack(new_id(), 320, 120, EventHat(new_id()), [node])
    e.commit(Program([stack, *origin.stacks], [*origin.execution_order, stack.id]))
    flush()
    node_id = e.program.stacks[0].commands[0].id
    e.view.set_zoom(zoom)
    viewport = e.view.viewport()
    target = window.windowHandle()
    history = len(window._sprite_undo)

    def click(scene_point):
        point = viewport.mapTo(window, e.view.mapFromScene(scene_point))
        QTest.mouseMove(target, point)
        QTest.mousePress(target, Qt.MouseButton.LeftButton, pos=point)
        QTest.qWait(30)
        QTest.mouseRelease(target, Qt.MouseButton.LeftButton, pos=point)
        flush()

    for iteration, mode in enumerate(("change", "set", "change"), 1):
        stage_before = window.preview.grab().toImage()
        block = e.items[node_id]
        e.view.ensureVisible(block)
        flush()
        selector = block.header.findChild(ReferenceInput)
        if edge:
            bounds = e.view.mapToScene(viewport.rect()).boundingRect()
            offset = selector.mapTo(block.header, selector.rect().center())
            block.setPos(bounds.center().x() - offset.x(), bounds.bottom() - block.height)
        if not edge:
            e.view.centerOn(widget_scene_point(selector, QPointF(selector.rect().center())))
        click(widget_scene_point(selector, QPointF(selector.rect().center())))
        assert selector.view().isVisible()
        index = selector.model().index(selector.findData(mode), 0)
        row = selector.view().visualRect(index).intersected(selector.view().viewport().rect())
        assert not row.isEmpty()
        # Dropdowns retain the same zoom as their owning blocks.
        row_top = widget_scene_point(selector.view().viewport(), QPointF(row.x(), row.y()))
        row_bottom = widget_scene_point(selector.view().viewport(), QPointF(row.x(), row.y() + row.height()))
        screen_height = e.view.mapFromScene(row_bottom).y() - e.view.mapFromScene(row_top).y()
        assert abs(screen_height - row.height() * zoom) <= 1
        local = QPointF(row.left() + 3 if corner == "left" else row.right() - 3, row.center().y())
        scene_point = widget_scene_point(selector.view().viewport(), local)
        assert window.childAt(viewport.mapTo(window, e.view.mapFromScene(scene_point))) is viewport
        click(scene_point)
        assert locate_node(e.program, node_id)[3].inputs["mode"] == mode
        displayed_selector = e.items[node_id].header.findChild(ReferenceInput)
        assert displayed_selector.currentText() == mode
        assert not displayed_selector.view().isVisible()
        # Check the image held by the visible Stage widget and its actual paint,
        # not just the saved program or a separately computed evaluator result.
        x, y = (50, 30) if mode == "change" else (40, 10)
        old_x, old_y = (40, 10) if mode == "change" else (50, 30)
        assert window.preview.image.pixelColor(x, y).getRgb() == (255, 0, 0, 255)
        assert window.preview.image.pixelColor(old_x, old_y).alpha() == 0
        assert window.preview.grab().toImage() != stage_before
        assert e.drag is None
        assert len(window._sprite_undo) == history + iteration


def test_get_dropdown_changes_property_undo_and_save(window, tmp_path):
    from PySide6.QtWidgets import QLabel, QPushButton
    from fivegraft.block_registry import GET_PROPERTIES
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.project_io import load_project, save_project
    reset(window)
    e = window.code_panel
    sprite = window.project.active_track.sprite
    sprite.active_costume.name = "42"
    reporter = make_block("get")
    command = make_block("set_x", value=reporter)
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[
        make_block("go_to", x=10, y=20), make_block("switch_costume", costume_id=sprite.active_costume_id),
        make_block("graphics", effect="color", value=64),
        make_block("graphics", effect="brightness", value=-25),
        make_block("graphics", effect="opacity", value=30), command])
    e.commit(Program([stack], [stack.id]))
    flush()
    assert window.project.random_seed == 0
    assert e.seed_button in e.findChildren(QPushButton)
    for property_name, expected in zip(GET_PROPERTIES, (10, 20, 42, 1, 64, 0, 0, 0, 0, -25, 30), strict=True):
        header = e.items[command.id].header
        selector = next(control for control in header.findChildren(ReferenceInput)
                        if control.block_id == reporter.id)
        assert tuple(selector.itemData(i) for i in range(selector.count())) == GET_PROPERTIES
        assert selector.itemText(selector.findData("costume name")) == "costume name"
        assert any(label.text() == "get" for label in header.findChildren(QLabel))
        before = e.program.content()
        previous = selector.currentData()
        selector.setCurrentIndex(selector.findData(property_name))
        selector.activated.emit(selector.currentIndex())
        flush()
        saved = locate_node(e.program, reporter.id)[3]
        assert saved.kind == "get" and saved.inputs == {"property": property_name, "sprite_id": "@self"}
        assert window.project.state_at(sprite, 0).x == expected
        if previous != property_name:
            after = e.program.content()
            window.undo()
            flush()
            assert e.program.content() == before
            window.redo()
            flush()
            assert e.program.content() == after
    path = tmp_path / "get.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == e.program.content()
    assert loaded.state_at(loaded.active_track.sprite, 0).x == 30


def test_tick_reporter_is_above_get_and_has_no_inputs(window):
    from PySide6.QtWidgets import QLabel
    from fivegraft.block_registry import PALETTE_KINDS, GET_PROPERTIES
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_items import full_preview_parts

    reset(window)
    editor = window.code_panel
    assert PALETTE_KINDS.index("tick") + 1 == PALETTE_KINDS.index("get")
    assert "tick" not in GET_PROPERTIES
    assert full_preview_parts("tick") == [("label", "tick")]
    node = make_block("tick")
    stack = CodeStack(new_id(), event=EventHat(new_id(), 5), commands=[make_block("set_x", value=node)])
    editor.commit(Program([stack], [stack.id]))
    flush()
    assert node.inputs == {}
    assert not any(node_id == node.id for node_id, _spec, _widget in editor.sockets)
    header = editor.items[stack.commands[0].id].header
    assert any(label.text() == "tick" for label in header.findChildren(QLabel))
    assert window.project.state_at(window.project.active_track.sprite, 5).x == 5


def test_position_tween_choices_input_order_undo_and_save(window, tmp_path):
    from PySide6.QtWidgets import QLabel
    from fivegraft.block_registry import INPUT_CHOICES
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.project_io import load_project, save_project
    reset(window)
    e = window.code_panel
    tween = make_block("go_to", mode="tween", x=40, y=20, ticks=8)
    window.project.active_track.sprite.set_position(0, 0)
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[tween])
    e.commit(Program([stack], [stack.id]))
    flush()
    header = e.items[tween.id].header
    assert [w.text() for w in header.findChildren(QLabel)] == ["position", "x", "y", "ticks", "type", "easing"]
    before = e.program.content()
    for name, choice, input_type in (("curve", "quad", "tween_curve"), ("easing", "in", "tween_easing")):
        combo = next(c for c in e.items[tween.id].header.findChildren(ReferenceInput) if c.input_name == name)
        assert tuple(combo.itemText(i) for i in range(combo.count())) == INPUT_CHOICES[input_type]
        history = len(window._sprite_undo)
        combo.setCurrentIndex(combo.findData(choice))
        combo.activated.emit(combo.currentIndex())
        flush()
        assert locate_node(e.program, tween.id)[3].inputs[name] == choice
        assert len(window._sprite_undo) == history + 1
    sprite = window.project.active_track.sprite
    state = window.project.state_at(sprite, 4)
    assert (state.x, state.y) == (10, 5)
    after = e.program.content()
    window.undo()
    window.undo()
    flush()
    assert e.program.content() == before
    window.redo()
    window.redo()
    flush()
    assert e.program.content() == after
    path = tmp_path / "eased-tween.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == after
    assert loaded.state_at(loaded.active_track.sprite, 4) == state


def test_position_tween_controls_toggle_and_retain_inputs(window, tmp_path):
    from PySide6.QtWidgets import QLabel
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.project_io import load_project, save_project

    reset(window)
    e = window.code_panel
    assert "tween" not in e.palette_blocks
    motion = make_block("go_to", x=40, y=20, ticks=8, curve="quad", easing="in")
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[motion, make_block("change_x", value=1)])
    e.commit(Program([stack], [stack.id]))
    flush()
    initial = e.program.content()
    compact_width = e.items[motion.id].width

    for mode in ("tween", "change", "set", "tween"):
        combo = next(c for c in e.items[motion.id].header.findChildren(ReferenceInput) if c.input_name == "mode")
        history = len(window._sprite_undo)
        combo.setCurrentIndex(combo.findData(mode))
        combo.activated.emit(combo.currentIndex())
        flush()
        assert len(window._sprite_undo) == history + 1
        header = e.items[motion.id].header
        labels = [w.text() for w in header.findChildren(QLabel)]
        assert labels == (["position", "x", "y", "ticks", "type", "easing"] if mode == "tween"
                          else ["position", "x", "y"])
        if mode == "tween":
            tween_width = e.items[motion.id].width
            assert tween_width > compact_width
        else:
            assert e.items[motion.id].width < tween_width
            if mode == "set":
                assert e.items[motion.id].width == compact_width
        node = locate_node(e.program, motion.id)[3]
        assert node.inputs == {**motion.inputs, "mode": mode}
        if mode == "tween":
            sprite = window.project.active_track.sprite
            assert window.project.state_at(sprite, 4).x == 10
            assert window.project.state_at(sprite, 8).x == 41

    after = e.program.content()
    for _ in range(4):
        window.undo()
    flush()
    assert e.program.content() == initial
    for _ in range(4):
        window.redo()
    flush()
    assert e.program.content() == after
    e.edit_input(motion.id, "mode", "set")
    flush()
    path = tmp_path / "position.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    saved = locate_node(loaded.active_track.sprite.program, motion.id)[3]
    assert saved.inputs == motion.inputs
    saved.inputs["mode"] = "tween"
    assert loaded.state_at(loaded.active_track.sprite, 4).x == 10


def test_reporter_self_drop_and_wrong_type_leave_code_unchanged(window):
    reset(window)
    e = window.code_panel
    e.create_block("add", QPointF(40, 40))
    e.create_block("if", QPointF(500, 300))
    flush()
    reporter = e.program.stacks[0].commands[0]
    condition = e.program.stacks[1].commands[0]
    before = e.program.content()
    e.drop_reporter(reporter.id, socket_point(e, reporter.id, "a"))
    assert e.program.content() == before
    e.drop_reporter(reporter.id, socket_point(e, condition.id, "condition"))
    assert e.program.content() == before


def test_c_block_header_edge_mouse_drag_moves_whole_subtree(window):
    reset(window)
    e = window.code_panel
    e.create_block("repeat", QPointF(60, 60))
    flush()
    repeat = e.program.stacks[0].commands[0]
    item = e.items[repeat.id]
    viewport = e.view.viewport()
    point = e.view.mapFromScene(item.mapToScene(QPointF(3, item.header_height / 2)))
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(viewport, point + QPoint(100, 80))
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=point + QPoint(100, 80))
    flush()
    assert e.program.stacks[0].x != 60 or e.program.stacks[0].y != 60


def test_runtime_failure_is_displayed_during_preview_and_hover(window):
    reset(window)
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    e = window.code_panel
    command = make_block("set_x", value=make_block("divide", a=1, b=0))
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[command])
    e.commit(Program([stack], [stack.id]))
    flush()
    assert "tick 0" in e.diagnostic.text()
    assert not window._pick_stage_sprite(0, 0)
    window._hover_tick = 0
    assert window._sprite_display().visible_bounds() is None
    assert not window._play_timer.isActive()


def test_nested_operator_mouse_drag_to_palette_deletes_and_undo_restores(window):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from fivegraft.block_rows import ReporterLabel
    reset(window)
    e = window.code_panel
    e.create_block("if", QPointF(40, 40))
    flush()
    branch = e.program.stacks[0].commands[0]
    e.insert_reporter(branch.id, "condition", "compare")
    flush()
    operator = e.program.stacks[0].commands[0].inputs["condition"]
    e.insert_reporter(operator.id, "value_0", "add")
    flush()
    before = e.program.content()
    history = len(window._sprite_undo)
    viewport = e.view.viewport()
    label = next(w for w in e.items[branch.id].header.findChildren(ReporterLabel) if w.node.id == operator.id)
    origin = viewport.mapFromGlobal(label.mapToGlobal(label.rect().center()))
    drop_global = e.palette_scroll.viewport().mapToGlobal(e.palette_scroll.viewport().rect().center())
    drop = viewport.mapFromGlobal(drop_global)
    def move():
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=origin)
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(drop), QPointF(drop_global),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)
    move()
    assert e.drag["reporter"] == operator.id
    assert e.palette_title.text() == "Release to delete"
    assert e.drag_overlay.isVisible()
    assert not e.grab().isNull()
    assert e.program.content() == before
    QTest.keyClick(e.view, Qt.Key.Key_Escape)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=drop)
    assert e.program.content() == before
    assert len(window._sprite_undo) == history
    move()
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=drop)
    flush()
    assert e.drag is None and not e.drag_overlay.isVisible()
    assert e.program.stacks[0].commands[0].inputs["condition"] is False
    assert len(window._sprite_undo) == history + 1
    window.undo()
    flush()
    assert e.program.content() == before
    window.redo()
    flush()
    assert e.program.stacks[0].commands[0].inputs["condition"] is False


@pytest.mark.parametrize("appearance", ["Dark", "Light"])
@pytest.mark.parametrize("accent", ["#111111", "#FFFF00"])
@pytest.mark.parametrize("selected", [False, True])
def test_block_menu_rows_render_compact_legible_text(window, appearance, accent, selected):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage, QPainter, QPalette
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem
    from fivegraft.code import Program, CodeStack, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.block_style import block_menu_palette

    reset(window)
    window.settings.appearance = appearance
    window.settings.custom_primary = accent
    window._apply_appearance()
    reporter = make_block("get")
    node = make_block("set_x", value=reporter)
    stack = CodeStack(new_id(), commands=[node])
    editor = window.code_panel
    editor.commit(Program([stack], [stack.id]))
    flush()
    selector = editor.items[node.id].header.findChild(ReferenceInput)
    index = selector.model().index(selector.findData("brightness"), 0)
    option = QStyleOptionViewItem()
    option.initFrom(selector.view())
    option.state |= QStyle.StateFlag.State_Enabled
    if selected:
        option.state |= QStyle.StateFlag.State_Selected
    else:
        option.state &= ~QStyle.StateFlag.State_Selected
    # macOS's combo/menu style can supply black text regardless of the theme.
    option.palette.setColor(QPalette.ColorRole.Text, QColor("black"))
    delegate = selector.itemDelegate()
    size = delegate.sizeHint(option, index)
    assert size.height() <= max(selector.height(), selector.fontMetrics().height() + 8)
    option.rect = QRect(0, 0, size.width(), size.height())
    rendered = QImage(size, QImage.Format.Format_ARGB32)
    rendered.fill(Qt.GlobalColor.transparent)
    painter = QPainter(rendered)
    delegate.paint(painter, option, index)
    painter.end()
    menu_palette = block_menu_palette(selector)
    foreground = menu_palette.color(QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text)
    ink = [(x, y) for x in range(size.width()) for y in range(size.height())
           if all(abs(a - b) < 20 for a, b in zip(rendered.pixelColor(x, y).getRgb()[:3],
                                                foreground.getRgb()[:3]))]
    assert ink
    left, right = min(x for x, _ in ink), max(x for x, _ in ink)
    assert 0 < left <= 10  # No native menu checkmark/thumbnail column.
    assert right < size.width() - 2
    assert right - left >= selector.fontMetrics().horizontalAdvance("brightness") - 6
    selector.showPopup()
    flush()
    row = selector.view().visualRect(index)
    assert row.width() >= size.width()
    assert selector.view().viewport().rect().width() >= size.width()
    selector.hidePopup()


@pytest.mark.parametrize("kind", ["go_to", "math", "add", "switch_costume", "sound_filter", "if"])
@pytest.mark.parametrize("zoom", [.5, 1, 2])
def test_dropdown_does_not_select_block_and_one_outside_click_closes_it(window, kind, zoom):
    from fivegraft.code import Program, CodeStack, new_id
    from fivegraft.block_inputs import CostumeInput
    from fivegraft.block_rows import widget_scene_point

    reset(window)
    editor = window.code_panel
    node = editor.default_block(kind)
    stack = CodeStack(new_id(), 120, 120, commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    editor.view.set_zoom(zoom)
    item = editor.items[node.id]
    selector = item.input if isinstance(item.input, CostumeInput) else item.header.findChild(CostumeInput)
    editor.view.centerOn(widget_scene_point(selector, QPointF(selector.rect().center())))
    flush()
    editor.select(node.id)
    assert item.isSelected()
    before = editor.program.content()
    history = len(window._sprite_undo)
    viewport = editor.view.viewport()

    def click(point):
        QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=viewport.mapTo(window, point))
        flush()

    click(editor.view.mapFromScene(widget_scene_point(selector, QPointF(selector.rect().center()))))
    assert selector.view().isVisible()
    assert editor.selected_id is None
    assert not item.isSelected()
    assert editor.drag is None
    outside = next(QPoint(x, y) for y in (viewport.height() - 30, 30, viewport.height() // 2)
                   for x in (30, viewport.width() // 2, viewport.width() - 30)
                   if editor.view.itemAt(QPoint(x, y)) is None and viewport.childAt(x, y) is None)
    click(outside)
    assert not selector.view().isVisible()
    assert editor.view.scene().mouseGrabberItem() is None
    assert editor.program.content() == before
    assert len(window._sprite_undo) == history
    # A subsequent blank click can still start and finish normal workspace panning.
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=outside)
    assert editor.view.pan is not None
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=outside)
    assert editor.view.pan is None


@pytest.mark.parametrize("nested_value", [False, True])
@pytest.mark.parametrize("mode", ["reset", "show", "hide"])
def test_graphics_actions_hide_inputs_and_restore_them_on_mode_change(window, tmp_path, nested_value, mode):
    from PySide6.QtWidgets import QLabel
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.project_io import load_project, save_project

    reset(window)
    editor = window.code_panel
    value = make_block("add", a=30, b=50) if nested_value else 80
    node = make_block("graphics", mode="tween", effect="opacity", value=value,
                      ticks=8, curve="quad", easing="in")
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()

    def choose(mode):
        control = next(w for w in editor.items[node.id].header.findChildren(ReferenceInput)
                       if w.input_name == "mode")
        control.setCurrentIndex(control.findData(mode))
        control.activated.emit(control.currentIndex())
        flush()

    choose(mode)
    header = editor.items[node.id].header
    controls = {w.input_name: w for w in header.findChildren(ReferenceInput)}
    assert set(controls) == {"mode"}
    assert controls["mode"].isEnabled()
    assert [w.text() for w in header.findChildren(QLabel)] == ["graphics"]
    assert not header.findChildren(LiteralInput)
    assert not any(n == node.id or (nested_value and n == value.id) for n, spec, _ in editor.sockets if spec.type not in DROPDOWN_TYPES)
    menu = QMenu()
    editor.add_input_menu(menu, node.id)
    assert not menu.actions()
    assert locate_node(editor.program, node.id)[3].inputs == {**node.inputs, "mode": mode}
    path = tmp_path / f"graphics-{mode}.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == editor.program.content()
    assert loaded.state_at(loaded.active_track.sprite, 4).opacity_effect == 0
    assert loaded.state_at(loaded.active_track.sprite, 4).visible == (mode != "hide")

    window.undo()
    flush()
    assert locate_node(editor.program, node.id)[3].inputs["mode"] == "tween"
    window.redo()
    flush()
    assert locate_node(editor.program, node.id)[3].inputs["mode"] == mode
    choose("tween")
    assert locate_node(editor.program, node.id)[3].inputs == node.inputs
    header = editor.items[node.id].header
    assert [w.text() for w in header.findChildren(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)] == [
        "graphics", "effect to", "ticks", "type", "easing"]
    assert {w.input_name for w in header.findChildren(ReferenceInput)} == {"mode", "effect", "curve", "easing"}
    assert {s.name for n, s, _ in editor.sockets if n == node.id and s.type not in DROPDOWN_TYPES} == {"value", "ticks"}
    if nested_value:
        assert {s.name for n, s, _ in editor.sockets if n == value.id and s.type not in DROPDOWN_TYPES} == {"a", "b"}
    assert window.project.state_at(window.project.active_track.sprite, 4).opacity_effect == 20


def test_graphics_tween_controls_toggle_retain_values_and_undo_save(window, tmp_path):
    from PySide6.QtWidgets import QLabel
    from fivegraft.code import Program, CodeStack, EventHat, new_id
    from fivegraft.block_inputs import ReferenceInput
    from fivegraft.project_io import load_project, save_project

    reset(window)
    editor = window.code_panel
    node = make_block("graphics", effect="opacity", value=80, ticks=8, curve="quad", easing="in")
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=[node])
    editor.commit(Program([stack], [stack.id]))
    flush()
    before = editor.program.content()
    for mode in ("tween", "change", "set"):
        control = next(w for w in editor.items[node.id].header.findChildren(ReferenceInput) if w.input_name == "mode")
        history = len(window._sprite_undo)
        control.setCurrentIndex(control.findData(mode))
        control.activated.emit(control.currentIndex())
        flush()
        assert len(window._sprite_undo) == history + 1
        header = editor.items[node.id].header
        labels = [w.text() for w in header.findChildren(QLabel)]
        assert labels == (["graphics", "effect to", "ticks", "type", "easing"] if mode == "tween"
                          else ["graphics", "effect by" if mode == "change" else "effect to"])
        assert locate_node(editor.program, node.id)[3].inputs == {**node.inputs, "mode": mode}
        if mode == "tween":
            ticks = next(w for w in header.findChildren(LiteralInput) if w.spec.name == "ticks")
            assert ticks.text() == "8"
            assert window.project.state_at(window.project.active_track.sprite, 4).opacity_effect == 20
    assert editor.program.content() == before
    window.undo()
    window.undo()
    flush()
    assert locate_node(editor.program, node.id)[3].inputs["mode"] == "tween"
    path = tmp_path / "graphics-tween.5graft"
    save_project(path, window.project)
    loaded = load_project(path)
    assert loaded.active_track.sprite.program.content() == editor.program.content()
    assert loaded.state_at(loaded.active_track.sprite, 4).opacity_effect == 20
