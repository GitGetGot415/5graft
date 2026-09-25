import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtGui import QColor

from fivegraft.main_window import CanvasResizeDialog, CanvasSizeDialog, MainWindow
from fivegraft.canvas import CanvasWidget
from fivegraft.model import PixelDocument
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings


class AnimationUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_empty_animation_workspace_hides_and_protects_selected_image(self):
        project = Project.create(width=3, height=2, initially_saved=True)
        project.active_document.set_pixel(1, 1, (90, 20, 10, 255))
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(project)
        try:
            self.assertEqual(window.resize_button.text(), "Resize Image")
            window.workspace_tabs.setCurrentIndex(1)
            self.assertIsNot(window.document, project.active_document)
            self.assertIs(window.canvas_stack.currentWidget(), window.empty_animation_label)
            self.assertEqual(window.dimensions.text(), "No animation selected")
            self.assertTrue(window.preview.pixmap().isNull())
            self.assertEqual(window.resize_button.text(), "Resize Animation")
            self.assertFalse(window.resize_button.isEnabled())
            with patch.object(CanvasResizeDialog, "exec", side_effect=AssertionError("resize dialog opened")):
                window.resize_canvas()
            self.assertEqual((project.width, project.height), (3, 2))
            self.assertEqual(project.active_document.pixel(1, 1), (90, 20, 10, 255))
            with (patch.object(CanvasSizeDialog, "exec", return_value=QDialog.DialogCode.Accepted),
                  patch("fivegraft.main_window.QInputDialog.getInt", return_value=(12, True))):
                window.add_animation()
            self.assertIs(window.canvas_stack.currentWidget(), window.canvas)
            self.assertIs(window.document, project.active_animation.active_shot.drawing)
            self.assertTrue(window.resize_button.isEnabled())
            window.workspace_tabs.setCurrentIndex(0)
            self.assertIs(window.document, project.active_document)
            self.assertIs(window.canvas_stack.currentWidget(), window.canvas)
            self.assertEqual(window.resize_button.text(), "Resize Image")
            self.assertTrue(window.resize_button.isEnabled())
        finally:
            with patch.object(window, "_confirm_unsaved", return_value=True):
                window.close()

    def test_top_resize_button_resizes_animation_only(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        project.active_document.set_pixel(1, 1, (90, 20, 10, 255))
        animation = project.add_animation(width=3, height=2)
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(project)
        try:
            self.assertEqual(window.workspace_tabs.currentIndex(), 1)
            self.assertIs(window.document, animation.active_shot.drawing)
            window.workspace_tabs.setCurrentIndex(1)
            self.assertEqual(window.resize_button.text(), "Resize Animation")
            self.assertTrue(window.resize_button.isEnabled())

            def accept_with_new_size(dialog):
                dialog.width_input.setValue(4)
                dialog.height_input.setValue(3)
                return QDialog.DialogCode.Accepted

            with patch.object(CanvasResizeDialog, "exec", accept_with_new_size):
                window.resize_button.click()
            self.assertEqual((animation.width, animation.height), (4, 3))
            self.assertEqual((project.width, project.height), (2, 2))
            self.assertEqual(project.active_document.pixel(1, 1), (90, 20, 10, 255))
            self.assertEqual(window.workspace_tabs.currentIndex(), 1)
        finally:
            with patch.object(window, "_confirm_unsaved", return_value=True):
                window.close()

    def test_switch_draw_undo_and_reopen(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        animation = project.add_animation(width=4, height=3, fps=12)
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(project)
        try:
            window.workspace_tabs.setCurrentIndex(1)
            self.assertIs(window.document, animation.active_shot.drawing)
            window.add_shot()
            self.assertEqual(len(animation.shots), 2)
            window.document.begin_action()
            window.document.set_pixel(1, 1, (10, 20, 30, 40))
            window.document.commit_action()
            window._canvas_edited()
            self.assertEqual(animation.shots[0].drawing.pixel(1, 1), (0, 0, 0, 0))
            self.assertTrue(project.dirty)
            window.undo()
            self.assertEqual(project.active_animation.active_shot.drawing.pixel(1, 1), (0, 0, 0, 0))
            window.redo()
            self.assertEqual(project.active_animation.active_shot.drawing.pixel(1, 1), (10, 20, 30, 40))
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "ui.5graft"
                save_project(path, project)
                loaded = load_project(path)
                self.assertFalse(loaded.dirty)
                self.assertEqual(loaded.active_animation.active_shot.drawing.pixel(1, 1), (10, 20, 30, 40))
        finally:
            with patch.object(window, "_confirm_unsaved", return_value=True):
                window.close()

    def test_deleting_last_shot_keeps_playhead_inside_shorter_timeline(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        animation = project.add_animation(width=2, height=2)
        animation.set_hold(animation.active_shot_id, 24)
        animation.add_shot()
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(project)
        try:
            self.assertEqual(window._play_tick, 24)
            window._hover_tick = 24
            window.delete_shot()
            self.assertEqual(animation.total_ticks, 24)
            self.assertEqual(window._play_tick, 0)
            self.assertIsNone(window._hover_tick)
            self.assertEqual(window.scrubber.maximum(), 23)
            self.assertEqual(window.scrubber.value(), 0)
            self.assertIs(window.document, animation.active_shot.drawing)
            window._stage_display(0, 0)
            window.undo()
            self.assertEqual(project.active_animation.total_ticks, 25)
        finally:
            with patch.object(window, "_confirm_unsaved", return_value=True):
                window.close()

    def test_shortening_hold_clamps_scrubber_preview_and_hover(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        animation = project.add_animation(width=2, height=2)
        animation.set_hold(animation.active_shot_id, 24)
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(project)
        try:
            window.scrubber.setValue(23)
            window._hover_tick = 23
            window.hold_control.setValue(12)
            self.assertEqual(animation.total_ticks, 12)
            self.assertEqual(window._play_tick, 11)
            self.assertIsNone(window._hover_tick)
            self.assertEqual(window.scrubber.maximum(), 11)
            self.assertEqual(window.scrubber.value(), 11)
            window._stage_display(0, 0)
        finally:
            with patch.object(window, "_confirm_unsaved", return_value=True):
                window.close()

    def test_onion_tint_preserves_alpha_and_source_pixels(self):
        source = PixelDocument(1, 1, bytes((12, 34, 56, 128)))
        tinted = CanvasWidget._onion_image(source, QColor("#FF0000"))
        color = tinted.pixelColor(0, 0)
        self.assertEqual((color.red(), color.green(), color.blue(), color.alpha()),
                         (255, 0, 0, 128))
        self.assertEqual(source.pixel(0, 0), (12, 34, 56, 128))

    def test_thumbnails_reuse_unchanged_shots_and_refresh_linked_art(self):
        project = Project.create(width=1, height=1)
        animation = project.add_animation(width=1, height=1)
        source = animation.add_source("Image", image_id=project.active_image_id)
        animation.add_instance(source.id)
        second = animation.add_shot().id
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(project)
        try:
            window.workspace_tabs.setCurrentIndex(1)
            previous = window._timeline_thumbnails[second][1]
            window._refresh()
            self.assertIs(window._timeline_thumbnails[second][1], previous)
            project.active_document.set_pixel(0, 0, (90, 20, 10, 255))
            window._refresh()
            self.assertIsNot(window._timeline_thumbnails[second][1], previous)
            self.assertEqual(animation.render(project, 1).pixel(0, 0), (90, 20, 10, 255))
        finally:
            with patch.object(window, "_confirm_unsaved", return_value=True):
                window.close()

    def test_scrubbing_leaves_source_editing_and_manual_step_stops_playback(self):
        project = Project.create(width=1, height=1)
        animation = project.add_animation(width=1, height=1)
        animation.add_shot()
        source = animation.add_source("Independent", document=PixelDocument(1, 1))
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            window = MainWindow(project)
        try:
            window.workspace_tabs.setCurrentIndex(1)
            window.source_list.setCurrentRow(0)
            window.edit_source()
            self.assertIs(window.document, source.document)
            window.scrubber.setValue(0)
            self.assertIsNone(window._editing_source_id)
            self.assertIs(window.document, animation.shots[0].drawing)
            window.toggle_play()
            self.assertTrue(window._play_timer.isActive())
            window.first_shot()
            self.assertFalse(window._play_timer.isActive())
            self.assertEqual(animation.active_shot_id, animation.shots[0].id)
        finally:
            with patch.object(window, "_confirm_unsaved", return_value=True):
                window.close()


if __name__ == "__main__":
    unittest.main()
