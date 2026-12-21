"""Clicking a standalone reporter shows its value at the playhead without changing the project."""

from qt_helpers import flush
from script_helpers import install, script

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from fivegraft.block_rows import ReporterLabel, widget_scene_point
from fivegraft.code import CodeStack, Program, make_block as b, new_id
from fivegraft.custom_blocks import make_call
from fivegraft.project import Project
from fivegraft.runtime import ProjectEvaluator
from test_code_ui import window, reset
from test_custom_blocks import argument, definition


def loose(node, x=300, y=200):
    return CodeStack(new_id(), x, y, None, [node])


def project_with(*stacks):
    project = Project.create(width=4, height=4)
    project.set_duration_ticks(100)
    install(project.active_track.sprite, *stacks)
    return project


def report(project, node, tick):
    return ProjectEvaluator(project).report(project.active_track.sprite.id, node, tick)


def test_report_reads_state_at_tick_and_leaves_evaluation_unchanged():
    reporter = b("compare", value_0=b("get", property="x position"), value_1=3, operator_0=">")
    rolls = b("math", function="random", value=1000)
    project = project_with(script(b("set_x", value=5), tick=10), loose(reporter), loose(rolls, y=260))
    evaluator = ProjectEvaluator(project)
    sid = project.active_track.sprite.id
    assert evaluator.report(sid, reporter, 5) is False
    assert evaluator.report(sid, reporter, 20) is True
    before = evaluator.state.rng.getstate(), evaluator.state.tick, dict(evaluator.state.tasks)
    first = evaluator.report(sid, rolls, 20)
    assert evaluator.report(sid, rolls, 20) == first
    assert (evaluator.state.rng.getstate(), evaluator.state.tick, dict(evaluator.state.tasks)) == before
    assert evaluator.evaluate(30).sprites[sid].x == 5


def test_report_runs_custom_reporters_and_explains_unready_or_invalid_results():
    custom = definition()
    custom.commands = [b("return", value=b("multiply", a=argument(custom), b=2))]
    call = make_call(custom)
    call.inputs["arg_" + custom.event.parts[1]["id"]] = 21
    outer = make_call(custom)
    outer.inputs["arg_" + custom.event.parts[1]["id"]] = call
    waiting = definition(b("wait", ticks=3), b("return", value=1))
    pending = make_call(waiting)
    broken = b("divide", a=1, b=0)
    project = project_with(custom, waiting, loose(call), loose(outer), loose(pending), loose(broken))
    assert report(project, call, 0) == 42
    assert report(project, outer, 0) == 84
    with pytest.raises(ValueError, match="waits before returning"):
        report(project, pending, 0)
    with pytest.raises(ValueError):
        report(project, broken, 0)


def click(editor, scene_point):
    QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(scene_point))
    flush()


def body_point(item):
    bounds = item.sceneBoundingRect()
    return QPointF(bounds.left() + 7, bounds.center().y())


def test_clicking_standalone_reporter_shows_result_until_next_press(window):
    reset(window)
    editor = window.code_panel
    comparison = b("compare", value_0=40, value_1=50, operator_0=">")
    attached = b("set_x", value=b("add", a=1, b=2))
    stacks = [loose(comparison, 40, 40), loose(attached, 40, 200)]
    editor.commit(Program(stacks, [stack.id for stack in stacks]))
    flush()
    content = editor.program.content()
    history = len(window._sprite_undo)

    click(editor, body_point(editor.items[comparison.id]))
    bubble = editor.result_bubble
    assert bubble is not None and bubble.text == "false" and not bubble.failed
    assert bubble.scene() is editor.view.scene()
    assert "false" in editor.view.accessibleDescription()
    assert editor.program.content() == content and len(window._sprite_undo) == history

    # A reporter inside a statement block is not standalone.
    nested = editor.items[attached.id].header.findChild(ReporterLabel)
    click(editor, widget_scene_point(nested, QPointF(nested.rect().center())))
    assert editor.result_bubble is None
    assert editor.program.content() == content

    click(editor, body_point(editor.items[comparison.id]))
    assert editor.result_bubble is not None
    click(editor, QPointF(900, 900))
    assert editor.result_bubble is None


def test_reporter_label_click_shows_whole_reporter_and_errors_and_dragging_does_not(window):
    reset(window)
    editor = window.code_panel
    length = b("length", text=b("join", value_0="ab", value_1="cde"))
    broken = b("divide", a=1, b=0)
    stacks = [loose(length, 40, 40), loose(broken, 40, 200)]
    editor.commit(Program(stacks, [stack.id for stack in stacks]))
    flush()

    # Clicking the nested join reports the outermost standalone reporter.
    inner = [label for label in editor.items[length.id].header.findChildren(ReporterLabel)
             if label.node.kind == "join"][0]
    click(editor, widget_scene_point(inner, QPointF(inner.rect().center())))
    assert editor.result_bubble.text == "5"
    assert editor.program.stacks[0].commands == [length]

    click(editor, body_point(editor.items[broken.id]))
    assert editor.result_bubble.failed and editor.result_bubble.text

    viewport = editor.view.viewport()
    start = editor.view.mapFromScene(body_point(editor.items[length.id]))
    end = start + QPoint(60, 40)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    QApplication.sendEvent(viewport, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    flush(2)
    assert editor.result_bubble is None


def test_result_bubble_survives_appearance_changes(window):
    reset(window)
    editor = window.code_panel
    reporter = b("add", a=2, b=3)
    stack = loose(reporter, 40, 40)
    editor.commit(Program([stack], [stack.id]))
    flush()
    click(editor, body_point(editor.items[reporter.id]))
    assert editor.result_bubble.text == "5"
    editor.refresh_appearance()
    assert editor.result_bubble is not None
    editor.refresh_appearance(font_changed=True)
    flush()
    assert editor.result_bubble is not None and editor.result_bubble.text == "5"
    assert editor.result_bubble.scene() is editor.view.scene()
