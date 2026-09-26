import os
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest

from fivegraft.animation import AudioClip, ProjectAnimation, new_id
from fivegraft.main_window import MainWindow
from fivegraft.model import PixelDocument
from fivegraft.project import AnimationTrack, AudioTrack, Project
from fivegraft.settings import AppSettings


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

    def test_timeline_add_menus_and_row_header_layout(self):
        window = self.make_window()
        try:
            window.show()
            self.app.processEvents()
            buttons = window.timeline_panel.findChildren(QPushButton)
            add_row = next(button for button in buttons if button.text() == "Add row")
            add_to_animation = next(button for button in buttons if button.text() == "Add to animation")
            self.assertEqual([action.text() for action in add_row.menu().actions()],
                             ["Animation", "Audio", "APNG", "MP4"])
            self.assertEqual([action.text() for action in add_to_animation.menu().actions()],
                             ["PNGs", "New frame"])
            self.assertIs(add_row.parentWidget(), window.track_scroll.widget())
            self.assertGreater(add_row.y(), add_to_animation.mapTo(add_row.parentWidget(), QPoint(0, 0)).y())
            self.assertIs(add_to_animation.parentWidget(), window._timeline_lanes[1])
            frame = next(iter(window._frame_hover_ticks))
            self.assertGreater(add_to_animation.x(), frame.geometry().right())
            toolbar_labels = [button.text() for button in buttons
                              if button.parentWidget() is window.timeline_panel]
            self.assertNotIn("Add row", toolbar_labels)
            self.assertNotIn("Add to animation", toolbar_labels)

            name = window.project.active_track.name
            controls = next(button for button in buttons if button.accessibleName() == f"Raise {name}").parentWidget()
            row_buttons = controls.findChildren(QPushButton)
            self.assertEqual([button.accessibleName() for button in row_buttons],
                             [f"Raise {name}", f"Lower {name}"])
            self.assertEqual(row_buttons[0].x(), row_buttons[1].x())
            self.assertLess(row_buttons[0].y(), row_buttons[1].y())
            self.assertEqual(controls.parentWidget().width(), 280)
            self.assertLess(add_row.width(), controls.parentWidget().width())
            self.assertFalse({label.text() for label in window.track_scroll.findChildren(QLabel)}
                             & {"ANIMATION", "AUDIO", "MP4", "APNG"})

            add_to_animation.menu().actions()[1].trigger()
            self.assertEqual(len(window.project.active_track.animation.frames), 2)
            add_row.menu().actions()[0].trigger()
            self.assertEqual(len(window.project.visual_tracks), 2)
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

    def test_row_add_menus_target_inactive_animation_and_follow_all_rows(self):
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

            def target_menu():
                return next(button for button in window.track_scroll.widget().findChildren(QPushButton)
                            if button.accessibleName() == f"Add to animation {target.name}").menu()

            rows = window.track_scroll.widget().layout()
            self.assertEqual(rows.itemAt(3).widget().text(), "Add row")
            self.assertEqual(len([button for button in window.track_scroll.widget().findChildren(QPushButton)
                                  if button.text() == "Add to animation"]), 2)
            selected_document = window.document
            with patch.object(window, "_sync_audio"):
                target_menu().actions()[1].trigger()
            self.assertEqual(target.animation.frame_count, 2)
            self.assertEqual(active.animation.frame_count, 1)
            self.assertEqual(project.active_visual_track_id, active.id)
            self.assertIs(window.document, selected_document)

            image = PixelDocument(1, 1, bytes((17, 23, 41, 59)))
            with (patch("fivegraft.timeline_ui.QFileDialog.getOpenFileNames", return_value=(["image.png"], "")),
                  patch("fivegraft.timeline_ui.load_png", return_value=image),
                  patch.object(window, "_sync_audio")):
                target_menu().actions()[0].trigger()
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
                target_menu().actions()[0].trigger()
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

    def test_imports_append_atomically_and_labels_are_explicit(self):
        window = self.make_window()
        try:
            labels = [button.text() for button in window.findChildren(QPushButton)]
            for label in ("+ Animation", "+ Audio", "+ APNG", "+ MP4",
                          "Export selected row APNG", "Export selected row MP4"):
                self.assertIn(label, labels)
            animation = ProjectAnimation(new_id(), "APNG", 2, 2)
            with (patch("fivegraft.timeline_ui.QFileDialog.getOpenFileName",
                        return_value=("sample.png", "")),
                  patch("fivegraft.timeline_ui.load_apng", return_value=(animation, 0.0))):
                window.import_apng()
            self.assertEqual([t.source_kind for t in window.project.visual_tracks],
                             ["animation", "apng"])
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
            self.assertEqual([t.source_kind for t in window.project.visual_tracks],
                             ["animation", "apng", "mp4"])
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
            self.assertEqual([t.source_kind for t in window.project.visual_tracks],
                             ["animation", "apng", "mp4", "mp4"])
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
