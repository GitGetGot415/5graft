from script_helpers import script_sound
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

import pytest
from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QImage, QMouseEvent, QPainter, QPalette, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMenu

from fivegraft.animation import AudioClip, new_id
from fivegraft.app import apply_app_font
from fivegraft.code import Block, MAX_POSITION, make_block
from script_helpers import evaluate_position
from fivegraft.block_registry import BLOCKS, PALETTE_KINDS, MATH_FUNCTIONS
from fivegraft.block_style import BLOCK_HEIGHT, HAT_HEIGHT, MIME_BLOCK, category_color, category, input_palette
from fivegraft.block_inputs import MathInput
from fivegraft.block_rows import AdjustmentButton
from fivegraft.main_window import MainWindow
from fivegraft.dialogs import SettingsDialog
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings
from test_code import moving_project, program, stack


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    apply_app_font(app)
    with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
        window = MainWindow(moving_project())
    window.show()
    window.editor_tabs.setCurrentWidget(window.code_panel)
    app.processEvents()
    yield window
    with patch.object(window, "_confirm_unsaved", return_value=True):
        window.close()
    app.processEvents()


def flush():
    QApplication.processEvents()


def reset(window):
    window.project.active_track.sprite.program = program()
    window._sprite_checkpoint = window.project.snapshot()
    window._sprite_undo.clear()
    window.project.mark_saved()
    window.code_panel.rebuild()


def test_theme_dictionary_controls_category_sources_and_custom_color(window):
    from fivegraft.appearance import DARK_COLORS
    from fivegraft.dialogs import SettingsDialog
    window.settings.appearance = "Dark"
    with patch.dict(DARK_COLORS["block_colors"], {"Variables": "primary", "Custom": "#123456"}):
        window._apply_appearance()
        assert category_color("Variables", window.theme) == QColor(DARK_COLORS["primary"])
        assert category_color("Custom", window.theme) == QColor("#123456")
        dialog = SettingsDialog(window.settings, window)
        dialog.appearance.setCurrentText("Custom")
        assert dialog.draft.custom_block_colors["Variables"]["source"] == "primary"
        assert dialog.draft.custom_block_colors["Custom"] == {"source": "custom", "color": "#123456"}
        dialog.close()


def test_category_colors_follow_presets_and_custom_sources(window):
    from fivegraft.block_registry import CATEGORIES
    from fivegraft.appearance import APPEARANCE_PRESETS
    settings = window.settings
    settings.custom_block_colors["Animation"] = {"source": "custom", "color": "#12345680"}
    for preset in ("Light", "Dark", "Midnight"):
        settings.appearance = preset
        window._apply_appearance()
        colors = APPEARANCE_PRESETS[preset]
        for name in CATEGORIES:
            source = colors["block_colors"][name]
            assert category_color(name, window.theme) == QColor(colors.get(source, source))
    settings.appearance = "Custom"
    settings.custom_block_colors["Sound"]["source"] = "secondary"
    settings.custom_block_colors["Control"]["source"] = "primary"
    window._apply_appearance()
    assert category_color("Animation", window.theme) == QColor(18, 52, 86, 128)
    assert category_color("Sound", window.theme) == QColor(settings.custom_secondary)
    assert category_color("Control", window.theme) == QColor(settings.custom_primary)


def test_font_switch_updates_existing_palette_and_workspace_block_fonts(window):
    editor = window.code_panel
    editor.rebuild()
    for filename, family in (("Roboto-Regular.ttf", "Roboto"), ("W95F.otf", "W95FA")):
        def accept_style(dialog):
            dialog.draft.font = filename
            return QDialog.DialogCode.Accepted

        with patch.object(SettingsDialog, "exec", accept_style):
            window.open_settings()
        QApplication.processEvents()
        assert editor.palette_blocks["wait"].font().family() == family
        simple = next(item for item in editor.items.values() if item.kind == "wait")
        rich = next(item for item in editor.items.values() if item.kind == "graphics")
        assert simple.input.font().family() == family
        assert rich.header.font().family() == family
        assert all(label.font().family() == family for label in rich.header.findChildren(QLabel))


def test_block_dropdown_menu_follows_settings_colors(window):
    editor = window.code_panel
    editor.rebuild()
    wait = next(item for item in editor.items.values() if item.kind == "wait").mode_input
    costume = next(item for item in editor.items.values() if item.kind == "switch_costume").input

    def accept_style(dialog):
        dialog.draft.appearance = "Custom"
        dialog.draft.custom_primary = "#21835A"
        dialog.draft.custom_secondary = "#C47A21"
        return QDialog.DialogCode.Accepted

    with patch.object(SettingsDialog, "exec", accept_style):
        window.open_settings()
    flush()

    for control, color in ((costume, "#21835A"), (wait, "#F0A000")):
        palette = control.view().palette()
        assert palette.color(QPalette.ColorRole.Highlight) == QColor(color)
        assert palette.color(QPalette.ColorRole.Base) == input_palette(control).base().color()
        assert control.view().viewport().palette().color(QPalette.ColorRole.Highlight) == QColor(color)


def test_block_text_follows_light_and_dark_category_colors(window):
    editor = window.code_panel
    editor.rebuild()
    animation = next(item for item in editor.items.values() if item.kind == "switch_costume")
    control = next(item for item in editor.items.values() if item.kind == "wait")
    graphics = next(item for item in editor.items.values() if item.kind == "graphics")

    for primary, secondary, primary_text, secondary_text in (
            ("#101010", "#F5F5F5", QColor("white"), QColor("black")),
            ("#F5F5F5", "#101010", QColor("black"), QColor("white"))):
        window.settings.appearance = "Custom"
        window.settings.custom_primary = primary
        window.settings.custom_secondary = secondary
        window.settings.custom_block_text = primary_text.name()
        window._apply_appearance()
        flush()
        for item, expected in ((animation, primary_text), (control, primary_text)):
            image = QImage(int(item.width), int(item.height), QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            item.paint(painter, None)
            painter.end()
            rect = item.label_rect.toAlignedRect()
            assert any(image.pixelColor(x, y) == expected
                       for x in range(rect.left(), rect.right())
                       for y in range(rect.top(), rect.bottom()))
        labels = graphics.header.findChildren(QLabel)
        assert labels
        assert all(label.palette().color(QPalette.ColorRole.WindowText) == primary_text
                   for label in labels)
        sound_preview = editor.palette_blocks["sound"]
        sound_image = sound_preview.grab().toImage()
        icon_left = sound_preview.label_padding + 3
        assert any(sound_image.pixelColor(x, y) == primary_text
                   for x in range(icon_left, icon_left + sound_preview.icon_space - 5)
                   for y in range(3, 3 + BLOCK_HEIGHT))


def test_block_adjustment_icon_contrasts_with_category_color(window):
    button = AdjustmentButton("+", window.code_panel, "Control")
    for background, foreground in (("#101010", QColor("white")),
                                   ("#F5F5F5", QColor("black"))):
        window.settings.appearance = "Custom"
        window.settings.custom_secondary = background
        window.settings.custom_block_text = foreground.name()
        window._apply_appearance()
        image = button.grab().toImage()
        assert image.pixelColor(7, 7) == foreground


def test_math_dropdown_fits_selected_operation(window):
    assert "round" not in PALETTE_KINDS
    node = make_block("math")
    control = MathInput(window.code_panel, node)
    control.fit_width()
    assert tuple(control.itemText(index) for index in range(control.count())) == MATH_FUNCTIONS
    assert not {"round", "round up", "round down", "exp", "10^", "mod"} & {
        control.itemText(index) for index in range(control.count())}
    compact = control.width()
    for function in ("ceiling", "random", "abs"):
        control.setCurrentIndex(control.findData(function))
        assert control.width() >= control.fontMetrics().horizontalAdvance(function) + 18
        assert (control.width() > compact) == (function != "abs")


def test_code_zoom_controls_wheel_fit_and_shortcuts_leave_code_unchanged(window):
    window.project.mark_saved()
    editor = window.code_panel
    view = editor.view
    before = editor.program.content()
    canvas_zoom = window.canvas.zoom
    history = len(window._sprite_undo)
    QTest.mouseClick(editor.zoom_in_button, Qt.MouseButton.LeftButton)
    assert view.zoom == 1.25
    assert editor.zoom_label.text() == "125%"
    window._zoom_in()
    assert view.zoom == 1.5
    assert window.canvas.zoom == canvas_zoom
    anchor = QPoint(120, 110)
    position = view.mapToScene(anchor)
    event = QWheelEvent(QPointF(anchor), QPointF(view.viewport().mapToGlobal(anchor)),
                        QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(view.viewport(), event)
    assert view.zoom == 2
    assert (view.mapToScene(anchor) - position).manhattanLength() < 2
    view.set_zoom(999)
    assert view.zoom == 4
    view.set_zoom(.001)
    assert view.zoom == .25
    QTest.mouseClick(editor.fit_button, Qt.MouseButton.LeftButton)
    visible = view.mapToScene(view.viewport().rect()).boundingRect().adjusted(-2, -2, 2, 2)
    assert all(visible.contains(item.sceneBoundingRect()) for item in editor.items.values())
    assert editor.program.content() == before
    assert len(window._sprite_undo) == history
    assert not window.project.dirty
    window.editor_tabs.setCurrentWidget(window.editor_panel)
    previous = view.zoom
    window._zoom_out()
    assert view.zoom == previous
    assert window.canvas.zoom < canvas_zoom


@pytest.mark.parametrize("zoom", [.5, 2])
def test_zoomed_pointer_drag_commits_scene_coordinates(window, zoom):
    editor = window.code_panel
    source = editor.program.stacks[0]
    source.x, source.y = 300, 300
    editor.rebuild()
    view = editor.view
    view.set_zoom(zoom)
    view._center_with_space(QPointF(350, 300))
    origin = editor.items[source.event.id].pos() + QPointF(12, 30)
    start = view.mapFromScene(origin)
    end = start + QPoint(round(40 * zoom), round(20 * zoom))
    viewport = view.viewport()
    history = len(window._sprite_undo)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    flush()
    assert (editor.program.stacks[0].x, editor.program.stacks[0].y) == (340, 320)
    assert len(window._sprite_undo) == history + 1
    assert view.zoom == zoom


def test_code_background_follows_appearance_without_changing_project(window):
    editor = window.code_panel
    before = window.project._content()
    assert not hasattr(editor, "background_button")
    for appearance in ("Light", "Dark", "Midnight", "Custom"):
        window.settings.appearance = appearance
        if appearance == "Custom":
            window.settings.custom_background = "#5518597A"
        window._apply_appearance()
        assert editor.view.palette().base().color() == window.theme.code_background
    assert window.project._content() == before


@pytest.mark.parametrize("single,cancel", [(False, False), (True, False), (False, True)])
def test_high_zoom_drag_at_workspace_edges_keeps_camera_stationary(window, single, cancel):
    editor = window.code_panel
    source = editor.program.stacks[0]
    source.x, source.y = 300, 300
    editor.rebuild()
    view = editor.view
    view.set_zoom(4)
    block_id = source.commands[0].id if single else source.event.id
    origin = QPointF(editor.items[block_id].pos())
    grip = origin + QPointF(12, 16 if single else 30)
    view._center_with_space(grip)
    flush()
    viewport = view.viewport()
    center = view.mapToScene(viewport.rect().center())
    before = editor.program.content()
    history = len(window._sprite_undo)
    start = view.mapFromScene(grip)
    modifiers = Qt.KeyboardModifier.ControlModifier if single else Qt.KeyboardModifier.NoModifier
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, modifiers, start)
    middle = viewport.rect().center()
    for end in (QPoint(5, middle.y()), QPoint(viewport.width() - 5, middle.y()),
                QPoint(middle.x(), 5), QPoint(middle.x(), viewport.height() - 5),
                start + QPoint(400, 160)):
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, modifiers)
        QApplication.sendEvent(viewport, event)
        flush()
        assert view.mapToScene(viewport.rect().center()) == center
    if cancel:
        QTest.keyClick(view, Qt.Key.Key_Escape)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    flush()
    assert view.mapToScene(viewport.rect().center()) == center
    assert view.zoom == 4
    if cancel:
        assert editor.program.content() == before
        assert len(window._sprite_undo) == history
    else:
        assert editor.items[block_id].pos() == origin + QPointF(100, 40)
        assert len(window._sprite_undo) == history + 1


def test_rebuild_preserves_camera_in_zoom_created_navigation_space(window):
    view = window.code_panel.view
    view.set_zoom(.25)
    view._center_with_space(QPointF(-200, -100))
    view.set_zoom(4)
    flush()
    before = view.mapToScene(view.viewport().rect().center())
    window.code_panel.program.stacks[0].x += 20
    window.code_panel.rebuild()
    flush()
    assert view.mapToScene(view.viewport().rect().center()) == before


@pytest.mark.parametrize("kind", ["event", "set_x", "repeat", "if", "add"])
@pytest.mark.parametrize("zoom", [.5, 4])
def test_palette_drag_previews_workspace_geometry_and_cleans_up(window, kind, zoom):
    reset(window)
    editor = window.code_panel
    view = editor.view
    view.set_zoom(zoom)
    viewport = view.viewport()
    mime = QMimeData()
    mime.setData(MIME_BLOCK, kind.encode())
    start = QPoint(60, 50)
    end = QPoint(100, 80)
    before = editor.program.content()
    sockets, targets = editor.sockets, editor.targets
    history = len(window._sprite_undo)
    def enter():
        event = QDragEnterEvent(start, Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)
        assert event.isAccepted()
    enter()
    preview = editor.palette_preview[1]
    assert not preview.pixmap().isNull()
    assert preview.pos() == view.mapToScene(start)
    assert preview.pixmap().devicePixelRatioF() == zoom * editor.devicePixelRatioF()
    assert editor.sockets is sockets and editor.targets is targets
    assert editor.program.content() == before and len(window._sprite_undo) == history
    move = QDragMoveEvent(end, Qt.DropAction.CopyAction, mime,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, move)
    assert editor.palette_preview[1] is preview
    assert preview.pos() == view.mapToScene(end)
    assert not viewport.grab().isNull()
    QApplication.sendEvent(viewport, QDragLeaveEvent())
    assert editor.palette_preview is None
    assert editor.program.content() == before
    enter()
    preview_size = editor.palette_preview[1].boundingRect().size()
    drop = QDropEvent(QPointF(end), Qt.DropAction.CopyAction, mime,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, drop)
    assert editor.palette_preview is None
    flush()
    assert len(window._sprite_undo) == history + 1
    item = next(iter(editor.items.values()))
    assert abs(item.boundingRect().width() - preview_size.width()) <= 2 / zoom
    assert abs(item.boundingRect().height() - preview_size.height()) <= 2 / zoom


def test_palette_drop_snap_and_undo(window):
    reset(window)
    editor = window.code_panel
    mime = QMimeData()
    mime.setData(MIME_BLOCK, b"event")
    view = editor.view
    position = view.mapFromScene(QPointF(40, 40))
    enter = QDragEnterEvent(position, Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(view.viewport(), enter)
    drop = QDropEvent(QPointF(position), Qt.DropAction.CopyAction, mime,
                     Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(view.viewport(), drop)
    flush()
    assert drop.isAccepted()
    assert len(editor.program.stacks) == 1
    hat = editor.program.stacks[0]
    target = QPointF(hat.x, hat.y + HAT_HEIGHT)
    assert editor.show_insertion(target) is not None
    assert editor.insertion is not None
    editor.create_block("change_x", target)
    flush()
    assert len(editor.program.stacks) == 1
    assert [c.kind for c in editor.program.stacks[0].commands] == ["change_x"]
    assert len(window._sprite_undo) == 2
    window.undo()
    flush()
    assert not editor.program.stacks[0].commands
    window.redo()
    flush()
    assert editor.program.stacks[0].commands[0].inputs["value"] == 10


@pytest.mark.parametrize("hat,index", [(True, 1), (False, 0), (True, -1)])
def test_ctrl_drag_extracts_one_block_and_undo_restores(window, hat, index):
    reset(window)
    editor = window.code_panel
    if hat:
        editor.create_block("event", QPointF(40, 40))
        flush()
    for i, kind in enumerate(("set_x", "change_x", "set_y")):
        editor.create_block(kind, QPointF(40, 40 + (HAT_HEIGHT if hat else 0) + BLOCK_HEIGHT * i))
        flush()
    source = editor.program.stacks[0]
    ids = [c.id for c in source.commands]
    block_id = source.event.id if index == -1 else ids[index]
    before = editor.program.content()
    history = len(window._sprite_undo)
    item = editor.items[block_id]
    origin = QPointF(item.pos())
    grip = editor.view.mapFromScene(origin + QPointF(10, 15))
    viewport = editor.view.viewport()
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, grip)
    assert editor.drag["single"]
    assert set(editor.drag["positions"]) == {block_id}
    editor.preview_move(editor.drag["press"] + QPointF(250, 150))
    assert editor.program.content() == before
    QTest.keyClick(editor.view, Qt.Key.Key_Escape)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=grip)
    assert editor.items[block_id].pos() == origin
    assert len(window._sprite_undo) == history
    editor.begin_move(block_id, origin, single=True)
    editor.finish_move(origin + QPointF(250, 150))
    flush()
    assert len(editor.program.stacks) == 2
    if index == -1:
        assert not editor.program.stacks[0].commands
        assert editor.program.stacks[0].event.id == block_id
        assert editor.program.stacks[1].event is None
        assert [c.id for c in editor.program.stacks[1].commands] == ids
    else:
        assert [c.id for c in editor.program.stacks[0].commands] == [n for n in ids if n != block_id]
        assert [c.id for c in editor.program.stacks[1].commands] == [block_id]
    assert len(window._sprite_undo) == history + 1
    after = editor.program.content()
    window.undo()
    flush()
    assert editor.program.content() == before
    window.redo()
    flush()
    assert editor.program.content() == after


def test_ctrl_drag_down_same_stack_adjusts_insertion_index(window):
    reset(window)
    editor = window.code_panel
    editor.create_block("event", QPointF(40, 40))
    flush()
    for i, kind in enumerate(("set_x", "change_x", "set_y", "change_y")):
        editor.create_block(kind, QPointF(40, 40 + HAT_HEIGHT + BLOCK_HEIGHT * i))
        flush()
    source = editor.program.stacks[0]
    ids = [c.id for c in source.commands]
    target = next(t[2] for t in editor.targets if t[:2] == (source.id, 3))
    editor.begin_move(ids[0], editor.items[ids[0]].pos(), single=True)
    editor.finish_move(target)
    flush()
    assert [c.id for c in editor.program.stacks[0].commands] == [ids[1], ids[2], ids[0], ids[3]]
    window.project.validate()


@pytest.mark.parametrize("single,hat", [(False, False), (True, False), (False, True)])
def test_drop_never_paints_restored_origin_before_deferred_rebuild(window, single, hat):
    editor = window.code_panel
    source = editor.program.stacks[0]
    block_id = source.event.id if hat else source.commands[0].id
    origin = QPointF(editor.items[block_id].pos())
    destination = origin + QPointF(400, 200)
    painted_positions = []

    class PaintObserver(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Paint:
                painted_positions.append(QPointF(editor.items[block_id].pos()))
            return False

    observer = PaintObserver()
    editor.view.viewport().installEventFilter(observer)
    editor.begin_move(block_id, origin, single=single)
    editor.preview_move(destination)
    flush()
    painted_positions.clear()
    commit = editor.commit

    def commit_with_repaint(program):
        # Reproduce a paint during drop processing, before the queued rebuild.
        editor.view.viewport().repaint()
        commit(program)

    with patch.object(editor, "commit", side_effect=commit_with_repaint):
        editor.finish_move(destination)
    assert origin not in painted_positions
    flush()
    assert editor.view.updatesEnabled()
    assert editor.items[block_id].pos() == destination
    editor.view.viewport().repaint()
    assert painted_positions and all(position == destination for position in painted_positions)
    editor.view.viewport().removeEventFilter(observer)


def test_suffix_detach_attach_stack_move_and_cancel(window):
    reset(window)
    editor = window.code_panel
    editor.create_block("event", QPointF(40, 40))
    flush()
    for index, kind in enumerate(("set_x", "change_x", "set_y")):
        editor.create_block(kind, QPointF(40, 40 + HAT_HEIGHT + BLOCK_HEIGHT * index))
        flush()
    original_stack = editor.program.stacks[0]
    ids = [c.id for c in original_stack.commands]
    origin = editor.items[ids[1]].pos()
    before = editor.program.content()
    history = len(window._sprite_undo)
    editor.begin_move(ids[1], origin)
    editor.preview_move(origin + QPointF(100, 200))
    assert editor.program.content() == before
    assert len(window._sprite_undo) == history
    QTest.keyClick(editor.view, Qt.Key.Key_Escape)
    assert editor.items[ids[1]].pos() == origin
    assert editor.program.content() == before
    editor.begin_move(ids[1], origin)
    editor.finish_move(origin + QPointF(100, 200))
    flush()
    assert len(editor.program.stacks) == 2
    assert [c.id for c in editor.program.stacks[0].commands] == ids[:1]
    assert [c.id for c in editor.program.stacks[1].commands] == ids[1:]
    assert len(window._sprite_undo) == history + 1
    origin = editor.items[ids[1]].pos()
    target = editor.items[ids[0]].pos() + QPointF(0, BLOCK_HEIGHT)
    editor.begin_move(ids[1], origin)
    editor.finish_move(target)
    flush()
    assert len(editor.program.stacks) == 1
    assert [c.id for c in editor.program.stacks[0].commands] == ids
    order = list(editor.program.execution_order)
    hat_id = editor.program.stacks[0].event.id
    origin = editor.items[hat_id].pos()
    editor.begin_move(hat_id, origin)
    editor.finish_move(origin + QPointF(30, 20))
    flush()
    assert editor.program.execution_order == order
    assert (editor.program.stacks[0].x, editor.program.stacks[0].y) == (70, 60)
    assert editor.snap_target(target, hat=True) is None


@pytest.mark.parametrize("kind", ["suffix", "hat", "detached"])
def test_drag_back_to_palette_deletes_dragged_group_and_undo_restores(window, kind):
    reset(window)
    editor = window.code_panel
    if kind != "detached":
        editor.create_block("event", QPointF(40, 40))
        flush()
    y = 40 + (HAT_HEIGHT if kind != "detached" else 0)
    for i, command in enumerate(("set_x", "change_y", "wait")):
        editor.create_block(command, QPointF(40, y + i * BLOCK_HEIGHT))
        flush()
    stack = editor.program.stacks[0]
    block_id = (stack.event.id if kind == "hat" else
                stack.commands[1 if kind == "suffix" else 0].id)
    before = editor.program.content()
    history = len(window._sprite_undo)
    viewport = editor.view.viewport()
    origin = editor.view.mapFromScene(editor.items[block_id].pos() + QPointF(12, 16))
    drop_global = editor.palette_scroll.viewport().mapToGlobal(editor.palette_scroll.viewport().rect().center())
    drop = viewport.mapFromGlobal(drop_global)

    def drag_to_palette():
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=origin)
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(drop), QPointF(drop_global),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)

    drag_to_palette()
    assert editor.palette_title.text() == "Release to delete"
    assert editor.drag_overlay.isVisible()
    assert editor.drag_overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    item = editor.items[block_id]
    sample = editor.view.mapFromScene(item.pos() + QPointF(4, item.height - 6))
    sample = viewport.mapTo(editor, sample)
    # Check the composed editor image: the dragged block must cover the
    # palette itself, not just have a higher Z value inside the scene.
    assert editor.grab().toImage().pixelColor(sample) == category_color(category(item.kind), window.theme)
    assert editor.program.content() == before
    assert len(window._sprite_undo) == history
    QTest.keyClick(editor.view, Qt.Key.Key_Escape)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=drop)
    assert editor.program.content() == before
    assert editor.palette_title.text() == "Animation"
    assert not editor.drag_overlay.isVisible()
    drag_to_palette()
    dragged_ids = tuple(editor.drag["positions"])
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=drop)
    # The scene rebuild is deferred. Deleted blocks must already be hidden
    # on release, rather than flashing back at their original positions.
    assert not editor.drag_overlay.isVisible()
    assert all(block_id not in editor.items or not editor.items[block_id].isVisible()
               for block_id in dragged_ids)
    flush()
    if kind == "suffix":
        assert [c.kind for c in editor.program.stacks[0].commands] == ["set_x"]
    else:
        assert editor.program.stacks == []
        assert editor.program.execution_order == []
    assert len(window._sprite_undo) == history + 1
    assert editor.palette_title.text() == "Animation"
    assert not editor.drag_overlay.isVisible()
    after = editor.program.content()
    window.undo()
    flush()
    assert editor.program.content() == before
    window.redo()
    flush()
    assert editor.program.content() == after


def test_real_workspace_pointer_drag_commits_once(window):
    editor = window.code_panel
    hat = editor.program.stacks[0].event.id
    # The sample stacks overlap; move the first stack into an unoccupied area.
    editor.program.stacks[0].x, editor.program.stacks[0].y = 10, 180
    editor.rebuild()
    origin = editor.items[hat].pos() + QPointF(12, 30)
    viewport = editor.view.viewport()
    start = editor.view.mapFromScene(origin)
    end = start + QPoint(45, 30)
    history = len(window._sprite_undo)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)
    assert len(window._sprite_undo) == history
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    flush()
    assert len(window._sprite_undo) == history + 1
    assert (editor.program.stacks[0].x, editor.program.stacks[0].y) == (55, 210)


def test_numeric_edit_enter_escape_delete_and_single_history(window):
    editor = window.code_panel
    command_id = editor.program.stacks[0].commands[0].id
    control = editor.items[command_id].input
    history = len(window._sprite_undo)
    control.setFocus()
    control.selectAll()
    QTest.keyClicks(control, "123")
    assert editor.program.stacks[0].commands[0].inputs["value"] == 10
    assert len(window._sprite_undo) == history
    QTest.keyClick(control, Qt.Key.Key_Escape)
    flush()
    assert editor.program.stacks[0].commands[0].inputs["value"] == 10
    control.setFocus()
    control.selectAll()
    QTest.keyClicks(control, "-32")
    QTest.keyClick(control, Qt.Key.Key_Return)
    flush()
    assert editor.program.stacks[0].commands[0].inputs["value"] == -32
    assert len(window._sprite_undo) == history + 1
    assert editor.items[command_id].input is control
    assert control.hasFocus()
    control = editor.items[command_id].input
    control.setFocus()
    control.selectAll()
    QTest.keyClick(control, Qt.Key.Key_Delete)
    assert len(editor.program.stacks) == 3
    QTest.keyClick(control, Qt.Key.Key_Escape)
    flush()
    assert editor.program.stacks[0].commands[0].inputs["value"] == -32


def test_number_field_fits_typing_cancel_and_undo(window):
    editor = window.code_panel
    command = editor.program.stacks[0].commands[0]
    item = editor.items[command.id]
    control = item.input
    compact_width = item.width
    assert control.width() < 60
    control.setFocus()
    control.selectAll()
    QTest.keyClicks(control, str(-MAX_POSITION))
    assert command.inputs["value"] == 10
    assert item.width > compact_width
    assert control.width() >= control.fontMetrics().horizontalAdvance(control.text()) + 12
    QTest.keyClick(control, Qt.Key.Key_Escape)
    flush()
    assert item.width == compact_width
    editor.edit_value(command.id, -MAX_POSITION)
    flush()
    expanded_width = item.width
    assert expanded_width > compact_width
    assert editor.items[command.id].input is control
    window.undo()
    flush()
    assert editor.items[command.id].width == compact_width
    window.redo()
    flush()
    assert editor.items[command.id].width == expanded_width


@pytest.mark.parametrize("kind, number", [("event", "0"), ("event", "1"),
    ("event", "120"), ("event", "2147483527"), ("wait", "0"),
    ("wait", "12"), ("wait", "120"), ("wait", "2147483647"), ("set_x", "-12345")])
def test_numeric_inputs_leave_room_for_all_digits_and_cursor(window, kind, number):
    from PySide6.QtGui import QFontMetricsF
    from PySide6.QtWidgets import QStyle, QStyleOptionFrame

    editor = window.code_panel
    if kind == "event":
        node = editor.program.stacks[0].event
    else:
        node = next(command for command in editor.program.stacks[0].commands if command.kind == kind)
    control = editor.items[node.id].input
    edit = control.lineEdit()

    def assert_text_fits():
        flush()
        option = QStyleOptionFrame()
        edit.initStyleOption(option)
        contents = edit.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, edit)
        margins = edit.textMargins()
        # QLineEdit reserves two pixels on each side internally. The cursor
        # needs additional space so focusing the field does not scroll digits.
        available = contents.width() - margins.left() - margins.right() - 4
        metrics = QFontMetricsF(edit.font(), edit)
        ink_width = max(metrics.horizontalAdvance(number), metrics.boundingRect(number).width())
        assert available >= ink_width + 2

    editor.edit_value(node.id, int(number))
    assert_text_fits()
    control.setFocus()
    control.selectAll()
    QTest.keyClicks(control, number)
    for position in (0, len(number)):
        edit.setCursorPosition(position)
        assert_text_fits()
    # Insets can differ with native style, theme, or display scaling. Resizing
    # must account for the inner text editor as well as the spin-box frame.
    edit.setTextMargins(3, 0, 5, 0)
    control.fit_width()
    assert_text_fits()


def test_delete_reconnects_neighbors_hat_and_detached_stack(window):
    editor = window.code_panel
    last = editor.program.stacks[-1]
    first_id, second_id = [c.id for c in last.commands]
    editor.select(first_id)
    editor.view.setFocus()
    QTest.keyClick(editor.view, Qt.Key.Key_Delete)
    flush()
    assert [c.id for c in editor.program.stacks[-1].commands] == [second_id]
    editor.select(editor.program.stacks[-1].event.id)
    editor.delete_selected()
    flush()
    assert len(editor.program.stacks) == 2
    editor.create_block("set_x", QPointF(400, 300))
    flush()
    assert len(editor.program.stacks) == 3
    editor.delete_selected(whole_stack=True)
    flush()
    assert len(editor.program.stacks) == 2


def context_action(editor, point, label, *, enabled=True):
    position = editor.view.mapFromScene(point)
    viewport = editor.view.viewport()
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position, viewport.mapToGlobal(position))

    def choose(menu, *_args):
        action = next(action for action in menu.actions() if action.text() == label)
        assert action.isEnabled() == enabled
        if enabled:
            action.trigger()

    class ActionMenu(QMenu):
        def exec(self, *_args):
            choose(self)

    with patch("fivegraft.code_ui.QMenu", ActionMenu), patch("fivegraft.nested_code_ui.QMenu", ActionMenu):
        QApplication.sendEvent(viewport, event)
    assert event.isAccepted()
    flush()


def test_context_copy_paste_snapshot_and_duplicate_history(window):
    reset(window)
    editor = window.code_panel
    context_action(editor, QPointF(400, 300), "Paste", enabled=False)
    editor.create_block("event", QPointF(40, 40))
    flush()
    editor.create_block("change_x", QPointF(40, 40 + HAT_HEIGHT))
    flush()
    source = editor.program.stacks[0]
    before = editor.program.content()
    original_ids = set(editor.program.ids())
    history = len(window._sprite_undo)
    window.project.mark_saved()
    context_action(editor, QPointF(50, 70), "Copy")
    assert editor.program.content() == before
    assert len(window._sprite_undo) == history
    assert not window.project.dirty
    context_action(editor, QPointF(50, 70), "Duplicate")
    duplicate = editor.program.stacks[-1]
    assert duplicate.event.tick == source.event.tick
    assert duplicate.commands[0].inputs["value"] == source.commands[0].inputs["value"]
    assert (duplicate.x, duplicate.y) != (source.x, source.y)
    assert len(window._sprite_undo) == history + 1
    assert len(set(editor.program.ids())) == len(list(editor.program.ids()))
    duplicated = editor.program.content()
    window.undo()
    flush()
    assert editor.program.content() == before
    window.redo()
    flush()
    assert editor.program.content() == duplicated
    editor.edit_value(source.commands[0].id, 99)
    flush()
    context_action(editor, QPointF(400, 300), "Paste")
    pasted = editor.program.stacks[-1]
    assert (pasted.x, pasted.y) == (400, 300)
    assert pasted.commands[0].inputs["value"] == 10
    assert pasted.id not in original_ids
    assert pasted.event.id not in original_ids
    assert pasted.commands[0].id not in original_ids
    saved = editor.program.content()
    window.undo()
    flush()
    assert len(editor.program.stacks) == 2
    window.redo()
    flush()
    assert editor.program.content() == saved


def test_copy_suffix_paste_between_blocks_and_repeat(window):
    reset(window)
    editor = window.code_panel
    editor.create_block("event", QPointF(40, 40))
    flush()
    for index, kind in enumerate(("set_x", "wait", "graphics")):
        editor.create_block(kind, QPointF(40, 40 + HAT_HEIGHT + index * BLOCK_HEIGHT))
        flush()
    source = editor.program.stacks[0]
    editor.select(source.commands[1].id)
    editor.copy_selected()
    editor.select(source.commands[0].id)
    editor.duplicate_selected()
    flush()
    assert editor.program.stacks[-1].event is None
    assert [c.kind for c in editor.program.stacks[-1].commands] == ["set_x", "wait", "graphics"]
    # Duplicate leaves the copied suffix available. Pasting at a connection
    # inserts the whole suffix and preserves both neighboring blocks.
    point = QPointF(40, 40 + HAT_HEIGHT + BLOCK_HEIGHT)
    history = len(window._sprite_undo)
    context_action(editor, point + QPointF(10, -5), "Paste")
    assert [c.kind for c in editor.program.stacks[0].commands] == ["set_x", "wait", "graphics", "wait", "graphics"]
    assert len(window._sprite_undo) == history + 1
    editor.paste_blocks(QPointF(500, 400))
    flush()
    pasted = editor.program.stacks[-1]
    assert pasted.event is None
    assert [c.kind for c in pasted.commands] == ["wait", "graphics"]
    assert len(set(editor.program.ids())) == len(list(editor.program.ids()))
    window.project.validate()


@pytest.mark.parametrize("matching_name", [True, False])
def test_copy_to_another_sprite_remaps_costumes_and_saves(window, tmp_path, matching_name):
    editor = window.code_panel
    source_track = window.project.active_track
    source = source_track.sprite.program.stacks[0]
    source.commands.append(Block(new_id(), "switch_costume", {"costume_id": source_track.sprite.active_costume_id}))
    editor.rebuild()
    editor.select(source.event.id)
    editor.copy_selected()
    source_content = editor.program.content()
    window.duplicate_sprite()
    flush()
    destination = window.project.active_track.sprite
    matching_id = destination.active_costume_id
    if not matching_name:
        destination.active_costume.name = "Different costume"
    destination.add_costume()
    expected_costume = matching_id if matching_name else destination.active_costume_id
    reset(window)
    history = len(window._sprite_undo)
    editor.paste_blocks(QPointF(400, 300))
    flush()
    pasted = editor.program.stacks[0]
    assert pasted.event.tick == source.event.tick
    assert pasted.commands[-1].inputs["costume_id"] == expected_costume
    assert source_track.sprite.program.content() == source_content
    assert set(editor.program.ids()).isdisjoint(source_track.sprite.program.ids())
    assert len(window._sprite_undo) == history + 1
    window.project.validate()
    saved = editor.program.content()
    window.undo()
    flush()
    assert not editor.program.stacks
    window.redo()
    flush()
    assert editor.program.content() == saved
    path = tmp_path / "pasted.5graft"
    save_project(path, window.project)
    assert load_project(path).active_track.sprite.program.content() == saved


def test_paste_rejected_at_stack_limit_is_atomic(window):
    editor = window.code_panel
    editor.select(editor.program.stacks[0].event.id)
    editor.copy_selected()
    before = editor.program.content()
    history = len(window._sprite_undo)
    with patch("fivegraft.code.MAX_STACKS", len(editor.program.stacks)), \
            patch("fivegraft.messages.QMessageBox.warning") as warning:
        editor.paste_blocks(QPointF(400, 300))
    flush()
    warning.assert_called_once()
    assert editor.program.content() == before
    assert len(window._sprite_undo) == history


def test_row_switch_audio_selection_playback_refresh_and_saved_layout(window, tmp_path):
    editor = window.code_panel
    source_id = window.project.active_visual_track_id
    block_id = editor.program.stacks[0].event.id
    editor.select(block_id)
    editor.view.horizontalScrollBar().setValue(100)
    editor.categories.setCurrentRow(1)
    original = editor.items[block_id]
    window.seek(17)
    window._refresh()
    flush()
    assert editor.items[block_id] is original
    assert editor.view.horizontalScrollBar().value() == 100
    window.duplicate_sprite()
    flush()
    assert block_id not in editor.items
    source = window.project.track(source_id)
    window._select_costume(source_id, source.sprite.active_costume_id, 17)
    flush()
    assert editor.selected_id == block_id
    assert editor.view.horizontalScrollBar().value() == 100
    clip = AudioClip(new_id(), "audio/wav", b"RIFF", 1000)
    window.project.add_sound(source.sprite, clip)
    window._refresh_sprite_ui()
    window._show_sound(source_id, clip.id)
    flush()
    assert window.project.active_visual_track_id == source_id
    assert source.name in editor.name_label.text()
    assert editor.categories.currentRow() == 1
    path = tmp_path / "layout.5graft"
    save_project(path, window.project)
    payload = editor.program.content()
    with patch.object(window.audio, "sync"), patch.object(window, "_save_settings_quietly"):
        window._replace_project(load_project(path), path)
        flush()
    assert editor.program.content() == payload
    assert not window.project.dirty


@pytest.mark.parametrize("absolute", [False, True])
def test_stage_drag_translates_path_preview_cancel_and_history(window, absolute, tmp_path):
    sprite = window.project.active_track.sprite
    sprite.program = program(stack(0, ("set_x", 10), ("set_y", 20)), stack(5, ("set_x", 40) if absolute else ("change_x", 30), ("change_y", -5)))
    sprite.program.stacks[1].commands += [Block(new_id(), "graphics", {"mode": "show", "effect": "color", "value": 0}), Block(new_id(), "switch_costume", {"costume_id": sprite.active_costume_id}), Block(new_id(), "wait", {"ticks": 120})]
    window._sprite_checkpoint = window.project.snapshot()
    window.project.mark_saved()
    window.seek(10)
    assert window.preview.selection_bounds[:2] == (40, 15)
    assert window._pick_stage_sprite(41, 16)
    before = window.project._content()
    history = len(window._sprite_undo)
    window._preview_stage_move(15, 10)
    assert window.project._content() == before
    assert window._stage_drag["position"] == (55, 25)
    assert window._stage_display().pixel(55, 25)[3] == 255
    assert len(window._sprite_undo) == history
    window._finish_stage_move(False)
    assert window.project._content() == before
    assert window.preview.selection_bounds[:2] == (40, 15)
    assert window._pick_stage_sprite(40, 15)
    window._preview_stage_move(15, 10)
    window._finish_stage_move(True)
    assert (sprite.x, sprite.y) == (25, 30)
    assert evaluate_position(sprite, 10) == (55, 25)
    assert sprite.program.stacks[2].commands[0].inputs["value"] == (55 if absolute else 30)
    assert len(window._sprite_undo) == history + 1
    window.undo()
    assert window.project._content() == before
    assert not window.project.dirty
    window.redo()
    assert evaluate_position(window.project.active_track.sprite, 10) == (55, 25)
    path = tmp_path / "drag.5graft"
    save_project(path, window.project)
    assert evaluate_position(load_project(path).active_track.sprite, 10) == (55, 25)


def test_playback_skips_events_end_preview_replay_and_workspace_stable(window):
    editor = window.code_panel
    before = window.project._content()
    window.project.mark_saved()
    first = editor.items[editor.program.stacks[0].event.id]
    with patch.object(window, "_play_clock") as clock:
        clock.elapsed.return_value = 200  # Tick 24 skips both 13 and 17.
        window.toggle_play()
        window._play_step()
        assert window.preview.selection_bounds[:2] == (37, 15)
        window.stop_playback()
        window.seek(0)
        assert window.preview.selection_bounds[:2] == (15, 20)
        window.seek(window.project.duration_ticks)
        assert window.preview.selection_bounds[:2] == (37, 15)
        window.toggle_play()
        assert window._play_tick == 0
        window.stop_playback()
    flush()
    assert editor.items[first.block_id] is first
    assert window.project._content() == before
    assert not window.project.dirty


def test_event_preserves_project_range_and_start_only_numeric_edit(window):
    editor = window.code_panel
    event_id = editor.program.stacks[0].event.id
    old_duration = window.project.duration_ticks
    editor.edit_value(event_id, old_duration)
    flush()
    assert window.project.duration_ticks == old_duration
    assert window.project.active_track.duration_ticks == old_duration + 120
    assert "Outside" not in editor.items[event_id].toolTip()
    assert editor.items[event_id].input.accessibleName() == "Timeline tick"
    before = editor.program.content()
    assert not hasattr(window, "sprite_x")
    assert not hasattr(window, "_sprite_geometry_changed")
    assert editor.program.content() == before
    window.seek(17)
    assert evaluate_position(window.project.active_track.sprite, 17)[0] == 37
    assert window.preview.selection_bounds == (37, -5, 2, 2)


def test_code_follows_both_themes_without_dirtying_or_rebuilding(window):
    editor = window.code_panel
    window.project.mark_saved()
    items = dict(editor.items)
    controls = [item.input for item in items.values() if item.input is not None]
    selector = next(control for control in controls if hasattr(control, "showPopup"))
    selector.showPopup()
    selector.hidePopup()
    for appearance, dark in (("Dark", True), ("Light", False), ("Midnight", True)):
        # Reproduce a view retaining the previous tab stylesheet palette.
        editor.view.setPalette(QApplication.palette())
        editor.view.viewport().setPalette(QApplication.palette())
        window.settings.appearance = appearance
        window._apply_appearance()
        flush()
        assert (editor.view.palette().base().color().lightness() < 128) == dark
        background = editor.view.viewport().grab().toImage()
        base = window.theme.code_background
        # Sample empty workspace, allowing for the contrasting grid dots.
        assert sum(background.pixelColor(x, y) == base
                   for x in range(background.width() - 24, background.width() - 4)
                   for y in range(background.height() - 24, background.height() - 4)) > 350
        for control in controls:
            # Check rendered pixels too: stylesheet colors can remain stale
            # even when the surrounding view has received the new palette.
            pixel = control.grab().toImage().pixelColor(control.width() // 2, 3)
            assert pixel == input_palette(control).base().color()
            assert control.palette().text().color() == input_palette(control).text().color()
        selector.showPopup()
        flush()
        assert selector.view().palette().base().color() == input_palette(selector).base().color()
        assert selector.view().palette().text().color() == input_palette(selector).text().color()
        selector.hidePopup()
        assert editor.items == items
        assert not window.project.dirty


def test_noop_snap_restores_preview_geometry_and_blank_click_clears_selection(window):
    editor = window.code_panel
    editor.program.stacks[-1].y = 180
    editor.rebuild()
    block_id = editor.program.stacks[-1].commands[-1].id
    point = editor.items[block_id].pos()
    before = editor.program.content()
    count = len(window._sprite_undo)
    editor.begin_move(block_id, point)
    editor.finish_move(point + QPointF(15, 0))
    flush()
    assert editor.program.content() == before
    assert editor.items[block_id].pos() == point
    assert len(window._sprite_undo) == count
    editor.select(block_id)
    blank = QPoint(4, 4)
    QTest.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=blank)
    QTest.keyClick(editor.view, Qt.Key.Key_Delete)
    assert editor.program.content() == before


def test_hover_previous_resize_preview_and_drag_resolve_to_playhead(window):
    window.seek(17)
    window._hover_tick = 13
    assert window._stage_display().pixel(40, 20)[3] == 255
    assert window._stage_display(80, 40).pixel(40, 20)[3] == 255
    window._showing_previous_costume = True
    assert window._stage_display().pixel(15, 20)[3] == 255
    assert window._pick_stage_sprite(37, 15)
    assert window._stage_drag['tick'] == 17
    window._hover_tick = 0
    assert window._stage_preview_tick() == 17
    window._preview_stage_move(-40, -20)
    assert window.preview.selection_bounds[:2] == (-3, -5)
    window._finish_stage_move(True)
    assert window.project.active_track.sprite.x == -25
    assert evaluate_position(window.project.active_track.sprite, 17) == (-3, -5)
