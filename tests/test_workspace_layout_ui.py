import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy
from unittest.mock import patch

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu

from fivegraft.code import CodeStack, EventHat, Program, make_block, new_id
from fivegraft.project_io import save_project, load_project
from test_code_ui import window, flush, reset


def test_clean_up_columns_preserve_code_and_are_one_undoable_saved_edit(window, tmp_path):
    reset(window)
    editor = window.code_panel
    loop = make_block("if", condition=True)
    loop.bodies["body"] = [make_block("set_x", value=make_block("add", a=2, b=3))]
    stacks = [CodeStack(new_id(), 600 + index * 17, 400 - index * 11,
                        EventHat(new_id(), index), [deepcopy(loop)]) for index in range(5)]
    # Use independent subtree IDs and include a wide detached reporter.
    for stack in stacks:
        temporary = Program([stack], [stack.id]).duplicate()
        stack.event, stack.commands = temporary.stacks[0].event, temporary.stacks[0].commands
    detached = CodeStack(new_id(), 150, 350, commands=[make_block("join", value_0="wide reporter " * 6)])
    stacks.append(detached)
    editor.commit(Program(stacks, [stack.id for stack in reversed(stacks)]))
    flush()
    before = deepcopy(editor.program)
    before_undo = len(window._sprite_undo)
    before_evaluation = window.project.state_at(window.project.active_track.sprite, 4)
    editor.clean_up()
    flush()
    cleaned = deepcopy(editor.program)
    assert len(window._sprite_undo) == before_undo + 1
    assert cleaned.execution_order == before.execution_order
    assert [(stack.event, stack.commands) for stack in cleaned.stacks] == [(stack.event, stack.commands) for stack in before.stacks]
    assert len({stack.x for stack in cleaned.stacks}) >= 2
    assert min(stack.x for stack in cleaned.stacks) == min(stack.y for stack in cleaned.stacks) == 24
    assert all(stack.x % 24 == stack.y % 24 == 0 for stack in cleaned.stacks)
    rectangles = {}
    for item in editor.items.values():
        rect = item.sceneBoundingRect()
        rectangles[item.stack_id] = rectangles[item.stack_id].united(rect) if item.stack_id in rectangles else rect
    assert all(not first.intersects(second) for index, first in enumerate(rectangles.values())
               for second in list(rectangles.values())[index + 1:])
    assert window.project.state_at(window.project.active_track.sprite, 4) == before_evaluation
    editor.clean_up()
    flush()
    assert editor.program.payload() == cleaned.payload()
    assert len(window._sprite_undo) == before_undo + 1
    window.undo()
    flush()
    assert editor.program.payload() == before.payload()
    window.redo()
    flush()
    assert editor.program.payload() == cleaned.payload()
    path = tmp_path / "cleaned.5graft"
    save_project(path, window.project)
    assert load_project(path).active_track.sprite.program.payload() == cleaned.payload()


def test_blank_workspace_menu_offers_clean_up(window):
    reset(window)
    editor = window.code_panel
    stack = CodeStack(new_id(), 500, 500, EventHat(new_id()))
    editor.commit(Program([stack], [stack.id]))
    flush()
    point = QPoint(10, 10)
    assert editor.view.itemAt(point) is None
    captured = []

    class InspectMenu(QMenu):
        def exec(self, position):
            captured.extend(action.text() for action in self.actions())
            next(action for action in self.actions() if action.text() == "Clean up").trigger()

    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, editor.view.mapToGlobal(point))
    with patch("fivegraft.code_ui.QMenu", InspectMenu):
        editor.view.contextMenuEvent(event)
    assert set(captured) >= {"Clean up", "Paste"}
    assert editor.program.stacks[0].x == editor.program.stacks[0].y == 24


@pytest.mark.parametrize("kind,words,inputs", [
    ("length", ["length of"], ["value"]),
    ("extract", ["extract item", "to", "of"], ["number", "number", "value"]),
    ("convert", ["convert", "to"], ["value", "text_conversion"]),
    ("event", ["when"], ["event_mode", "number"]),
    ("go_to", ["position", "x", "y"], ["position_mode", "number", "number"]),
    ("var", ["var", "to"], ["variable_mode", "variable", "number"]),
    ("sound", ["sound", "from"], ["sound_mode", "number", "sound"]),
])
def test_full_previews_show_full_labels_and_default_inputs_while_compact_stays_short(window, kind, words, inputs):
    editor = window.code_panel
    window.settings.block_tray = "Full"
    editor.refresh_block_tray()
    flush()
    block = editor.palette_blocks[kind]
    full_width = block.width()
    assert [value for part, value in block.preview_parts if part == "label"] == words
    assert [value for part, value in block.preview_parts if part == "input"] == inputs
    assert not block.grab().isNull()
    window.settings.block_tray = "Compact"
    editor.refresh_block_tray()
    flush()
    assert not block.preview_parts
    assert block.width() < full_width
    window.settings.block_tray = "Full"
    editor.refresh_block_tray()
    flush()
    assert block.width() == full_width


def test_stage_sprite_divider_drags_and_preserves_size_during_refresh(window):
    splitter = window.stage_sprites_splitter
    handle = splitter.handle(1)
    assert splitter.widget(0) is window.preview
    assert splitter.widget(1) is window.sprites_panel
    initial = splitter.sizes()
    point = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseMove(handle, point - QPoint(0, 70))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point - QPoint(0, 70))
    flush()
    adjusted = splitter.sizes()
    assert adjusted[1] > initial[1] + 40
    assert adjusted[0] < initial[0] - 40
    browser_height = window.sprite_browser.height()
    window.sprite_search.setText("Sprite")
    window._apply_appearance()
    window.sprite_browser.refresh(window.project)
    flush()
    assert splitter.sizes() == adjusted
    assert window.sprite_browser.height() == browser_height
