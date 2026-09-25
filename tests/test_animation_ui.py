import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from fivegraft.animation import ProjectAnimation, new_id
from fivegraft.main_window import CanvasResizeDialog, MainWindow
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

    def test_new_project_has_one_canvas_and_selectable_timeline_frame(self):
        project = Project.create(width=3, height=2, initially_saved=True)
        window = self.window_for(project)
        try:
            self.assertFalse(hasattr(window, "workspace_tabs"))
            self.assertFalse(hasattr(window, "image_list"))
            self.assertFalse(hasattr(window, "animation_list"))
            self.assertEqual(window.timeline_list.count(), 1)
            self.assertIs(window.document, project.animation.active_frame.drawing)
            self.assertEqual(window.dimensions.text(), "3 x 2")
            window.add_frame()
            self.assertEqual(window.timeline_list.count(), 2)
            window.timeline_list.setCurrentRow(0)
            self.assertIs(window.document, project.animation.frames[0].drawing)
        finally:
            self.close_window(window)

    def test_frame_edits_and_alignment_are_undoable_without_affecting_other_frames(self):
        project = Project.create(width=3, height=3, initially_saved=True)
        animation = project.animation
        animation.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        selected = animation.add_frame()
        selected.drawing.set_pixel(0, 0, (0, 0, 255, 128))
        window = self.window_for(project)
        try:
            window.image_alignment_buttons[("bottom", "right")].click()
            self.assertEqual(selected.drawing.pixel(2, 2), (0, 0, 255, 128))
            self.assertEqual(animation.frames[0].drawing.pixel(0, 0), (255, 0, 0, 255))
            window.undo()
            self.assertEqual(project.animation.active_frame.drawing.pixel(0, 0),
                             (0, 0, 255, 128))
            window.redo()
            self.assertEqual(project.animation.active_frame.drawing.pixel(2, 2),
                             (0, 0, 255, 128))
        finally:
            self.close_window(window)

    def test_png_import_creates_independent_frames_and_png_export_uses_active_frame(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        window = self.window_for(project)
        try:
            with tempfile.TemporaryDirectory() as folder:
                a, b = Path(folder) / "a.png", Path(folder) / "b.png"
                Image.new("RGBA", (2, 2), (1, 2, 3, 4)).save(a)
                Image.new("RGBA", (2, 2), (5, 6, 7, 8)).save(b)
                with patch("fivegraft.main_window.QFileDialog.getOpenFileNames",
                           return_value=([str(b), str(a)], "")):
                    window.import_png_frames()
                self.assertEqual(project.animation.frame_count, 3)
                self.assertEqual(project.animation.frames[1].drawing.pixel(0, 0), (1, 2, 3, 4))
                self.assertEqual(project.animation.frames[2].drawing.pixel(0, 0), (5, 6, 7, 8))
                output = Path(folder) / "out.png"
                with patch("fivegraft.main_window.QFileDialog.getSaveFileName",
                           return_value=(str(output), "")):
                    window.export_frame_png()
                self.assertEqual(Image.open(output).convert("RGBA").getpixel((0, 0)), (5, 6, 7, 8))
                self.assertTrue(project.dirty)
        finally:
            self.close_window(window)

    def test_onion_skins_use_neighboring_frames_and_do_not_change_pixels(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        animation = project.animation
        animation.active_frame.drawing.set_pixel(0, 0, (1, 2, 3, 4))
        animation.add_frame()
        window = self.window_for(project)
        try:
            before = bytes(animation.frames[0].drawing.pixels)
            window.onion_enabled.setChecked(True)
            self.assertEqual(window.canvas.onion_documents, [animation.frames[0].drawing])
            window.timeline_list.setCurrentRow(0)
            self.assertEqual(window.canvas.onion_documents, [])
            self.assertEqual(window.canvas.onion_documents_front, [animation.frames[1].drawing])
            self.assertEqual(bytes(animation.frames[0].drawing.pixels), before)
        finally:
            self.close_window(window)

    def test_stage_crop_uses_bounds_across_all_frames_and_undo_restores(self):
        project = Project.create(width=5, height=4, initially_saved=True)
        animation = project.animation
        animation.frames[0].drawing.set_pixel(1, 1, (1, 2, 3, 4))
        second = animation.add_frame()
        second.drawing.set_pixel(3, 2, (5, 6, 7, 8))
        window = self.window_for(project)
        try:
            def accept_crop(dialog):
                dialog.crop_to_content_checkbox.setChecked(True)
                self.assertEqual((dialog.width_input.value(), dialog.height_input.value()), (3, 2))
                return QDialog.DialogCode.Accepted
            with patch.object(CanvasResizeDialog, "exec", accept_crop):
                window.resize_animation_stage()
            self.assertEqual((animation.width, animation.height), (3, 2))
            self.assertEqual(animation.frames[0].drawing.pixel(0, 0), (1, 2, 3, 4))
            self.assertEqual(animation.frames[1].drawing.pixel(2, 1), (5, 6, 7, 8))
            window.undo()
            self.assertEqual((project.animation.width, project.animation.height), (5, 4))
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "cropped.5graft"
                save_project(path, project)
                self.assertEqual(load_project(path).animation.width, 5)
        finally:
            self.close_window(window)

    def test_import_replaces_animation_only_after_confirmation_and_can_be_undone(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        original = project.animation
        imported = ProjectAnimation(new_id(), "Imported", 3, 3)
        imported.active_frame.drawing.set_pixel(1, 1, (9, 8, 7, 6))
        window = self.window_for(project)
        try:
            with patch("fivegraft.main_window.QMessageBox.question",
                       return_value=QMessageBox.StandardButton.No):
                self.assertFalse(window._replace_imported_animation(imported))
            self.assertIs(project.animation, original)
            with patch("fivegraft.main_window.QMessageBox.question",
                       return_value=QMessageBox.StandardButton.Yes):
                self.assertTrue(window._replace_imported_animation(imported))
            self.assertIs(project.animation, imported)
            self.assertEqual(window.timeline_list.count(), 1)
            self.assertEqual(window.document.pixel(1, 1), (9, 8, 7, 6))
            window.undo()
            self.assertEqual((project.animation.width, project.animation.height), (2, 2))
        finally:
            self.close_window(window)


if __name__ == "__main__":
    unittest.main()
