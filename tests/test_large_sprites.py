"""Large-project regressions without machine-dependent timing thresholds."""

from copy import deepcopy
import math
from qt_helpers import close_window, make_window
from unittest.mock import patch
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QThread, QTimer
from PySide6.QtGui import QHelpEvent
from PySide6.QtTest import QTest
from fivegraft.timeline_ui import CodeMarkers

from fivegraft.canvas import CanvasWidget, image_for
from fivegraft.animation import Sprite, new_id
from fivegraft.code import CodeStack, EventHat, Program, make_block
from fivegraft.browsers import CostumeBrowser
from fivegraft.model import PixelBlock, PixelDocument
from fivegraft.project import Project, SpriteTrack
from script_helpers import script_costumes


def test_project_history_shares_unchanged_pixels_and_restores_independent_edits():
    project = Project.create(width=64, height=64)
    sprite = project.active_track.sprite
    for _ in range(8):
        sprite.add_costume()
    project.mark_saved()
    original = [c.drawing.pixel_bytes() for c in sprite.costumes]
    snapshots = [project.snapshot()]
    for x in range(1, 13):
        sprite.set_position(x, 0)
        snapshots.append(project.snapshot())
    # Twelve metadata edits must not retain twelve extra copies of every frame.
    for snapshot in snapshots:
        for costume, pixels in zip(snapshot[2][0].sprite.costumes, original):
            assert costume.drawing.pixels is pixels
            assert isinstance(pixels, bytes)
    drawing = sprite.active_costume.drawing
    drawing.begin_action()
    drawing.set_pixel(0, 0, (10, 20, 30, 0))
    drawing.commit_action()
    edited = project.snapshot()
    assert project.dirty
    assert snapshots[-1][2][0].sprite.active_costume.drawing.pixel(0, 0) == (0, 0, 0, 0)
    project.restore(snapshots[0])
    assert not project.dirty
    project.restore(edited)
    assert project.active_document.pixel(0, 0) == (10, 20, 30, 0)
    project.active_document.set_pixel(0, 0, (1, 2, 3, 255))
    project.restore(edited)
    assert project.active_document.pixel(0, 0) == (10, 20, 30, 0)
    project.restore(snapshots[0])
    assert not project.dirty


@pytest.mark.parametrize("edit", [
    lambda d: d.set_pixel(0, 0, (1, 2, 3, 255)),
    lambda d: d.delete_region((0, 0, 2, 2)),
    lambda d: d.flip_region((0, 0, 2, 2), True),
    lambda d: d.move_region(0, 0, 1, 1, 1, 1),
    lambda d: d.resize_canvas(5, 5),
    lambda d: d.crop_to_content(),
    lambda d: d.center_image(),
    lambda d: d.paste_region(PixelBlock(1, 1, bytes((7, 8, 9, 0))), 3, 3),
])
def test_shared_documents_detach_for_drawing_operations(edit):
    document = PixelDocument(4, 4)
    document.set_pixel(0, 0, (100, 20, 30, 200))
    document.set_pixel(1, 1, (40, 50, 60, 255))
    original = document._snapshot()
    copied = deepcopy(document)
    edit(copied)
    assert copied._snapshot() != original
    assert document._snapshot() == original


def test_snapshots_during_stroke_do_not_share_mutable_pixels():
    document = PixelDocument(2, 1)
    blank = document.pixel_bytes()
    document.begin_action()
    document.set_pixel(0, 0, (1, 2, 3, 255))
    copied = deepcopy(document)
    document.set_pixel(1, 0, (4, 5, 6, 255))
    assert copied.pixel(1, 0) == (0, 0, 0, 0)
    document.cancel_action()
    assert document.pixel_bytes() == blank
    assert copied.pixel(0, 0) == (1, 2, 3, 255)
    assert copied.commit_action()
    copied.cancel_action()
    assert copied.pixel(0, 0) == (1, 2, 3, 255)


def test_costume_thumbnails_reuse_pixels_and_invalidate_after_edit_or_restore(app):
    project = Project.create(width=2, height=2)
    track = project.active_track
    sprite = track.sprite
    sprite.add_costume()
    browser = CostumeBrowser()
    try:
        with patch("fivegraft.browsers.image_for", wraps=image_for) as render:
            browser.refresh(track)
            assert render.call_count == 2
            render.reset_mock()
            sprite.rename_costume(sprite.active_costume_id, "Renamed")
            sprite.move_costume(sprite.active_costume_id, -1)
            browser.refresh(track)
            assert render.call_count == 0
            assert browser.item(0).text().startswith("Renamed")
            sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
            browser.refresh(track)
            assert render.call_count == 1
            render.reset_mock()
            sprite.active_costume.drawing = PixelDocument(2, 2)
            browser.refresh(track)
            assert render.call_count == 1
            snapshot = project.snapshot()
            project.restore(snapshot)
            render.reset_mock()
            browser.refresh(project.active_track)
            assert render.call_count == 2
            project.active_track.sprite.delete_costume(project.active_track.sprite.active_costume_id)
            browser.refresh(project.active_track)
            assert len(browser._thumbnails) == 1
    finally:
        browser.close()


def test_timeline_reuses_rows_for_selection_and_pixels_but_rebuilds_for_code(app):
    project = Project.create(width=2, height=2)
    sprite = project.active_track.sprite
    second = sprite.add_costume()
    script_costumes(sprite, [12, 12])
    window = make_window(project)
    try:
        window.show()
        app.processEvents()
        window._refresh()
        rows = window.timeline.track_scroll.widget()
        button = next(b for b, tick in window.timeline._costume_hover_ticks.items() if tick == 12)
        previous_icon = button.icon().cacheKey()
        window._select_costume(project.active_track.id, sprite.costumes[0].id)
        assert window.timeline.track_scroll.widget() is rows
        assert not button._costume_selected
        window._select_costume(project.active_track.id, second.id)
        assert window.timeline.track_scroll.widget() is rows
        assert button._costume_selected
        assert button.icon().cacheKey() == previous_icon
        second.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        window._sprite_edited()
        assert window.timeline.track_scroll.widget() is rows
        assert button.icon().cacheKey() != previous_icon
        window._restore_sprite_history(window._sprite_undo, window._sprite_redo)
        assert window.timeline.track_scroll.widget() is rows
        assert window.project.active_document.pixel(0, 0) == (0, 0, 0, 0)
        assert button.icon().cacheKey() != previous_icon
        script_costumes(project.active_track.sprite, [24, 24])
        window._sprite_edited()
        assert window.timeline.track_scroll.widget() is not rows
        assert 24 in window.timeline._costume_hover_ticks.values()
    finally:
        close_window(window)


def test_timeline_paints_many_code_markers_in_one_widget_with_tooltips(app):
    project = Project.create(width=8, height=8)
    sprite = project.active_track.sprite
    sprite.add_costume()
    script_costumes(sprite, [12, 12])
    tween = CodeStack(new_id(), event=EventHat(new_id(), 0),
                      commands=[make_block("go_to", mode="tween", x=300, y=0, ticks=300)])
    sprite.program.stacks.append(tween)
    sprite.program.execution_order.append(tween.id)
    project.set_duration_ticks(400)
    window = make_window(project)
    try:
        window.show()
        app.processEvents()
        timeline = window.timeline
        lane = next(lane for lane in timeline._timeline_lanes if not lane.ruler)
        markers = lane.code_markers
        # Each tick of the tween moves the sprite; one widget paints every marker column.
        assert len(markers.ticks) > 100
        assert markers.ticks == sorted(markers.ticks)
        assert markers.columns == [round(tick * timeline._tick_scale) for tick in markers.ticks]
        assert lane.findChildren(CodeMarkers) == [markers]
        assert markers.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert markers.width() == lane.width()

        # A marker's tooltip shows over the costume span beneath it, and off markers the span keeps its own.
        tick = markers.ticks[40]
        span = lane.childAt(markers.columns[40], CodeMarkers.HEIGHT - 1)
        assert span in timeline._costume_hover_ticks
        position = span.mapFrom(lane, QPoint(markers.columns[40], CodeMarkers.HEIGHT - 1))
        event = QHelpEvent(QEvent.Type.ToolTip, position, span.mapToGlobal(position))
        with patch("fivegraft.timeline_ui.QToolTip.showText") as show:
            assert timeline.eventFilter(span, event)
            assert str(tick) in show.call_args.args[1]
            below = QPoint(position.x(), CodeMarkers.HEIGHT + 4)
            assert not timeline.eventFilter(span, QHelpEvent(QEvent.Type.ToolTip, below, span.mapToGlobal(below)))
            assert show.call_count == 1

        # The lane grows with the End bar, and the marker strip follows it.
        project.set_duration_ticks(4000)
        timeline.notify_project_changed()
        app.processEvents()
        lane = next(lane for lane in timeline._timeline_lanes if not lane.ruler)
        assert lane.code_markers.width() == lane.width()

        # Selecting a costume restyles only its spans through the shared lane style.
        other = next(c for c in sprite.costumes if c.id != sprite.active_costume_id)
        selected = {button: button.property("selected") for button in timeline._costume_hover_ticks}
        assert any(selected.values())
        window._select_costume(project.active_track.id, other.id)
        for button in selected:
            assert button.property("selected") == button._costume_selected
        assert all(button._costume_selected != was for button, was in selected.items())
    finally:
        close_window(window)


def test_canvas_reuses_image_on_hover_and_detaches_selection_preview(app):
    document = PixelDocument(2, 2, bytes((255, 0, 0, 255)) * 4)
    canvas = CanvasWidget(document)
    try:
        canvas.show()
        app.processEvents()
        canvas.grab()  # Fill the display cache before counting renders.
        with patch("fivegraft.canvas.image_for", wraps=image_for) as render:
            original = canvas.grab().toImage()
            canvas.grab()
            assert render.call_count == 0
            canvas.selection = (0, 0, 0, 0)
            canvas._moving_selection = True
            canvas.grab()
            assert document.pixel(0, 0) == (255, 0, 0, 255)
            canvas._moving_selection = False
            canvas.selection = None
            assert canvas.grab().toImage() == original
            document.set_pixel(0, 0, (0, 255, 0, 255))
            assert canvas.grab().toImage() != original
            assert render.call_count == 1
    finally:
        canvas.close()


@pytest.mark.parametrize("tool, size", [("brush", 1), ("brush", 5), ("eraser", 4)])
def test_strokes_update_only_their_rows_of_the_displayed_image(app, tool, size):
    document = PixelDocument(40, 30, bytes((30, 60, 90, 255)) * (40 * 30))
    canvas = CanvasWidget(document)
    try:
        canvas.resize(500, 400)
        canvas.fit_to_window()
        canvas.set_tool(tool)
        canvas.stroke_size = size
        canvas.set_color((250, 200, 10, 255))
        canvas.show()
        canvas.grab()
        image = canvas._display_image_cache[2]
        rect = canvas._image_rect()

        def point(x, y):
            return QPoint(round(rect.x() + (x + .5) * canvas.zoom), round(rect.y() + (y + .5) * canvas.zoom))

        with patch("fivegraft.canvas.image_for", wraps=image_for) as render:
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(2, 3))
            for x, y in ((10, 8), (25, 2), (39, 29), (5, 27)):
                QTest.mouseMove(canvas, point(x, y))
                canvas.grab()
                cached = canvas._display_image_cache
                assert cached[2] is image and cached[1][0] == document.revision
                assert bytes(image.constBits()) == bytes(document.pixels)
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(5, 27))
            canvas.grab()
            assert render.call_count == 0
        assert bytes(canvas._display_image_cache[2].constBits()) == document.pixel_bytes()
        # Undo-like restores replace the pixels, so the next paint rebuilds the image.
        document.begin_action()
        document.draw_line((0, 0), (39, 0), (1, 1, 1, 255), 1)
        document.cancel_action()
        canvas.grab()
        assert canvas._display_image_cache[2] is not image
        assert bytes(canvas._display_image_cache[2].constBits()) == document.pixel_bytes()
    finally:
        canvas.close()


def test_onion_skins_render_once_until_their_costume_or_tint_changes(app):
    from PySide6.QtGui import QColor
    current = PixelDocument(4, 4)
    previous = PixelDocument(4, 4, bytes((200, 0, 0, 255)) * 16)
    canvas = CanvasWidget(current)
    try:
        canvas.show()
        canvas.set_onion_documents([previous], 0.5)
        canvas.grab()
        with patch("fivegraft.canvas.image_for", wraps=image_for) as render:
            first = canvas.grab().toImage()
            canvas._set_hover_pixel((1, 1))
            canvas.grab()
            assert render.call_count == 0
            previous.set_pixel(0, 0, (0, 0, 200, 255))
            assert canvas.grab().toImage() != first
            assert render.call_count == 1
            canvas.set_onion_documents([previous], 0.5, past_tint=QColor("#5799FF"))
            canvas.grab()
            assert render.call_count == 2
            canvas.set_onion_documents([], 0.5)
            assert canvas._onion_images == {}
    finally:
        canvas.close()


def test_pixel_grid_is_prepared_once_per_view(app):
    canvas = CanvasWidget(PixelDocument(2048, 2048))
    try:
        canvas.resize(500, 400)
        canvas.show()
        canvas.set_zoom(8)
        canvas.grab()
        grid = canvas._grid_cache[1]
        assert grid.size() == canvas.size() * canvas.devicePixelRatioF()
        canvas._set_hover_pixel((900, 900))
        canvas.grab()
        assert canvas._grid_cache[1] is grid
        for change in (lambda: setattr(canvas, "pan_x", canvas.pan_x + 3), lambda: canvas.set_zoom(16),
                       lambda: canvas.resize(520, 400)):
            change()
            canvas.grab()
            assert canvas._grid_cache[1] is not grid
            grid = canvas._grid_cache[1]
        canvas.grid_enabled = False
        canvas.grab()
        assert canvas._grid_cache[1] is grid
    finally:
        canvas.close()


def test_canvas_focus_loss_only_refreshes_the_stage_when_previous_costume_preview_ends(app):
    window = make_window(Project.create(width=8, height=8))
    try:
        window.show()
        app.processEvents()
        with patch.object(window, "_refresh_stage_preview") as refresh:
            window.canvas.previous_costume.emit(False)
            assert refresh.call_count == 0
            window.canvas.previous_costume.emit(True)
            assert window._showing_previous_costume and refresh.call_count == 1
            window.canvas.previous_costume.emit(True)
            assert refresh.call_count == 1
            window.canvas.previous_costume.emit(False)
            assert not window._showing_previous_costume and refresh.call_count == 2
    finally:
        close_window(window)


def test_large_rotation_resamples_only_on_release(app):
    document = PixelDocument(320, 320)
    selection = (60, 70, 219, 165)
    document.set_pixel(60, 70, (90, 20, 40, 255))
    document.set_pixel(219, 165, (7, 89, 100, 128))
    before = document.pixel_bytes()
    reference = PixelDocument(320, 320, before)
    block = document.copy_region(*selection)
    expected, *_ = block.rotated_degrees(45).trim_transparent_edges()
    canvas = CanvasWidget(document)
    canvas.resize(500, 500)
    canvas.fit_to_window()
    canvas.set_tool("select")
    canvas.selection = selection
    edits = []
    workers = []
    canvas.edited.connect(lambda: edits.append(1))
    canvas.show()
    app.processEvents()
    try:
        rect = canvas._selection_screen_rect()
        assert rect is not None
        handle = canvas._rotation_handle_position(rect)
        center = rect.center()
        offset = (handle.y() - center.y()) / math.sqrt(2)
        target = QPoint(round(center.x() - offset), round(center.y() + offset))
        rotate_block = PixelBlock.rotated_degrees

        def rotate_and_record_thread(source, angle):
            workers.append(QThread.currentThread())
            return rotate_block(source, angle)

        with (patch("fivegraft.canvas.BACKGROUND_ROTATION_SIZE", 160),
              patch.object(PixelBlock, "rotated_degrees", autospec=True, side_effect=rotate_and_record_thread) as rotate):
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=handle.toPoint())
            QTest.keyPress(canvas, Qt.Key.Key_Shift)
            QTest.mouseMove(canvas, target)
            canvas.repaint()
            assert document.pixel_bytes() == before
            rotate.assert_not_called()
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
            QTest.keyRelease(canvas, Qt.Key.Key_Shift)
            rotate.assert_called_once_with(block, 45)
        assert len(workers) == 1 and workers[0] != canvas.thread()
        assert canvas.selection is not None
        left, top, right, bottom = canvas.selection
        assert (right - left + 1, bottom - top + 1) == (expected.width, expected.height)
        assert reference.replace_region(selection, expected, left, top)
        assert document.pixel_bytes() == reference.pixel_bytes()
        assert edits == [1]
    finally:
        canvas.close()


@pytest.fixture
def code_window(app):
    project = Project.create(width=16, height=16)
    sprite = project.active_track.sprite
    for _ in range(19):
        sprite.add_costume()
    script_costumes(sprite)
    window = make_window(project)
    window.show()
    window.editor_tabs.setCurrentWidget(window.code_panel)
    app.processEvents()
    window._refresh()
    app.processEvents()
    yield window
    close_window(window)
    app.processEvents()


def test_code_selectors_share_choices_but_keep_independent_selections(code_window, app):
    editor = code_window.code_panel
    sprite = code_window.project.active_track.sprite
    commands = editor.program.stacks[0].commands[::2]
    selectors = [editor.items[c.id].input for c in commands]
    assert all(s.model() is selectors[0].model() for s in selectors)
    assert [s.currentData() for s in selectors] == [c.id for c in sprite.costumes]
    before = len(code_window._sprite_undo)
    with patch("fivegraft.code_ui.image_for", wraps=image_for) as render:
        index = selectors[0].findData(sprite.costumes[2].id)
        selectors[0].setCurrentIndex(index)
        selectors[0].activated.emit(index)
        app.processEvents()
        assert render.call_count == 0
    assert selectors[0].currentData() == sprite.costumes[2].id
    assert [s.currentData() for s in selectors[1:]] == [c.id for c in sprite.costumes[1:]]
    assert len(code_window._sprite_undo) == before + 1
    code_window.undo()
    app.processEvents()
    assert all(editor.items[c.id].input is s for c, s in zip(commands, selectors))
    assert [s.currentData() for s in selectors] == [c.id for c in sprite.costumes]


def test_code_drop_and_stack_move_reuse_existing_operand_controls(code_window, app):
    editor = code_window.code_panel
    stack = editor.program.stacks[0]
    original = {node_id: item for node_id, item in editor.items.items() if item.input is not None}
    history = len(code_window._sprite_undo)
    target = next(t[2] for t in editor.targets if t[:2] == (stack.id, len(stack.commands)))
    with patch("fivegraft.code_ui.image_for", wraps=image_for) as render:
        editor.create_block("wait", target)
        app.processEvents()
        assert render.call_count == 0
        assert all(editor.items[node_id] is item for node_id, item in original.items())
        assert len(editor.program.stacks[0].commands) == len(stack.commands) + 1
        assert len(code_window._sprite_undo) == history + 1
        evaluator = code_window.project.evaluator()
        origin = QPointF(editor.items[stack.event.id].pos())
        delta = QPointF(90, 70)
        editor.begin_move(stack.event.id, origin)
        editor.finish_move(origin + delta)
        app.processEvents()
        assert render.call_count == 0
        assert code_window.project.evaluator() is evaluator
        assert all(editor.items[node_id] is item for node_id, item in original.items())
        assert editor.items[stack.event.id].pos() == origin + delta
        assert len(code_window._sprite_undo) == history + 2
        moved_target = next(t[2] for t in editor.targets if t[:2] == (stack.id, len(stack.commands)))
        assert moved_target == target + delta
    code_window.undo()
    app.processEvents()
    assert editor.items[stack.event.id].pos() == origin


def test_code_costume_changes_refresh_each_thumbnail_once_and_keep_selection(code_window, app):
    editor = code_window.code_panel
    sprite = code_window.project.active_track.sprite
    commands = editor.program.stacks[0].commands[::2]
    selectors = [editor.items[c.id].input for c in commands]
    selections = [s.currentData() for s in selectors]
    with patch("fivegraft.code_ui.image_for", wraps=image_for) as render:
        sprite.costumes[0].drawing.set_pixel(0, 0, (255, 0, 0, 255))
        code_window._sprite_edited()
        app.processEvents()
        assert render.call_count == 1
        assert [s.currentData() for s in selectors] == selections
        assert all(s.itemIcon(s.findData(sprite.costumes[0].id)).pixmap(24, 24).toImage().pixelColor(0, 0).red() == 255
                   for s in selectors)
        sprite.rename_costume(sprite.costumes[0].id, "A longer name")
        sprite.move_costume(sprite.costumes[0].id, 1)
        code_window._sprite_edited()
        app.processEvents()
        assert render.call_count == 1
        assert selectors[0].currentText() == "A longer name"
        assert [s.currentData() for s in selectors] == selections
        replacement = PixelDocument(16, 16)
        replacement.revision = sprite.costumes[0].drawing.revision
        sprite.costumes[0].drawing = replacement
        code_window._sprite_edited()
        app.processEvents()
        assert render.call_count == 2
        assert all(editor.items[c.id].input is s for c, s in zip(commands, selectors))


def test_reused_blocks_follow_nested_owners_and_rebuild_when_input_type_changes(code_window, app):
    from shiboken6 import isValid
    editor = code_window.code_panel
    command = editor.program.stacks[0].commands[1]
    original = editor.items[command.id]
    program = deepcopy(editor.program)
    moved = program.stacks[0].commands.pop(1)
    repeat = make_block("repeat", count=2)
    repeat.bodies["body"] = [moved]
    program.stacks[0].commands.append(repeat)
    editor.commit(program)
    app.processEvents()
    assert editor.items[command.id] is original
    assert original.owner == (repeat.id, "body")
    assert any(t[0] == (repeat.id, "body") and t[4] == command.id for t in editor.targets)
    editor.edit_input(command.id, "ticks", make_block("add", a=1, b=2))
    app.processEvents()
    assert not isValid(original)
    rich = editor.items[command.id]
    editor.edit_input(command.id, "ticks", 5)
    app.processEvents()
    assert not isValid(rich)
    assert editor.items[command.id].input.value() == 5


def add_code_track(window, count=3, *, nested=False):
    sprite = Sprite(new_id(), "More code", 1, 1)
    commands = [make_block("wait", ticks=1) for _ in range(count)]
    if nested:
        loop = make_block("repeat", count=2)
        loop.bodies["body"] = commands
        commands = [loop]
    stack = CodeStack(new_id(), event=EventHat(new_id()), commands=commands)
    sprite.program = Program([stack], [stack.id])
    track = SpriteTrack(new_id(), sprite.name, sprite)
    window.project.add_visual_track(track, select=False)
    return track


def finish_code_load(editor, app):
    for _ in range(2000):
        app.processEvents()
        if not editor._pending and editor._building is None:
            return
    pytest.fail("Code layout did not finish")


def test_switching_sprites_reuses_workspace_controls_and_camera(code_window, app):
    editor = code_window.code_panel
    original_track = code_window.project.active_track
    original_items = dict(editor.items)
    original_model = editor.costume_model
    selected = original_track.sprite.program.stacks[0].commands[3].id
    editor.select(selected)
    editor.view.verticalScrollBar().setValue(180)
    scroll = editor.view.verticalScrollBar().value()
    other = add_code_track(code_window)
    code_window._select_sprite(other.id)
    finish_code_load(editor, app)
    with patch.object(editor, "build_stacks", wraps=editor.build_stacks) as build:
        code_window._select_sprite(original_track.id)
        finish_code_load(editor, app)
        build.assert_not_called()
    assert editor.items == original_items
    assert editor.costume_model is original_model
    assert editor.selected_id == selected
    assert editor.view.verticalScrollBar().value() == scroll
    assert any(t[4] == selected for t in editor.targets)
    editor.edit_value(selected, 23)
    finish_code_load(editor, app)
    assert editor.items[selected].input.value() == 23
    code_window.undo()
    finish_code_load(editor, app)
    assert editor.items[selected].input.value() == 10


@pytest.mark.parametrize("change", ["code", "name", "pixels", "restore"])
def test_cached_workspace_invalidates_after_inactive_sprite_changes(code_window, app, change):
    from shiboken6 import isValid
    editor = code_window.code_panel
    original = code_window.project.active_track
    costume = original.sprite.costumes[0]
    command = original.sprite.program.stacks[0].commands[0]
    old_item = editor.items[command.id]
    other = add_code_track(code_window)
    code_window._select_sprite(other.id)
    finish_code_load(editor, app)
    if change == "code":
        command.inputs["costume_id"] = original.sprite.costumes[1].id
    elif change == "name":
        costume.name = "Renamed offscreen"
    elif change == "pixels":
        costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
    else:
        code_window.project.restore(code_window.project.snapshot())
    code_window._select_sprite(original.id)
    finish_code_load(editor, app)
    assert not isValid(old_item)
    selector = editor.items[command.id].input
    assert selector.currentData() == command.inputs["costume_id"]
    if change == "name":
        assert selector.currentText() == costume.name
    if change == "pixels":
        assert selector.itemIcon(selector.findData(costume.id)).pixmap(24, 24).toImage().pixelColor(0, 0).red() == 255


def test_workspace_cache_is_bounded_and_cleared_for_appearance_and_projects(code_window, app, monkeypatch):
    from shiboken6 import isValid
    monkeypatch.setattr("fivegraft.code_ui.MAX_CACHED_WORKSPACES", 2)
    monkeypatch.setattr("fivegraft.code_ui.MAX_CACHED_BLOCKS", 6)
    editor = code_window.code_panel
    original = next(iter(editor.items.values()))
    for _ in range(4):
        track = add_code_track(code_window, count=1)
        code_window._select_sprite(track.id)
        finish_code_load(editor, app)
        assert len(editor._workspaces) <= 2
        assert sum(len(w["items"]) for w in editor._workspaces.values()) <= 6
    assert not isValid(original)
    editor.refresh_appearance()
    assert not editor._workspaces
    code_window._select_sprite(code_window.project.visual_tracks[0].id)
    finish_code_load(editor, app)
    assert editor._workspaces
    code_window.project = Project.create(width=1, height=1)
    code_window._select_sprite(code_window.project.active_track.id)
    finish_code_load(editor, app)
    assert not editor._workspaces


def test_large_nested_workspace_yields_to_events_and_finishes_layout(code_window, app):
    editor = code_window.code_panel
    track = add_code_track(code_window, count=240, nested=True)
    code_window._select_sprite(track.id)
    app.processEvents()
    assert editor._building is not None
    assert editor.loading_overlay.isVisible()
    turns = []
    QTimer.singleShot(0, lambda: turns.append(len(editor.items)))
    finish_code_load(editor, app)
    assert turns and turns[0] < 242
    assert len(editor.items) == 242
    assert editor.isEnabled() and not editor._rebuilding
    assert not editor.loading_overlay.isVisible()
    loop = track.sprite.program.stacks[0].commands[0]
    last = loop.bodies["body"][-1]
    parent, child = editor.items[loop.id], editor.items[last.id]
    assert child.pos().y() + child.height < parent.pos().y() + parent.height
    assert child.owner == (loop.id, "body")
    assert any(t[0] == (loop.id, "body") and t[4] == last.id for t in editor.targets)


def test_moving_large_code_stack_translates_existing_scene(code_window, app):
    editor = code_window.code_panel
    track = add_code_track(code_window, count=240, nested=True)
    code_window._select_sprite(track.id)
    finish_code_load(editor, app)
    stack = editor.program.stacks[0]
    loop = stack.commands[0]
    child = loop.bodies["body"][-1]
    origin = QPointF(editor.items[stack.event.id].pos())
    child_origin = QPointF(editor.items[child.id].pos())
    target_origin = next(t[2] for t in editor.targets if t[4] == child.id)
    delta = QPointF(85, 60)
    history = len(code_window._sprite_undo)
    with (patch.object(editor, "build_stacks", wraps=editor.build_stacks) as build,
          patch.object(code_window, "_refresh_stage_preview", wraps=code_window._refresh_stage_preview) as stage):
        editor.begin_move(stack.event.id, origin)
        editor.finish_move(origin + delta)
        finish_code_load(editor, app)
        build.assert_not_called()
        stage.assert_not_called()
    assert editor.items[stack.event.id].pos() == origin + delta
    assert editor.items[child.id].pos() == child_origin + delta
    assert next(t[2] for t in editor.targets if t[4] == child.id) == target_origin + delta
    assert len(code_window._sprite_undo) == history + 1


def test_large_load_can_be_canceled_by_switching_sprites_or_tabs(code_window, app):
    from shiboken6 import isValid
    editor = code_window.code_panel
    original = code_window.project.active_track
    track = add_code_track(code_window, count=240)
    code_window._select_sprite(track.id)
    app.processEvents()
    editor._continue_build()
    partial = list(editor.items.values())
    assert partial and editor._building is not None
    code_window._select_sprite(original.id)
    finish_code_load(editor, app)
    assert all(not isValid(item) for item in partial)
    assert editor._track_id == original.id and editor.isEnabled()
    assert not editor.loading_overlay.isVisible()
    code_window._select_sprite(track.id)
    app.processEvents()
    assert editor._building is not None
    code_window.editor_tabs.setCurrentWidget(code_window.editor_panel)
    app.processEvents()
    assert editor._building is None and not editor.items
    assert not editor.loading_overlay.isVisible()
    with patch.object(editor, "iter_build_stacks", wraps=editor.iter_build_stacks) as build:
        code_window._select_sprite(original.id)
        code_window._select_sprite(track.id)
        app.processEvents()
        build.assert_not_called()
    code_window.editor_tabs.setCurrentWidget(editor)
    finish_code_load(editor, app)
    assert len(editor.items) == 241 and editor._track_id == track.id
