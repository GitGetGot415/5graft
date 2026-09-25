import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QDialog

from fivegraft.canvas import CanvasWidget
from fivegraft.main_window import CanvasResizeDialog, CanvasSizeDialog, MainWindow
from fivegraft.model import PixelDocument
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings


class AnimationUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window_for(self, project):
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            return MainWindow(project)

    def close_window(self, window):
        with patch.object(window, "_confirm_unsaved", return_value=True):
            window.close()

    def test_empty_workspace_and_new_animation_selects_first_frame(self):
        project = Project.create(width=3, height=2, initially_saved=True)
        project.active_document.set_pixel(1, 1, (90, 20, 10, 255))
        window = self.window_for(project)
        try:
            window.workspace_tabs.setCurrentIndex(1)
            self.assertIs(window.canvas_stack.currentWidget(), window.empty_animation_label)
            self.assertEqual(window.dimensions.text(), "No animation selected")
            self.assertFalse(window.resize_button.isEnabled())
            self.assertFalse(window.sections["image_align"].isEnabled())
            self.assertFalse(window.sections["image_align"].is_expanded())
            with patch.object(CanvasResizeDialog, "exec", side_effect=AssertionError("dialog opened")):
                window.resize_canvas()
            with (patch.object(CanvasSizeDialog, "exec", return_value=QDialog.DialogCode.Accepted),
                  patch("fivegraft.main_window.QInputDialog.getInt", return_value=(12, True))):
                window.add_animation()
            self.assertEqual(window.timeline_list.count(), 1)
            self.assertIs(window.document, project.active_animation.active_frame.drawing)
            self.assertTrue(window.resize_button.isEnabled())
            self.assertTrue(window.sections["image_align"].isEnabled())
            window.workspace_tabs.setCurrentIndex(0)
            self.assertIs(window.document, project.active_document)
            self.assertEqual(project.active_document.pixel(1, 1), (90, 20, 10, 255))
        finally:
            self.close_window(window)

    def test_shared_align_controls_move_only_selected_frame_and_use_animation_undo(self):
        project = Project.create(width=3, height=3, initially_saved=True)
        project.active_document.set_pixel(0, 0, (255, 0, 0, 255))
        animation = project.add_animation(width=3, height=3)
        animation.active_frame.drawing.set_pixel(0, 0, (0, 255, 0, 255))
        selected = animation.add_frame()
        selected.drawing.set_pixel(0, 0, (0, 0, 255, 128))
        window = self.window_for(project)
        try:
            window.sections["image_align"].set_expanded(True)
            self.assertEqual(window.center_image_button.accessibleName(),
                             "Center active frame on canvas")
            window.image_alignment_buttons[("bottom", "right")].click()
            self.assertEqual(selected.drawing.pixel(2, 2), (0, 0, 255, 128))
            self.assertEqual(selected.drawing.pixel(0, 0), (0, 0, 0, 0))
            self.assertEqual(animation.frames[0].drawing.pixel(0, 0), (0, 255, 0, 255))
            self.assertEqual(project.active_document.pixel(0, 0), (255, 0, 0, 255))
            window.undo()
            self.assertEqual(project.active_animation.active_frame.drawing.pixel(0, 0),
                             (0, 0, 255, 128))
            window.redo()
            self.assertEqual(project.active_animation.active_frame.drawing.pixel(2, 2),
                             (0, 0, 255, 128))
        finally:
            self.close_window(window)

    def test_frames_are_individually_selectable_editable_and_undoable(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        animation = project.add_animation(width=2, height=2)
        window = self.window_for(project)
        try:
            self.assertIs(window.document, animation.active_frame.drawing)
            window.add_frame()
            self.assertEqual(window.timeline_list.count(), 2)
            self.assertEqual(animation.frame_count, 2)
            window.document.begin_action()
            window.document.set_pixel(1, 1, (10, 20, 30, 40))
            window.document.commit_action()
            window._canvas_edited()
            self.assertEqual(animation.frames[0].drawing.pixel(1, 1), (0, 0, 0, 0))
            window.timeline_list.setCurrentRow(0)
            self.assertIs(window.document, animation.frames[0].drawing)
            window.timeline_list.setCurrentRow(1)
            window.undo()
            self.assertEqual(project.active_animation.frames[1].drawing.pixel(1, 1), (0, 0, 0, 0))
            window.redo()
            self.assertEqual(project.active_animation.frames[1].drawing.pixel(1, 1), (10, 20, 30, 40))
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "ui.5graft"
                save_project(path, project)
                self.assertEqual(load_project(path).active_animation.frames[1].drawing.pixel(1, 1),
                                 (10, 20, 30, 40))
        finally:
            self.close_window(window)

    def test_add_image_and_import_png_copy_pixels_into_frames(self):
        project = Project.create(width=1, height=1)
        project.active_document.set_pixel(0, 0, (90, 20, 10, 128))
        animation = project.add_animation(width=2, height=2)
        window = self.window_for(project)
        try:
            with patch("fivegraft.main_window.QInputDialog.getItem",
                       return_value=("1. Image 1 [1×1]", True)):
                window.add_image_frame()
            self.assertEqual(animation.frame_count, 2)
            self.assertEqual(animation.frames[1].drawing.pixel(0, 0), (90, 20, 10, 128))
            self.assertEqual(animation.frames[1].drawing.pixel(1, 1), (0, 0, 0, 0))
            project.active_document.set_pixel(0, 0, (1, 2, 3, 4))
            self.assertEqual(animation.frames[1].drawing.pixel(0, 0), (90, 20, 10, 128))
            with tempfile.TemporaryDirectory() as folder:
                a = Path(folder) / "a.png"
                b = Path(folder) / "b.png"
                Image.new("RGBA", (2, 2), (1, 2, 3, 4)).save(a)
                Image.new("RGBA", (2, 2), (5, 6, 7, 8)).save(b)
                with patch("fivegraft.main_window.QFileDialog.getOpenFileNames",
                           return_value=([str(b), str(a)], "")):
                    window.import_png_frames()
            self.assertEqual(animation.frame_count, 4)
            self.assertEqual(animation.frames[2].drawing.pixel(0, 0), (1, 2, 3, 4))
            self.assertEqual(animation.frames[3].drawing.pixel(0, 0), (5, 6, 7, 8))
            with tempfile.TemporaryDirectory() as folder:
                invalid = Path(folder) / "broken.png"
                invalid.write_bytes(b"not a PNG")
                with (patch("fivegraft.main_window.QFileDialog.getOpenFileNames",
                            return_value=([str(invalid)], "")),
                      patch("fivegraft.main_window.QMessageBox.warning")):
                    window.import_png_frames()
            self.assertEqual(animation.frame_count, 4)
        finally:
            self.close_window(window)

    def test_deleting_frame_updates_selection_and_onion_skins(self):
        project = Project.create(width=2, height=2)
        animation = project.add_animation(width=2, height=2)
        animation.add_frame()
        animation.add_frame()
        window = self.window_for(project)
        try:
            self.assertEqual(window._play_tick, 2)
            window.onion_enabled.setChecked(True)
            window.timeline_list.setCurrentRow(1)
            self.assertEqual(window._play_tick, 1)
            window.delete_frame()
            self.assertEqual(animation.frame_count, 2)
            self.assertEqual(window.timeline_list.count(), 2)
            self.assertEqual(window._play_tick, 1)
            self.assertIs(window.document, animation.active_frame.drawing)
            window.timeline_list.setCurrentRow(0)
            self.assertEqual(window._play_tick, 0)
            window.timeline_list.setCurrentRow(1)
            self.assertEqual(window._play_tick, 1)
        finally:
            self.close_window(window)

    def test_shared_onion_section_tracks_each_tab_and_keeps_its_enable_state(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        first_image = project.active_document
        project.add_image()
        animation = project.add_animation(width=2, height=2)
        animation.add_frame()
        project.mark_saved()
        window = self.window_for(project)
        try:
            window.show()
            self.app.processEvents()
            section = window.sections["onion_skins"]
            with patch("fivegraft.main_window.save_settings"):
                section.set_expanded(True)
            self.assertFalse(window.workspace_tabs.isAncestorOf(section))
            self.assertTrue(window.image_onion_options.isHidden())
            self.assertFalse(window.animation_onion_options.isHidden())
            self.assertFalse(window.onion_enabled.isChecked())

            window.onion_enabled.setChecked(True)
            self.assertEqual(window.canvas.onion_documents, [animation.frames[0].drawing])
            window.workspace_tabs.setCurrentIndex(0)
            self.assertTrue(window.onion_enabled.isChecked())
            self.assertFalse(window.image_onion_options.isHidden())
            self.assertTrue(window.animation_onion_options.isHidden())
            self.assertEqual(window.canvas.onion_documents, [first_image])
            with patch("fivegraft.main_window.save_settings"):
                window.onion_enabled.setChecked(False)
            self.assertEqual(window.canvas.onion_documents, [])

            window.workspace_tabs.setCurrentIndex(1)
            self.assertTrue(window.onion_enabled.isChecked())
            self.assertEqual(window.canvas.onion_documents, [animation.frames[0].drawing])
            window.workspace_tabs.setCurrentIndex(0)
            self.assertFalse(window.onion_enabled.isChecked())
            self.assertFalse(project.dirty)
        finally:
            self.close_window(window)

    def test_resizing_animation_affects_all_frames_only(self):
        project = Project.create(width=2, height=2)
        animation = project.add_animation(width=3, height=2)
        animation.add_frame()
        window = self.window_for(project)
        try:
            def accept_with_new_size(dialog):
                dialog.width_input.setValue(4)
                dialog.height_input.setValue(3)
                return QDialog.DialogCode.Accepted

            with patch.object(CanvasResizeDialog, "exec", accept_with_new_size):
                window.resize_button.click()
            self.assertEqual((animation.width, animation.height), (4, 3))
            self.assertEqual([(frame.drawing.width, frame.drawing.height)
                              for frame in animation.frames], [(4, 3), (4, 3)])
            self.assertEqual((project.width, project.height), (2, 2))
        finally:
            self.close_window(window)

    def test_onion_tint_preserves_alpha_and_frame_pixels(self):
        frame = PixelDocument(1, 1, bytes((12, 34, 56, 128)))
        tinted = CanvasWidget._onion_image(frame, QColor("#FF0000"))
        color = tinted.pixelColor(0, 0)
        self.assertEqual((color.red(), color.green(), color.blue(), color.alpha()),
                         (255, 0, 0, 128))
        self.assertEqual(frame.pixel(0, 0), (12, 34, 56, 128))


if __name__ == "__main__":
    unittest.main()
