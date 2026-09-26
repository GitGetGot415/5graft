import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QColor, QMouseEvent

from fivegraft.animation import AudioClip, ProjectAnimation, new_id
from fivegraft.main_window import MainWindow
from fivegraft.model import PixelDocument
from fivegraft.project import AnimationTrack, AudioTrack, Project
from fivegraft.settings import AppSettings
from fivegraft.timeline_ui import FrameDurationHandle


class FakeClock:
    def __init__(self):
        self.value = 0

    def start(self):
        self.value = 0

    def elapsed(self):
        return self.value


class MultitrackUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_window(self, project=None):
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            return MainWindow(project or Project.create(width=2, height=2, initially_saved=True))

    def close_window(self, window):
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()

    def test_editor_resizes_with_fixed_width_tool_tray(self):
        window = self.make_window()
        try:
            window.show()
            self.app.processEvents()
            splitter = window.stage_editor_splitter
            self.assertEqual(splitter.count(), 2)
            self.assertEqual([splitter.widget(i) for i in range(2)],
                             [window.stage_panel, window.editor_panel])
            self.assertIs(window.frame_browser_panel.parentWidget(), window.editor_panel)
            self.assertIs(window.controls_tray.parentWidget(), window.editor_panel)
            self.assertIs(window.canvas_panel.parentWidget(), window.editor_panel)
            tray = window.controls_tray.widget()
            self.assertTrue(tray.isAncestorOf(window.tool_buttons["brush"]))
            self.assertTrue(tray.isAncestorOf(window.copy_selection_button))
            for key in ("image_align", "animation_stage", "onion_skins", "animation_exchange"):
                self.assertTrue(tray.isAncestorOf(window.sections[key]))
                window.sections[key].set_expanded(True)
            self.app.processEvents()
            original = splitter.sizes()
            canvas_width = window.canvas_panel.width()
            splitter.moveSplitter(splitter.handle(1).x() - 50, 1)
            self.app.processEvents()
            resized = splitter.sizes()
            self.assertLess(resized[0], original[0])
            self.assertGreater(resized[1], original[1])
            self.assertGreater(window.canvas_panel.width(), canvas_width)
            self.assertEqual(window.frame_browser_panel.width(), 140)
            self.assertEqual(window.controls_tray.width(), 210)
            self.assertGreater(window.controls_tray.verticalScrollBar().maximum(), 0)
            self.assertFalse(window.project.dirty)
        finally:
            self.close_window(window)

    def test_narrow_tray_alignment_and_row_controls_fit(self):
        window = self.make_window()
        try:
            for key in ("image_align", "animation_stage", "onion_skins"):
                window.sections[key].set_expanded(True)
            window.show()
            self.app.processEvents()
            viewport = window.controls_tray.viewport()
            self.assertLessEqual(window.controls_tray.widget().width(), viewport.width())
            self.assertEqual(window.sections["animation_stage"].header.text(), "Selected row and stage")
            self.assertEqual(window.duplicate_animation_button.text(), "Duplicate animation")
            for field in (window.animation_fps, window.animation_x, window.animation_y):
                self.assertEqual(field.height(), window.animation_previous.height())
                self.assertEqual(field.fontMetrics().height(), window.animation_previous.fontMetrics().height())
                label = field.parentWidget().layout().labelForField(field)
                self.assertEqual(label.geometry().center().y(), field.geometry().center().y())
                self.assertLess(label.geometry().right(), field.geometry().left())
            controls = list(window.image_alignment_buttons.values()) + [
                window.animation_fps, window.animation_x, window.animation_y,
                window.animation_loop, window.duplicate_animation_button]
            for control in controls:
                left = control.mapTo(viewport, QPoint(0, 0)).x()
                self.assertGreaterEqual(left, 0)
                self.assertLessEqual(left + control.width(), viewport.width())
                self.assertTrue(control.isVisible())
        finally:
            self.close_window(window)

    def test_frame_browser_selects_and_refreshes_frames(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        animation = project.active_track.animation
        animation.add_frame()
        animation.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        project.mark_saved()
        window = self.make_window(project)
        try:
            browser = window.frame_browser
            self.assertEqual(browser.count(), 2)
            self.assertEqual(browser.currentRow(), 1)
            self.assertEqual(browser.item(1).text(), "Frame 2\n2 x 2")
            self.assertFalse(browser.item(1).icon().isNull())
            browser.setCurrentRow(0)
            self.assertIs(window.document, animation.frames[0].drawing)
            self.assertEqual(window._play_tick, project.active_track.start_tick)
            self.assertFalse(project.dirty)
            window.add_frame()
            self.assertEqual(browser.count(), 3)
            self.assertEqual(browser.currentRow(), 1)
            window.undo()
            self.assertEqual(browser.count(), 2)
            window.redo()
            self.assertEqual(browser.count(), 3)
            window.delete_frame()
            self.assertEqual(browser.count(), 2)
            window.add_animation_track()
            self.assertEqual(browser.count(), 1)
            self.assertEqual(browser.item(0).text(), "Frame 1\n256 x 256")
        finally:
            self.close_window(window)

    def test_frame_browser_add_button_appends_and_supports_undo(self):
        window = self.make_window()
        try:
            window.add_frame()
            browser = window.frame_browser
            browser.setCurrentRow(0)
            history = len(window._animation_undo)
            window.add_preview_frame_button.click()
            self.assertEqual(browser.count(), 3)
            self.assertEqual(browser.currentRow(), 2)
            self.assertEqual(window.project.active_track.animation.frame_count, 3)
            self.assertFalse(any(window.document.pixels))
            self.assertEqual(len(window._animation_undo), history + 1)
            window.undo()
            self.assertEqual(browser.count(), 2)
            window.redo()
            self.assertEqual(browser.count(), 3)
            self.assertEqual(browser.currentRow(), 2)
        finally:
            self.close_window(window)

    def test_frame_browser_context_menu_targets_clicked_card(self):
        window = self.make_window()
        try:
            window.add_frame()
            window.show()
            self.app.processEvents()
            browser = window.frame_browser
            first = browser.item(0)
            position = browser.visualItemRect(first).center()
            with patch.object(window, "_show_frame_menu") as show_menu:
                browser.customContextMenuRequested.emit(position)
                show_menu.assert_called_once_with(
                    browser.viewport(), *first.data(Qt.ItemDataRole.UserRole), position)
            with patch.object(window, "_show_frame_menu") as show_menu:
                browser.customContextMenuRequested.emit(QPoint(-1, -1))
                show_menu.assert_not_called()
        finally:
            self.close_window(window)

    def test_timeline_edge_resizes_track_area(self):
        window = self.make_window()
        try:
            window.show()
            self.app.processEvents()
            splitter = window.workspace_splitter
            original = window.track_scroll.height()
            splitter.moveSplitter(splitter.sizes()[0] - 80, 1)
            self.app.processEvents()
            self.assertGreater(window.track_scroll.height(), original)
            self.assertGreater(window.canvas.height(), 0)
            splitter.moveSplitter(splitter.sizes()[0] + 80, 1)
            self.app.processEvents()
            self.assertLess(window.track_scroll.height(), original + 80)
        finally:
            self.close_window(window)

    def test_expanded_timeline_keeps_ruler_compact(self):
        window = self.make_window()
        try:
            window.resize(1260, 1100)
            window.show()
            self.app.processEvents()
            ruler_height = window.ruler_container.height()
            tracks_height = window.track_scroll.height()
            window.workspace_splitter.setSizes([400, 600])
            self.app.processEvents()
            self.assertEqual(window.ruler_container.height(), ruler_height)
            self.assertGreater(window.track_scroll.height(), tracks_height)
            self.assertLess(window.ruler_container.height(), 80)
        finally:
            self.close_window(window)

    def test_timeline_add_buttons_and_row_header_layout(self):
        window = self.make_window()
        try:
            window.show()
            self.app.processEvents()
            buttons = window.timeline_panel.findChildren(QPushButton)
            add_row = next(button for button in buttons if button.text() == "Add row")
            add_png = next(button for button in buttons if button.text() == "Add PNG")
            self.assertEqual([action.text() for action in add_row.menu().actions()],
                             ["Animation", "Audio", "APNG", "MP4"])
            self.assertIsNone(add_png.menu())
            new_frame = next(button for button in buttons if button.text() == "+")
            self.assertIs(add_row.parentWidget(), window.track_scroll.widget())
            self.assertGreater(add_row.y(), add_png.mapTo(add_row.parentWidget(), QPoint(0, 0)).y())
            self.assertIs(add_png.parentWidget(), window._timeline_lanes[1])
            frame = next(iter(window._frame_hover_ticks))
            self.assertEqual(new_frame.x(), frame.geometry().right() + 1)
            self.assertEqual((new_frame.y(), new_frame.height()), (frame.y(), frame.height()))
            self.assertGreater(add_png.x(), new_frame.geometry().right())
            toolbar_labels = [button.text() for button in buttons
                              if button.parentWidget() is window.timeline_panel]
            self.assertNotIn("Add row", toolbar_labels)
            self.assertNotIn("Add PNG", toolbar_labels)

            name = window.project.active_track.name
            controls = next(button for button in buttons if button.accessibleName() == f"Raise {name}").parentWidget()
            row_buttons = controls.findChildren(QPushButton)
            self.assertEqual([button.accessibleName() for button in row_buttons],
                             [f"Raise {name}", f"Remove visual row {name}", f"Lower {name}"])
            self.assertEqual(row_buttons[0].x(), row_buttons[1].x())
            self.assertLess(row_buttons[0].y(), row_buttons[1].y())
            self.assertEqual(row_buttons[0].geometry().bottom() + 1, row_buttons[1].y())
            self.assertEqual(row_buttons[1].geometry().bottom() + 1, row_buttons[2].y())
            self.assertEqual(controls.parentWidget().width(), 280)
            self.assertLess(add_row.width(), controls.parentWidget().width())
            self.assertFalse({label.text() for label in window.track_scroll.findChildren(QLabel)}
                             & {"ANIMATION", "AUDIO", "MP4", "APNG"})

            new_frame.click()
            self.assertEqual(len(window.project.active_track.animation.frames), 2)
            add_row.menu().actions()[0].trigger()
            self.assertEqual(len(window.project.visual_tracks), 2)
        finally:
            self.close_window(window)

    def test_plus_stays_joined_and_appends_after_last_frame_with_undo(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        animation = project.active_track.animation
        first = animation.active_frame
        second = animation.add_frame()
        animation.active_frame_id = first.id
        animation.fps = 7
        project.active_track.start_tick = 3
        window = self.make_window(project)
        try:
            window.show()
            for scale in (1, 4, 16):
                window._timeline_zoom_changed(scale)
                self.app.processEvents()
                lane = window._timeline_lanes[1]
                last = list(window._frame_hover_ticks)[-1]
                plus = next(button for button in lane.findChildren(QPushButton) if button.text() == "+")
                self.assertEqual(plus.x(), last.geometry().right() + 1)
                self.assertEqual(plus.height(), last.height())
                self.assertNotIn("border-top-right-radius", last.styleSheet())
                self.assertIn("border-top-right-radius", plus.styleSheet())
                self.assertIn(plus, lane.moving_widgets)
            history = len(window._animation_undo)
            plus.click()
            self.assertEqual([frame.id for frame in animation.frames[:2]], [first.id, second.id])
            self.assertEqual(animation.frame_count, 3)
            self.assertEqual(bytes(animation.frames[-1].drawing.pixels), bytes(4))
            self.assertEqual(animation.active_frame_id, animation.frames[-1].id)
            self.assertEqual(len(window._animation_undo), history + 1)
            window.undo()
            self.assertEqual(project.active_track.animation.frame_count, 2)
            window.redo()
            self.assertEqual(project.active_track.animation.frame_count, 3)
        finally:
            self.close_window(window)

    def test_row_fps_targets_its_animation_and_supports_undo(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        target = project.active_track
        target.animation.fps = 12
        active = AnimationTrack(new_id(), "Other", ProjectAnimation(new_id(), "Other", 1, 1))
        project.add_visual_track(active, select=False)
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()

            window.sections["animation_stage"].set_expanded(True)
            self.app.processEvents()
            self.assertEqual(len(window.track_scroll.widget().findChildren(QSpinBox)), 0)
            control = window.animation_fps
            self.assertTrue(window.sections["animation_stage"].isAncestorOf(control))
            self.assertEqual((control.minimum(), control.maximum(), control.value()), (1, 120, 12))
            original_active_fps = active.animation.fps
            selected_document = window.document
            history = len(window._animation_undo)
            control.setFocus()
            control.selectAll()
            QTest.keyClicks(control, "24")
            self.assertEqual(target.animation.fps, 12)
            QTest.keyClick(control, Qt.Key.Key_Return)
            self.app.processEvents()
            self.assertEqual(target.animation.fps, 24)
            self.assertEqual(target.duration_ticks, 5)
            self.assertEqual(active.animation.fps, original_active_fps)
            self.assertEqual(project.active_visual_track_id, target.id)
            self.assertIs(window.document, selected_document)
            self.assertEqual(len(window._animation_undo), history + 1)
            target_cell = next(cell for cell in window._frame_hover_ticks
                               if cell.track_id == target.id)
            self.assertEqual(target_cell.width(), round(5 * window._tick_scale))

            window.undo()
            self.assertEqual(project.track(target.id).animation.fps, 12)
            self.assertEqual(control.value(), 12)
            window.redo()
            self.assertEqual(project.track(target.id).animation.fps, 24)
            self.assertEqual(control.value(), 24)
            window._select_frame(active.id, active.animation.active_frame_id, 0)
            self.assertEqual(control.value(), original_active_fps)
            control.setValue(30)
            self.assertEqual(project.active_track.animation.fps, 30)
            self.assertEqual(project.track(target.id).animation.fps, 24)
        finally:
            self.close_window(window)

    def drag_cell(self, cell, pixels, before_release=None):
        local = cell.rect().center()
        end = cell.mapToGlobal(local) + QPoint(pixels, 0)
        QTest.mousePress(cell, Qt.MouseButton.LeftButton, pos=local)
        move = QMouseEvent(QEvent.Type.MouseMove, cell.mapFromGlobal(end), end,
                          Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(cell, move)
        if before_release:
            before_release()
        QTest.mouseRelease(cell, Qt.MouseButton.LeftButton, pos=cell.mapFromGlobal(end))
        self.app.processEvents()

    def test_frame_duration_drag_previews_then_commits_once_and_undoes(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        animation = project.active_track.animation
        first = animation.active_frame
        first.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        second = animation.add_frame()
        second.drawing.set_pixel(0, 0, (0, 0, 255, 255))
        animation.active_frame_id = first.id
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()
            handle = window.track_scroll.widget().findChild(FrameDurationHandle)
            cells = list(window._frame_hover_ticks)
            history = len(window._animation_undo)

            def preview():
                self.assertEqual(first.duration_frames, 1)
                self.assertEqual(animation.frame_count, 2)
                self.assertEqual(len(window._animation_undo), history)
                self.assertEqual(cells[0].width(), 120)
                self.assertEqual(cells[1].x(), 120)
                self.assertEqual(first.drawing.pixel(0, 0), (255, 0, 0, 255))
                self.assertEqual(second.drawing.pixel(0, 0), (0, 0, 255, 255))

            self.drag_cell(handle, 80, preview)
            self.assertEqual(first.duration_frames, 3)
            self.assertEqual(animation.frame_count, 2)
            self.assertEqual(project.duration_ticks, 40)
            self.assertEqual(project.active_track.start_tick, 0)
            self.assertEqual(len(window._animation_undo), history + 1)
            self.assertEqual(project.active_track.frame_at_tick(29).id, first.id)
            self.assertEqual(project.active_track.frame_at_tick(30).id, second.id)
            window.undo()
            self.assertEqual(project.active_track.animation.frames[0].duration_frames, 1)
            window.redo()
            self.assertEqual(project.active_track.animation.frames[0].duration_frames, 3)
            self.app.processEvents()
            handle = window.track_scroll.widget().findChild(FrameDurationHandle)
            self.drag_cell(handle, -200)
            self.assertEqual(project.active_track.animation.frames[0].duration_frames, 1)
            self.assertEqual(project.duration_ticks, 20)
        finally:
            self.close_window(window)

    def test_last_frame_duration_drag_and_escape_cancel(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()
            handle = window.track_scroll.widget().findChild(FrameDurationHandle)
            self.drag_cell(handle, 40)
            self.assertEqual(project.active_track.animation.active_frame.duration_frames, 2)
            history = len(window._animation_undo)
            handle = window.track_scroll.widget().findChild(FrameDurationHandle)
            local = handle.rect().center()
            end = handle.mapToGlobal(local) + QPoint(80, 0)
            QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=local)
            event = QMouseEvent(QEvent.Type.MouseMove, handle.mapFromGlobal(end), end,
                                Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
            self.app.sendEvent(handle, event)
            QTest.keyClick(handle, Qt.Key.Key_Escape)
            self.app.processEvents()
            self.assertEqual(project.active_track.animation.active_frame.duration_frames, 2)
            self.assertEqual(len(window._animation_undo), history)
            cell = next(iter(window._frame_hover_ticks))
            self.assertEqual(cell.width(), 80)
            plus = next(button for button in cell.parentWidget().findChildren(QPushButton) if button.text() == "+")
            self.assertEqual(plus.x(), cell.geometry().right() + 1)
            handle = window.track_scroll.widget().findChild(FrameDurationHandle)
            QTest.mouseClick(handle, Qt.MouseButton.LeftButton)
            self.assertEqual(len(window._animation_undo), history)
        finally:
            self.close_window(window)

    def test_animation_drag_previews_whole_row_and_commits_once(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        track = project.active_track
        track.animation.add_frame()
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()
            cells = list(window._frame_hover_ticks)
            selected = track.animation.active_frame_id
            positions = [cell.x() for cell in cells]
            self.assertEqual(cells[0].geometry().right() + 1, cells[1].x())
            history = len(window._animation_undo)

            def preview():
                self.assertEqual(track.start_tick, 0)
                self.assertEqual(len(window._animation_undo), history)
                self.assertEqual([cell.x() for cell in cells], [x + 80 for x in positions])

            self.drag_cell(cells[0], 80, preview)
            self.assertEqual(track.start_tick, 20)
            self.assertEqual(track.animation.active_frame_id, selected)
            self.assertEqual(len(window._animation_undo), history + 1)
            window.undo()
            self.assertEqual(project.active_track.start_tick, 0)
            window.redo()
            self.assertEqual(project.active_track.start_tick, 20)
            self.app.processEvents()
            self.drag_cell(next(iter(window._frame_hover_ticks)), -160)
            self.assertEqual(project.active_track.start_tick, 0)
        finally:
            self.close_window(window)

    def test_audio_controls_order_drag_and_undo(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        for name in ("First", "Second", "Third"):
            project.add_audio_track(AudioTrack(new_id(), name,
                AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000)))
        with patch.object(MainWindow, "_sync_audio"):
            window = self.make_window(project)
            try:
                window.show()
                self.app.processEvents()
                for name in ("First", "Second", "Third"):
                    audio_name = next(edit for edit in window.track_scroll.widget().findChildren(QLineEdit)
                                      if edit.accessibleName() == f"Audio row name {name}")
                    self.assertFalse(audio_name.parentWidget().findChildren(QSpinBox))
                def button(name):
                    return next(b for b in window.track_scroll.widget().findChildren(QPushButton)
                                if b.accessibleName().startswith(name))
                controls = button("Raise Second").parentWidget().findChildren(QPushButton)
                self.assertEqual([b.text() for b in controls], ["↑", "×", "↓"])
                button("Raise Second").click()
                self.assertEqual([t.name for t in project.audio_tracks], ["Second", "First", "Third"])
                QTest.mouseClick(button("Lower Second"), Qt.MouseButton.LeftButton,
                                 Qt.KeyboardModifier.ShiftModifier)
                self.assertEqual([t.name for t in project.audio_tracks], ["First", "Third", "Second"])
                window.undo()
                self.assertEqual(project.audio_tracks[0].name, "Second")
                self.app.processEvents()
                self.drag_cell(button("Audio Second from"), 80)
                self.assertEqual(project.audio_tracks[0].start_tick, 20)
                window.undo()
                self.assertEqual(project.audio_tracks[0].start_tick, 0)
            finally:
                self.close_window(window)

    def test_joined_controls_follow_appearance(self):
        window = self.make_window()
        try:
            window.show()
            for appearance, background in (("Dark", "#35353c"), ("Light", "#e8e8ee")):
                window.settings.appearance = appearance
                window._apply_appearance()
                self.app.processEvents()
                cell = next(iter(window._frame_hover_ticks))
                self.assertEqual(cell.grab().toImage().pixelColor(5, 5).name(), background)
        finally:
            self.close_window(window)

    def test_audio_and_imported_rows_move_across_each_other(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        for kind in ("apng", "mp4"):
            project.add_visual_track(AnimationTrack(
                new_id(), kind, ProjectAnimation(new_id(), kind, 1, 1)))
        audio = AudioTrack(new_id(), "Sound", AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000))
        project.add_audio_track(audio)
        original = list(project.timeline_order)
        visual_order = [t.id for t in project.visual_tracks]
        with patch.object(MainWindow, "_sync_audio"):
            window = self.make_window(project)
            try:
                window.show()
                self.app.processEvents()

                def click(action, track_id, shift=False):
                    name = f"{action} {project.track(track_id).name}"
                    button = next(b for b in window.track_scroll.widget().findChildren(QPushButton)
                                  if b.accessibleName() == name)
                    QTest.mouseClick(button, Qt.MouseButton.LeftButton,
                                     Qt.KeyboardModifier.ShiftModifier if shift
                                     else Qt.KeyboardModifier.NoModifier)
                    self.app.processEvents()
                    layout = window.track_scroll.widget().layout()
                    displayed = [layout.itemAt(i).widget().findChildren(QPushButton)[0].accessibleName()
                                 for i in range(len(project.timeline_order))]
                    self.assertEqual(displayed, [f"Raise {project.track(tid).name}"
                                                 for tid in project.timeline_order])

                click("Raise", audio.id)
                self.assertEqual(project.timeline_order, [*original[:2], audio.id, original[2]])
                click("Raise", audio.id, shift=True)
                self.assertEqual(project.timeline_order[0], audio.id)
                self.assertEqual([t.id for t in project.visual_tracks], visual_order)
                for tid in original[:2]:  # MP4 and APNG can each cross the audio row.
                    click("Raise", tid, shift=True)
                    self.assertEqual(project.timeline_order[0], tid)
                    click("Lower", tid)
                    self.assertEqual(project.timeline_order[0], audio.id)
                before = list(project.timeline_order)
                click("Lower", audio.id, shift=True)
                self.assertEqual(project.timeline_order[-1], audio.id)
                window.undo()
                self.assertEqual(project.timeline_order, before)
                window.redo()
                self.assertEqual(project.timeline_order[-1], audio.id)
            finally:
                self.close_window(window)

    def test_layer_arrows_step_and_shift_to_edges(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        target = project.active_track
        for name in ("Middle", "Top"):
            project.add_visual_track(AnimationTrack(new_id(), name, ProjectAnimation(new_id(), name, 1, 1)))
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()

            def click(action, modifiers=Qt.KeyboardModifier.NoModifier):
                button = next(button for button in window.track_scroll.widget().findChildren(QPushButton)
                              if button.accessibleName() == f"{action} {target.name}")
                QTest.mouseClick(button, Qt.MouseButton.LeftButton, modifiers)
                self.app.processEvents()

            click("Raise")
            self.assertEqual(project.visual_tracks[1].id, target.id)
            click("Lower")
            self.assertEqual(project.visual_tracks[0].id, target.id)
            click("Raise", Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(project.visual_tracks[-1].id, target.id)
            click("Lower", Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(project.visual_tracks[0].id, target.id)
            window.undo()
            self.assertEqual(project.visual_tracks[-1].id, target.id)
        finally:
            self.close_window(window)

    def test_frame_arrows_follow_selection_and_reordering(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        animation = project.active_track.animation
        first = animation.active_frame
        second = animation.add_frame()
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()

            def arrows():
                return [next(button for button in window.track_scroll.widget().findChildren(QPushButton)
                             if button.accessibleName() == f"Move frame {direction}")
                        for direction in ("left", "right")]

            left, right = arrows()
            cell = next(button for button in window._frame_hover_ticks if "frame 2" in button.accessibleName())
            controls = left.parentWidget()
            self.assertIs(controls.parentWidget(), cell.parentWidget())
            self.assertLess(controls.geometry().bottom(), cell.y())
            self.assertLessEqual(abs(controls.geometry().center().x() - cell.geometry().center().x()), 1)
            self.assertTrue(left.isEnabled())
            self.assertFalse(right.isEnabled())
            left.click()
            self.app.processEvents()
            self.assertEqual([frame.id for frame in animation.frames], [second.id, first.id])
            self.assertEqual(animation.active_frame_id, second.id)
            self.assertFalse(arrows()[0].isEnabled())
            self.assertTrue(arrows()[1].isEnabled())
            window._select_frame(project.active_track.id, first.id, 10)
            self.app.processEvents()
            self.assertTrue(arrows()[0].isEnabled())
            self.assertFalse(arrows()[1].isEnabled())
            window._timeline_zoom_changed(1)
            self.app.processEvents()
            self.assertGreaterEqual(arrows()[0].parentWidget().x(), 0)
        finally:
            self.close_window(window)

    def test_row_add_buttons_target_inactive_animation_and_follow_all_rows(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        target = project.active_track
        active = AnimationTrack(new_id(), "Other", ProjectAnimation(new_id(), "Other", 1, 1))
        project.add_visual_track(active)
        project.add_audio_track(AudioTrack(new_id(), "Sound", AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000)))
        with patch.object(MainWindow, "_sync_audio"):
            window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()

            def target_button(action):
                return next(button for button in window.track_scroll.widget().findChildren(QPushButton)
                            if button.accessibleName() == f"{action} {target.name}")

            rows = window.track_scroll.widget().layout()
            self.assertEqual(rows.itemAt(3).widget().text(), "Add row")
            self.assertEqual(len([button for button in window.track_scroll.widget().findChildren(QPushButton)
                                  if button.text() == "Add PNG"]), 2)
            selected_document = window.document
            with patch.object(window, "_sync_audio"):
                target_button("Append new frame to").click()
            self.assertEqual(target.animation.frame_count, 2)
            self.assertEqual(active.animation.frame_count, 1)
            self.assertEqual(project.active_visual_track_id, active.id)
            self.assertIs(window.document, selected_document)

            image = PixelDocument(1, 1, bytes((17, 23, 41, 59)))
            with (patch("fivegraft.timeline_ui.QFileDialog.getOpenFileNames", return_value=(["image.png"], "")),
                  patch("fivegraft.timeline_ui.load_png", return_value=image),
                  patch.object(window, "_sync_audio")):
                target_button("Add PNG to").click()
            self.assertEqual(target.animation.frame_count, 3)
            self.assertEqual(target.animation.active_frame.drawing.pixel(0, 0), (17, 23, 41, 59))
            self.assertEqual(active.animation.frame_count, 1)
            self.assertEqual(project.active_visual_track_id, active.id)
            self.assertIs(window.document, selected_document)
            with patch.object(window, "_sync_audio"):
                window.undo()
            self.assertEqual(window._visual_track(target.id).animation.frame_count, 2)
            self.assertEqual(project.active_visual_track_id, active.id)

            with patch("fivegraft.timeline_ui.QFileDialog.getOpenFileNames", return_value=([], "")):
                target_button("Add PNG to").click()
            self.assertEqual(project.active_visual_track_id, active.id)
            self.assertEqual(window._visual_track(target.id).animation.frame_count, 2)
        finally:
            self.close_window(window)

    def test_frame_context_menu_edits_the_clicked_frame(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        animation = project.active_track.animation
        first = animation.active_frame
        first.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        second = animation.add_frame()
        second.drawing.set_pixel(0, 0, (0, 0, 255, 255))
        animation.active_frame_id = first.id
        window = self.make_window(project)
        try:
            bar_labels = [button.text() for button in window.timeline_panel.findChildren(QPushButton)
                          if button.parentWidget() is window.timeline_panel]
            self.assertNotIn("Duplicate", bar_labels)
            self.assertNotIn("Delete frame", bar_labels)
            cell = next(button for button in window._frame_hover_ticks
                        if "frame 2" in button.accessibleName())
            with patch.object(window, "_show_frame_menu") as show_menu:
                cell.customContextMenuRequested.emit(QPoint(1, 1))
                show_menu.assert_called_once()
            menu = window._frame_menu(project.active_track.id, second.id, 10)
            self.assertEqual([action.text() for action in menu.actions()],
                             ["Duplicate frame", "Delete frame"])
            menu.actions()[0].trigger()
            self.assertEqual(animation.frame_count, 3)
            self.assertEqual(animation.active_frame.drawing.pixel(0, 0), (0, 0, 255, 255))

            menu = window._frame_menu(project.active_track.id, second.id, 10)
            menu.actions()[1].trigger()
            self.assertEqual(animation.frame_count, 2)
            self.assertNotIn(second.id, [frame.id for frame in animation.frames])
            remaining = next(frame for frame in animation.frames if frame.id != first.id)
            window._frame_menu(project.active_track.id, remaining.id, 10).actions()[1].trigger()
            self.assertFalse(window._frame_menu(project.active_track.id, first.id, 0).actions()[1].isEnabled())
        finally:
            self.close_window(window)

    def test_row_selection_composite_visibility_reorder_and_undo(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        bottom = project.active_track
        bottom.animation.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        animation = ProjectAnimation(new_id(), "Blue", 1, 1)
        animation.active_frame.drawing.set_pixel(0, 0, (0, 0, 255, 255))
        top = AnimationTrack(new_id(), "Blue", animation)
        project.add_visual_track(top)
        window = self.make_window(project)
        try:
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 255, 255))
            window._set_track_enabled(top.id, False)
            self.assertEqual(window._stage_display().pixel(0, 0), (255, 0, 0, 255))
            window.undo()
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 255, 255))
            window.redo()
            self.assertEqual(window._stage_display().pixel(0, 0), (255, 0, 0, 255))
            window.undo()
            window._move_track(bottom.id, 1)
            self.assertEqual(window._stage_display().pixel(0, 0), (255, 0, 0, 255))
            window._select_frame(top.id, top.animation.active_frame_id, 0)
            self.assertIs(window.document, project.active_document)
            window.document.set_pixel(0, 0, (0, 255, 0, 255))
            self.assertEqual(project.active_track.animation.active_frame.drawing.pixel(0, 0),
                             (0, 255, 0, 255))
            self.assertEqual(project.visual_tracks[1].animation.active_frame.drawing.pixel(0, 0),
                             (255, 0, 0, 255))
        finally:
            self.close_window(window)

    def test_playback_end_holds_final_composite_and_selects_final_frame(self):
        project = Project.create(width=2, height=1)
        bottom = project.active_track
        bottom.animation.fps = 120
        bottom.animation.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        animation = ProjectAnimation(new_id(), "Last", 2, 1, fps=120)
        first = animation.active_frame
        first.drawing.set_pixel(1, 0, (0, 255, 0, 255))
        last = animation.add_frame()
        last.drawing.set_pixel(1, 0, (0, 0, 255, 255))
        animation.active_frame_id = first.id
        project.add_visual_track(AnimationTrack(new_id(), "Last", animation))
        project.mark_saved()
        window = self.make_window(project)
        try:
            clock = FakeClock()
            window._play_clock = clock
            window.toggle_play()
            # Skip straight past the end, as can happen with a delayed timer.
            clock.value = 1000
            window._play_step()
            self.assertFalse(window._play_timer.isActive())
            self.assertEqual(project.playhead_tick, project.duration_ticks)
            self.assertEqual(animation.active_frame_id, last.id)
            self.assertIs(window.document, last.drawing)
            self.assertEqual(window._stage_display().pixel(1, 0), (0, 0, 255, 255))
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 0, 0))
            self.assertEqual(window.preview.image.pixelColor(1, 0).getRgb(), (0, 0, 255, 255))
            self.assertIsNotNone(window.preview.selection_bounds)
            self.assertFalse(project.dirty)
            # Export/model timing still excludes the exact end boundary.
            self.assertEqual(project.composite(project.duration_ticks).pixel(1, 0), (0, 0, 0, 0))
            window.seek(0)
            window.seek(project.duration_ticks)
            self.assertIs(window.document, last.drawing)
            self.assertEqual(window._stage_display().pixel(1, 0), (0, 0, 255, 255))
            self.assertTrue(window._pick_stage_animation(1, 0))
            window._finish_stage_move(False)
            window.toggle_play()
            self.assertEqual(project.playhead_tick, 0)
            self.assertIs(window.document, first.drawing)
        finally:
            self.close_window(window)

    def test_end_preview_preserves_intentionally_transparent_final_frame(self):
        project = Project.create(width=1, height=1)
        animation = project.active_track.animation
        animation.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        last = animation.add_frame()
        window = self.make_window(project)
        try:
            window.seek(0)
            self.assertEqual(window._stage_display().pixel(0, 0), (255, 0, 0, 255))
            window.seek(project.duration_ticks)
            self.assertEqual(window._stage_display().pixel(0, 0), (0, 0, 0, 0))
            self.assertIs(window.document, last.drawing)
        finally:
            self.close_window(window)

    def test_audio_players_seek_and_cleanup(self):
        project = Project.create(width=1, height=1)
        for index in range(2):
            clip = AudioClip(new_id(), "audio/wav", b"RIFFdata" + bytes([index]), 1000)
            project.add_audio_track(AudioTrack(new_id(), f"Audio {index}", clip,
                                               start_tick=index * 10))
        window = self.make_window(project)
        try:
            self.assertEqual(len(window._audio_players), 2)
            paths = [entry[2] for entry in window._audio_players.values()]
            self.assertTrue(all(path.exists() for path in paths))
            window.seek(30)
            self.assertEqual(window.project.playhead_tick, 30)
            clock = FakeClock()
            window._play_clock = clock
            window.toggle_play()
            clock.value = 5000
            window._play_step()
            self.assertEqual(window._play_tick, project.duration_ticks)
            self.assertFalse(window._play_timer.isActive())
            with patch("fivegraft.timeline_ui.QMessageBox.question",
                       return_value=QMessageBox.StandardButton.Yes):
                window._remove_audio(project.audio_tracks[0].id)
            self.assertEqual(len(window._audio_players), 1)
        finally:
            self.close_window(window)
        self.assertTrue(all(not path.exists() for path in paths))

    def test_timeline_export_buttons_use_whole_project_and_close_progress(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        window = self.make_window(project)
        try:
            buttons = window.sections["animation_exchange"].findChildren(QPushButton)
            self.assertEqual([button.text() for button in buttons], [
                "Export selected frame PNG", "Export selected row APNG", "Export selected row MP4",
                "Export entire timeline APNG", "Export entire timeline MP4"])
            progress = Mock()
            update = lambda current, total: True
            destination = Path("timeline.png")
            with (patch.object(window, "_choose_animation_export", return_value=destination) as choose,
                  patch.object(window, "_progress_callback", return_value=(progress, update)),
                  patch("fivegraft.timeline_export.save_timeline_apng") as export):
                buttons[3].click()
                export.assert_called_once_with(destination, project, progress=update)
                self.assertEqual(choose.call_args.kwargs["name"], project.name)
                progress.close.assert_called_once()

            progress.reset_mock()
            destination = Path("timeline.mp4")
            with (patch.object(window, "_choose_animation_export", return_value=destination),
                  patch.object(window, "_progress_callback", return_value=(progress, update)),
                  patch("fivegraft.timeline_ui.QInputDialog.getInt", side_effect=[(30, True), (2, True)]),
                  patch("fivegraft.main_window.QColorDialog.getColor", return_value=QColor("#123456")),
                  patch("fivegraft.timeline_export.save_timeline_mp4") as export):
                buttons[4].click()
                export.assert_called_once_with(destination, project, fps=30,
                                               background=(18, 52, 86), enlarge=2, progress=update)
                progress.close.assert_called_once()
            self.assertFalse(project.dirty)
        finally:
            self.close_window(window)

    def test_imports_append_atomically_and_labels_are_explicit(self):
        window = self.make_window()
        try:
            labels = [button.text() for button in window.findChildren(QPushButton)]
            for label in ("Export selected row APNG", "Export selected row MP4",
                          "Export entire timeline APNG", "Export entire timeline MP4"):
                self.assertIn(label, labels)
            for label in ("+ Animation", "+ Audio", "+ APNG", "+ MP4"):
                self.assertNotIn(label, labels)
            animation = ProjectAnimation(new_id(), "APNG", 2, 2)
            with (patch("fivegraft.timeline_ui.QFileDialog.getOpenFileName",
                        return_value=("sample.png", "")),
                  patch("fivegraft.timeline_ui.load_apng", return_value=(animation, 0.0))):
                window.import_apng()
            self.assertEqual(len(window.project.visual_tracks), 2)
            self.assertIs(window.project.active_track.animation, animation)
            clip = AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000)
            movie = ProjectAnimation(new_id(), "Video", 2, 2)
            with (patch("fivegraft.timeline_ui.QFileDialog.getOpenFileName",
                        return_value=("sample.mp4", "")),
                  patch("fivegraft.timeline_ui.probe_mp4",
                        return_value={"fps": 12, "duration": 1, "has_audio": True}),
                  patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(12, True)),
                  patch.object(window, "_progress_callback",
                               return_value=(type("Progress", (), {"close": lambda self: None})(),
                                             lambda current, total: True)),
                  patch("fivegraft.timeline_ui.load_mp4", return_value=(movie, clip))):
                window.import_mp4()
            self.assertEqual(len(window.project.visual_tracks), 3)
            self.assertIs(window.project.active_track.animation, movie)
            self.assertEqual(len(window.project.audio_tracks), 1)
            second_movie = ProjectAnimation(new_id(), "Video two", 2, 2)
            second_clip = AudioClip(new_id(), "audio/wav", b"RIFFdata2", 1500)
            with (patch("fivegraft.timeline_ui.QFileDialog.getOpenFileName",
                        return_value=("second.mp4", "")),
                  patch("fivegraft.timeline_ui.probe_mp4",
                        return_value={"fps": 12, "duration": 1, "has_audio": True}),
                  patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(12, True)),
                  patch.object(window, "_progress_callback",
                               return_value=(type("Progress", (), {"close": lambda self: None})(),
                                             lambda current, total: True)),
                  patch("fivegraft.timeline_ui.load_mp4", return_value=(second_movie, second_clip))):
                window.import_mp4()
            self.assertEqual(len(window.project.visual_tracks), 4)
            self.assertIs(window.project.active_track.animation, second_movie)
            self.assertEqual(len(window.project.audio_tracks), 2)
            self.assertEqual(len(window._audio_players), 2)
            before = window.project.snapshot()
            with (patch("fivegraft.timeline_ui.QFileDialog.getOpenFileName",
                        return_value=("broken.mp4", "")),
                  patch("fivegraft.timeline_ui.probe_mp4",
                        return_value={"fps": 12, "duration": 1, "has_audio": True}),
                  patch("fivegraft.timeline_ui.QInputDialog.getInt", return_value=(12, True)),
                  patch.object(window, "_progress_callback",
                               return_value=(type("Progress", (), {"close": lambda self: None})(),
                                             lambda current, total: True)),
                  patch("fivegraft.timeline_ui.load_mp4", side_effect=ValueError("audio failed")),
                  patch("fivegraft.timeline_ui.QMessageBox.warning")):
                window.import_mp4()
            self.assertEqual(len(window.project.visual_tracks), len(before[2]))
            self.assertEqual(len(window.project.audio_tracks), len(before[3]))
        finally:
            self.close_window(window)

    def test_editing_nonintegral_fps_frame_shows_selected_source(self):
        project = Project.create(width=1, height=1)
        animation = project.active_track.animation
        animation.fps = 7
        second = animation.add_frame()
        second.drawing.set_pixel(0, 0, (1, 2, 3, 255))
        window = self.make_window(project)
        try:
            window._select_frame(project.active_track.id, second.id, 17)
            self.assertEqual(window._play_tick, 17)
            hovered = next(button for button, tick in window._frame_hover_ticks.items() if tick == 18)
            window.eventFilter(hovered, QEvent(QEvent.Type.Enter))
            self.assertEqual(window._stage_display().pixel(0, 0), (1, 2, 3, 255))
            window.eventFilter(hovered, QEvent(QEvent.Type.Leave))
            window._before_canvas_edit()
            self.assertEqual(window._play_tick, 18)
            window.document.set_pixel(0, 0, (4, 5, 6, 255))
            self.assertEqual(window._stage_display().pixel(0, 0), (4, 5, 6, 255))
        finally:
            self.close_window(window)

    def test_ruler_drag_survives_frame_changes(self):
        for offset in (0, 200):
            with self.subTest(scroll_offset=offset):
                project = Project.create(width=1, height=1, initially_saved=True)
                animation = project.active_track.animation
                for _ in range(40):
                    animation.add_frame()
                window = self.make_window(project)
                try:
                    window.show()
                    self.app.processEvents()
                    scroll = window._timeline_scrolls[0]
                    scroll.horizontalScrollBar().setValue(offset)
                    ruler = window._timeline_lanes[0]
                    base_tick = round(offset / window._tick_scale)

                    def check_seek(tick):
                        self.app.processEvents()
                        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                        self.assertIs(window._timeline_lanes[0], ruler)
                        self.assertIs(window._timeline_scrolls[0], scroll)
                        self.assertTrue(ruler.isVisible())
                        self.assertEqual(scroll.horizontalScrollBar().value(), offset)
                        self.assertEqual(project.playhead_tick, tick)
                        self.assertIs(window.document, project.active_track.frame_at_tick(tick).drawing)
                        self.assertIs(window.document, project.active_document)
                        self.assertTrue(all(marker.x() == round(tick * window._tick_scale)
                                            for marker in window._playhead_markers))

                    point = QPoint(round((base_tick + 1) * window._tick_scale), 10)
                    QTest.mousePress(ruler, Qt.MouseButton.LeftButton, pos=point)
                    check_seek(base_tick + 1)
                    # Cross frames in both directions, including outside the ruler vertically.
                    for delta, y in ((15, 10), (25, -5), (12, 10)):
                        tick = base_tick + delta
                        point = QPoint(round(tick * window._tick_scale), y)
                        event = QMouseEvent(QEvent.Type.MouseMove, point, ruler.mapToGlobal(point),
                                            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                            Qt.KeyboardModifier.NoModifier)
                        self.app.sendEvent(ruler, event)
                        check_seek(tick)
                    QTest.mouseRelease(ruler, Qt.MouseButton.LeftButton, pos=point)
                    point += QPoint(40, 0)
                    event = QMouseEvent(QEvent.Type.MouseMove, point, ruler.mapToGlobal(point),
                                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                                        Qt.KeyboardModifier.NoModifier)
                    self.app.sendEvent(ruler, event)
                    self.assertEqual(project.playhead_tick, base_tick + 12)
                finally:
                    self.close_window(window)

    def test_ruler_and_rows_share_horizontal_scroll(self):
        project = Project.create(width=1, height=1)
        animation = project.active_track.animation
        for _ in range(40):
            animation.add_frame()
        second = ProjectAnimation(new_id(), "Second", 1, 1)
        project.add_visual_track(AnimationTrack(new_id(), "Second", second, start_tick=70))
        window = self.make_window(project)
        try:
            window.show()
            self.app.processEvents()
            ruler = window._timeline_scrolls[0]
            ruler.horizontalScrollBar().setValue(200)
            self.assertTrue(all(scroll.horizontalScrollBar().value() == 200
                                for scroll in window._timeline_scrolls))
            starts = [lane.mapTo(window, QPoint(0, 0)).x() for lane in window._timeline_lanes]
            self.assertEqual(starts, [starts[0]] * len(starts))
            ruler.horizontalScrollBar().setValue(ruler.horizontalScrollBar().maximum())
            self.assertEqual(len({scroll.horizontalScrollBar().value()
                                  for scroll in window._timeline_scrolls}), 1)
        finally:
            self.close_window(window)

    def test_unsaved_visual_row_removal_requires_confirmation(self):
        window = self.make_window()
        try:
            window.add_animation_track()
            track_id = window.project.active_track.id
            with patch("fivegraft.timeline_ui.QMessageBox.question",
                       return_value=QMessageBox.StandardButton.No):
                window._remove_visual(track_id)
            self.assertEqual(len(window.project.visual_tracks), 2)
            with patch("fivegraft.timeline_ui.QMessageBox.question",
                       return_value=QMessageBox.StandardButton.Yes):
                window._remove_visual(track_id)
            self.assertEqual(len(window.project.visual_tracks), 1)
        finally:
            self.close_window(window)


if __name__ == "__main__":
    unittest.main()
