from script_helpers import script_sound
import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QTransform
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QGraphicsDropShadowEffect
import pytest

from fivegraft.code import (Block, evaluate_sprite,
                            new_id)
from fivegraft.main_window import MainWindow
from fivegraft.animation import AudioClip
from fivegraft.settings import AppSettings
from test_sprite_playback import example


@pytest.fixture
def editor_window():
    app = QApplication.instance() or QApplication([])
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(example())
    window.show()
    app.processEvents()
    yield window
    with patch.object(window, "_confirm_unsaved", return_value=True):
        window.close()
    window.deleteLater()
    app.processEvents()


def flush():
    QApplication.processEvents()
    QApplication.processEvents()


@pytest.mark.parametrize("click_arrow", [False, True])
@pytest.mark.parametrize("hold_click", [False, True])
def test_costume_dropdown_opens_from_workspace_click(editor_window, click_arrow, hold_click):
    window = editor_window
    editor = window.code_panel
    window.editor_tabs.setCurrentWidget(editor)
    flush()
    block = editor.items[editor.program.stacks[0].commands[0].id]
    selector = block.input
    proxy = selector.graphicsProxyWidget()
    editor.view.ensureVisible(block)
    flush()
    local = QPointF(selector.width() - 6 if click_arrow else selector.width() / 2,
                    selector.height() / 2)
    point = editor.view.mapFromScene(proxy.mapToScene(local))
    target = window.windowHandle()
    window_point = editor.view.viewport().mapTo(window, point)
    QTest.mouseMove(target, window_point)
    QTest.mousePress(target, Qt.MouseButton.LeftButton, pos=window_point)
    if hold_click:
        QTest.qWait(150)
    assert not selector.view().isVisible()
    QTest.mouseRelease(target, Qt.MouseButton.LeftButton, pos=window_point)
    flush()
    assert selector.view().isVisible()
    assert editor.drag is None
    assert editor.selected_id is None
    assert not block.isSelected()
    history = len(window._sprite_undo)
    popup = selector.view().window()
    popup_proxy = popup.graphicsProxyWidget()
    index = selector.model().index(selector.findData(window.project.active_track.sprite.costumes[1].id), 0)
    row = selector.view().visualRect(index).center()
    popup_point = selector.view().viewport().mapTo(popup, row)
    choice = editor.view.mapFromScene(popup_proxy.mapToScene(QPointF(popup_point)))
    QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=choice)
    flush()
    assert not selector.view().isVisible()
    assert editor.program.stacks[0].commands[0].inputs["costume_id"] == selector.itemData(index.row())
    assert len(window._sprite_undo) == history + 1
    QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    flush()
    assert selector.view().isVisible()
    QTest.keyClick(selector.view(), Qt.Key.Key_Escape)
    assert not selector.view().isVisible()


@pytest.mark.parametrize("dismiss", ["escape", "select"])
def test_costume_popup_covers_other_blocks_and_restores_layer(editor_window, dismiss):
    window = editor_window
    editor = window.code_panel
    window.editor_tabs.setCurrentWidget(editor)
    flush()
    stack = editor.program.stacks[0]
    block = editor.items[stack.commands[0].id]
    other = editor.items[stack.commands[1].id]
    selector = block.input
    original_z = block.zValue()
    original_costume = selector.currentData()
    selector.showPopup()
    flush()
    popup = selector.view().window().graphicsProxyWidget()
    point = popup.sceneBoundingRect().center()
    # Place another block directly behind a menu entry to check scene hit order,
    # independently of the platform's popup placement and row height.
    other.setPos(point - QPointF(other.width / 2, other.height / 2))
    assert other.contains(other.mapFromScene(point))
    hit = editor.view.scene().itemAt(point, QTransform())
    assert hit is popup or popup.isAncestorOf(hit)
    if dismiss == "escape":
        QTest.keyClick(selector.view(), Qt.Key.Key_Escape)
    else:
        index = selector.model().index(1, 0)
        QTest.mouseClick(selector.view().viewport(), Qt.MouseButton.LeftButton,
                         pos=selector.view().visualRect(index).center())
    flush()
    assert not selector.view().isVisible()
    assert block.zValue() == original_z
    expected = original_costume if dismiss == "escape" else selector.itemData(1)
    assert editor.program.stacks[0].commands[0].inputs["costume_id"] == expected


def test_costume_popup_is_painted_when_style_adds_a_shadow(editor_window):
    window = editor_window
    editor = window.code_panel
    window.editor_tabs.setCurrentWidget(editor)
    flush()
    selector = editor.items[editor.program.stacks[0].commands[0].id].input
    popup = selector.view().window()
    # Windows 11 polishes the popup before it has a graphics proxy, installing
    # a widget shadow that stops the embedded popup from painting in the scene.
    shadow = QGraphicsDropShadowEffect(popup)
    shadow.setBlurRadius(3)
    shadow.setOffset(3, 3)
    popup.setGraphicsEffect(shadow)
    viewport = editor.view.viewport()
    point = editor.view.mapFromScene(selector.graphicsProxyWidget().mapToScene(QPointF(selector.rect().center())))
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
    flush()
    assert selector.view().isVisible()
    popup_proxy = popup.graphicsProxyWidget()
    choice_id = window.project.active_track.sprite.costumes[1].id
    index = selector.model().index(selector.findData(choice_id), 0)
    selector.model().setData(index, QColor("blue"), Qt.ItemDataRole.ForegroundRole)
    flush()
    row = selector.view().visualRect(index)
    row_origin = selector.view().viewport().mapTo(popup, row.topLeft())
    top_left = editor.view.mapFromScene(popup_proxy.mapToScene(QPointF(row_origin)))
    snapshot = viewport.grab().toImage()
    scale = snapshot.devicePixelRatio()
    # The second costume's blue name must actually appear in the workspace.
    assert any(snapshot.pixelColor(x, y).getRgb() == (0, 0, 255, 255)
               for y in range(round(top_left.y() * scale), round((top_left.y() + row.height()) * scale))
               for x in range(round(top_left.x() * scale), round((top_left.x() + row.width()) * scale)))
    choice = top_left + row.center() - row.topLeft()
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=choice)
    flush()
    assert not selector.view().isVisible()
    assert editor.program.stacks[0].commands[0].inputs["costume_id"] == choice_id


@pytest.mark.parametrize("edge", ["bottom", "right"])
@pytest.mark.parametrize("many_costumes", [False, True])
@pytest.mark.parametrize("zoom", [.25, 1])
def test_costume_popup_stays_reachable_at_workspace_edges(editor_window, edge, many_costumes, zoom):
    window = editor_window
    editor = window.code_panel
    if many_costumes:
        for _ in range(25):
            window.project.active_track.sprite.add_costume()
        window._sprite_edited()
    window.editor_tabs.setCurrentWidget(editor)
    flush()
    editor.view.set_zoom(zoom)
    block = editor.items[editor.program.stacks[0].commands[0].id]
    selector = block.input
    viewport = editor.view.viewport()
    # Pan before opening so the bounds cannot be assumed to start at (0, 0).
    editor.view.horizontalScrollBar().setValue(80)
    editor.view.verticalScrollBar().setValue(50)
    bounds = editor.view.mapToScene(viewport.rect()).boundingRect()
    # Keep other stacks out of the click path as the workspace width changes.
    for item in editor.items.values():
        if item is not block:
            item.setPos(bounds.left() - item.width - 20, bounds.top())
    block.setPos(bounds.topLeft() + QPointF(20, 20))
    if edge == "bottom":
        block.setY(bounds.bottom() - block.height)
    else:
        block.setX(bounds.right() - block.width + 8)
    history = len(window._sprite_undo)
    original = selector.currentData()
    point = editor.view.mapFromScene(selector.graphicsProxyWidget().mapToScene(QPointF(selector.rect().center())))
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
    flush()
    assert selector.view().isVisible()
    popup = selector.view().window()
    popup_proxy = popup.graphicsProxyWidget()
    assert bounds.contains(popup_proxy.sceneBoundingRect())
    assert editor.drag is None
    assert len(window._sprite_undo) == history
    # Scroll to an option even when the whole list is taller than the viewport.
    index = selector.model().index(selector.count() - 1, 0)
    selector.view().scrollTo(index)
    flush()
    row = selector.view().visualRect(index).center()
    popup_point = selector.view().viewport().mapTo(popup, row)
    choice = editor.view.mapFromScene(popup_proxy.mapToScene(QPointF(popup_point)))
    assert viewport.rect().contains(choice)
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=choice)
    flush()
    expected = selector.itemData(index.row())
    assert not selector.view().isVisible()
    assert editor.program.stacks[0].commands[0].inputs["costume_id"] == expected
    assert len(window._sprite_undo) == history + 1
    window.undo()
    flush()
    assert editor.program.stacks[0].commands[0].inputs["costume_id"] == original
    window.redo()
    flush()
    assert editor.program.stacks[0].commands[0].inputs["costume_id"] == expected


def test_looks_wait_palette_selectors_names_and_undo(editor_window):
    window = editor_window
    editor = window.code_panel
    window.editor_tabs.setCurrentWidget(editor)
    flush()
    sprite = window.project.active_track.sprite
    assert [editor.categories.item(i).text() for i in range(editor.categories.count())] == ["Animation", "Sound", "Control", "Booleans", "Reporters", "Arrays", "Variables", "Temporary", "Custom"]
    editor.set_category(0)
    assert all(not editor.palette_blocks[k].isHidden() for k in ("switch_costume", "graphics"))
    assert "show" not in editor.palette_blocks and "hide" not in editor.palette_blocks
    editor.set_category(2)
    assert not editor.palette_blocks["wait"].isHidden()
    stack = sprite.program.stacks[0]
    selector = editor.items[stack.commands[0].id].input
    assert isinstance(selector, QComboBox)
    assert [selector.itemText(i) for i in range(4)] == ["Next costume", "Previous costume", "Idle", "Blink"]
    assert all(not selector.itemIcon(selector.findData(c.id)).isNull() for c in sprite.costumes)
    for command in (stack.commands[4], stack.commands[6]):
        controls = editor.items[command.id].header.findChildren(QComboBox)
        assert len(controls) == 1 and controls[0].currentData() == command.inputs["mode"]
    history = len(window._sprite_undo)
    index = selector.findData(sprite.costumes[1].id)
    selector.setCurrentIndex(index)
    selector.activated.emit(index)
    flush()
    assert evaluate_sprite(sprite, 0).costume_id == sprite.costumes[1].id
    assert len(window._sprite_undo) == history + 1
    window.undo()
    flush()
    assert evaluate_sprite(window.project.active_track.sprite, 0).costume_id == sprite.costumes[0].id
    window.redo()
    flush()
    assert evaluate_sprite(window.project.active_track.sprite, 0).costume_id == sprite.costumes[1].id
    window.project.active_track.sprite.move_costume(sprite.costumes[1].id, -1)
    window.project.active_track.sprite.rename_costume(sprite.costumes[1].id, "Blink renamed")
    window._sprite_edited()
    flush()
    selector = editor.items[stack.commands[0].id].input
    assert selector.currentData() == sprite.costumes[1].id
    assert selector.currentText() == "Blink renamed"


def test_costume_field_caps_long_names_and_undo(editor_window):
    window = editor_window
    window.editor_tabs.setCurrentWidget(window.code_panel)
    sprite = window.project.active_track.sprite
    sprite.rename_costume(sprite.costumes[1].id, "A much longer costume name")
    window._sprite_edited()
    flush()
    editor = window.code_panel
    command = editor.program.stacks[0].commands[0]
    item = editor.items[command.id]
    selector = item.input
    original_index = selector.currentIndex()
    selector.setCurrentIndex(selector.findText("Previous costume"))
    maximum_width = selector.width()
    selector.setCurrentIndex(original_index)
    compact_width = item.width
    assert selector.width() < 120
    index = selector.findData(sprite.costumes[1].id)
    selector.setCurrentIndex(index)
    selector.activated.emit(index)
    flush()
    assert item.width > compact_width
    assert selector.width() == maximum_width
    assert selector.currentText() == "A much longer costume name"
    assert selector.width() < selector.fontMetrics().horizontalAdvance(selector.currentText())
    window.undo()
    flush()
    assert editor.items[command.id].width == compact_width


def test_new_block_variants_snap_detach_cancel_and_do_not_extend_when_detached(editor_window):
    window = editor_window
    editor = window.code_panel
    window.editor_tabs.setCurrentWidget(editor)
    flush()
    for kind in ("wait", "graphics", "switch_costume"):
        duration = window.project.duration_ticks
        editor.create_block(kind, QPointF(650, 600))
        flush()
        detached = editor.program.stacks[-1]
        command = detached.commands[0]
        assert isinstance(command, Block) and command.kind == kind and detached.event is None
        assert window.project.duration_ticks == duration
        point = editor.items[command.id].pos()
        before = editor.program.content()
        editor.begin_move(command.id, point)
        editor.preview_move(point + QPointF(60, 30))
        editor.cancel_move()
        assert editor.program.content() == before
        editor.select(command.id)
        editor.delete_selected()
        flush()


def test_playback_scrub_hover_end_and_hidden_hit_testing_keep_edit_selection(editor_window):
    window = editor_window
    project = window.project
    sprite = project.active_track.sprite
    selected = sprite.active_costume_id
    document = window.document
    project.mark_saved()
    for tick, expected in ((0, (255, 0, 0, 255)), (30, (0, 0, 255, 255)),
                           (40, (0, 0, 0, 0)), (80, (0, 0, 255, 255)),
                           (120, (0, 0, 255, 255)), (29, (255, 0, 0, 255))):
        window.seek(tick)
        assert window._stage_display().pixel(0, 0) == expected
        assert sprite.active_costume_id == selected and window.document is document
    window.seek(40)
    assert not window._pick_stage_sprite(0, 0)
    assert window.preview.selection_bounds is None
    cell = next(c for c, tick in window.timeline._costume_hover_ticks.items() if tick == 60)
    window.timeline.eventFilter(cell, QEvent(QEvent.Type.Enter))
    assert window._stage_display().pixel(0, 0) == (0, 0, 255, 255)
    window.timeline.eventFilter(cell, QEvent(QEvent.Type.Leave))
    assert not project.dirty
    # An explicit span click is allowed to change the editing costume.
    cell = next(c for c, tick in window.timeline._costume_hover_ticks.items() if tick == 0)
    cell.click()
    assert sprite.active_costume_id == sprite.costumes[0].id
    assert not project.dirty


def test_shortening_code_preserves_duration_and_playhead_with_undo_and_redo(editor_window):
    window = editor_window
    window.seek(120)
    project = window.project
    last_wait = project.active_track.sprite.program.stacks[0].commands[-1]
    history = len(window._sprite_undo)
    window.code_panel.edit_value(last_wait.id, 0)
    flush()
    assert project.active_track.duration_ticks == 61
    assert project.duration_ticks == project.playhead_tick == window._play_tick == 120
    assert len(window._sprite_undo) == history + 1
    window.undo()
    assert project.duration_ticks == project.playhead_tick == 120
    window.redo()
    assert project.duration_ticks == project.playhead_tick == 120
    assert project.active_track.duration_ticks == 61


def test_referenced_delete_is_explained_and_does_not_commit(editor_window):
    window = editor_window
    sprite = window.project.active_track.sprite
    before = window.project._content()
    history = len(window._sprite_undo)
    with patch("fivegraft.messages.QMessageBox.warning") as message:
        window.delete_costume()
    assert "Retarget or remove" in message.call_args.args[2]
    assert window.project._content() == before
    assert len(window._sprite_undo) == history


def test_audio_trim_volume_dialogs_are_undoable_and_preserve_range(editor_window):
    window = editor_window
    clip = AudioClip(new_id(), "audio/wav", b"x", 2000)
    window.project.add_sound(window.project.active_track.sprite, clip)
    with patch.object(window.audio, "sync"):
        window._sprite_edited()
        window.seek(250)
        history = len(window._sprite_undo)
        window.sounds_panel.trim.setValue(2000)
        assert window.project.duration_ticks == window._play_tick == 120
        assert len(window._sprite_undo) == history + 1
        window.undo()
        assert window.project.duration_ticks == 120
        window.sounds_panel.volume.setValue(55)
        assert window.project.active_track.sprite.sounds[0].volume == 55
        window.undo()
        assert window.project.active_track.sprite.sounds[0].volume == 100
