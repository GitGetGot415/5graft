import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from fivegraft.app import apply_app_font
from fivegraft.main_window import MainWindow
from fivegraft.project import Project
from fivegraft.settings import AppSettings


class CollapsibleUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_app_font(cls.app)

    def test_sections_hide_controls_and_remember_state_without_editing_project(self):
        settings = AppSettings()
        project = Project.create(initially_saved=True)
        with (patch("fivegraft.main_window.load_settings", return_value=settings),
              patch("fivegraft.main_window.save_settings") as save):
            window = MainWindow(project)
            try:
                window.show()
                QApplication.processEvents()
                align = window.sections["image_align"]
                self.assertFalse(align.is_expanded())
                self.assertTrue(align.content.isHidden())
                align.header.setFocus()
                QTest.keyClick(align.header, Qt.Key.Key_Space)
                QApplication.processEvents()
                self.assertTrue(align.is_expanded())
                self.assertTrue(window.center_image_button.isVisible())
                self.assertTrue(settings.section_expanded["image_align"])
                self.assertFalse(project.dirty)
                save.assert_called()
                self.assertTrue(window.sections["timeline"].isEnabled())
                self.assertEqual(window.timeline_list.count(), 1)
            finally:
                window.close()

    def test_animation_sections_are_available_with_the_default_animation(self):
        for appearance in ("Light", "Dark"):
            with self.subTest(appearance=appearance):
                with patch("fivegraft.main_window.load_settings",
                           return_value=AppSettings(appearance=appearance)):
                    window = MainWindow(Project.create(initially_saved=True))
                try:
                    for key in ("animation_stage", "onion_skins", "animation_exchange", "audio", "timeline"):
                        self.assertTrue(window.sections[key].header.isEnabled())
                    self.assertTrue(window.resize_button.isEnabled())
                finally:
                    window.close()

    def test_sections_stay_open_after_deleting_another_animation(self):
        project = Project.create(initially_saved=True)
        project.add_animation("Temporary")
        with (patch("fivegraft.main_window.load_settings", return_value=AppSettings()),
              patch("fivegraft.main_window.save_settings")):
            window = MainWindow(project)
            try:
                stage = window.sections["animation_stage"]
                stage.set_expanded(True)
                with patch("fivegraft.main_window.QMessageBox.question",
                           return_value=QMessageBox.StandardButton.Yes):
                    window.delete_animation()
                self.assertEqual(len(project.animations), 1)
                self.assertTrue(stage.header.isEnabled())
                self.assertTrue(stage.is_expanded())
                self.assertTrue(window.sections["timeline"].header.isEnabled())
                self.assertEqual(window.timeline_list.count(), 1)
            finally:
                project.mark_saved()
                window.close()

    def test_closed_and_open_headers_have_hover_style(self):
        with patch("fivegraft.main_window.load_settings",
                   return_value=AppSettings(appearance="Dark")):
            window = MainWindow(Project.create(initially_saved=True))
        try:
            header = window.sections["image_align"].header
            self.assertIn("QToolButton:hover", header.styleSheet())
            header.click()
            self.assertIn("QToolButton:checked:hover", header.styleSheet())
        finally:
            window.close()


if __name__ == "__main__":
    unittest.main()
