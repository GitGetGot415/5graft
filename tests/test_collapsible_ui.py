import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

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
                self.assertEqual(len(window.project.active_track.animation.frames), 1)
            finally:
                window.close()

    def test_animation_sections_are_available_with_the_default_animation(self):
        for appearance in ("Light", "Dark"):
            with self.subTest(appearance=appearance):
                with patch("fivegraft.main_window.load_settings",
                           return_value=AppSettings(appearance=appearance)):
                    window = MainWindow(Project.create(initially_saved=True))
                try:
                    for key in ("animation_stage", "onion_skins", "animation_exchange", "timeline"):
                        self.assertTrue(window.sections[key].header.isEnabled())
                    self.assertNotIn("audio", window.sections)
                    self.assertIn("Export", window.sections["animation_exchange"].header.text())
                    self.assertTrue(window.resize_button.isEnabled())
                finally:
                    window.close()

    def test_stage_section_stays_open_when_frames_change(self):
        project = Project.create(initially_saved=True)
        with (patch("fivegraft.main_window.load_settings", return_value=AppSettings()),
              patch("fivegraft.main_window.save_settings")):
            window = MainWindow(project)
            try:
                stage = window.sections["animation_stage"]
                self.assertNotIn("animations", window.sections)
                stage.set_expanded(True)
                window.add_frame()
                self.assertTrue(stage.header.isEnabled())
                self.assertTrue(stage.is_expanded())
                self.assertEqual(len(window.project.active_track.animation.frames), 2)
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

    def test_timeline_collapse_releases_space_and_restores_resized_height(self):
        with (patch("fivegraft.main_window.load_settings", return_value=AppSettings()),
              patch("fivegraft.main_window.save_settings")):
            window = MainWindow(Project.create(initially_saved=True))
            try:
                window.show()
                QApplication.processEvents()
                splitter = window.workspace_splitter
                section = window.sections["timeline"]
                section.set_expanded(True)
                splitter.setSizes([250, 400])
                QApplication.processEvents()
                before = splitter.sizes()
                for _ in range(2):
                    section.header.click()
                    QApplication.processEvents()
                    collapsed = splitter.sizes()
                    self.assertEqual(collapsed[1], section.header.height())
                    self.assertGreater(collapsed[0], before[0])
                    section.header.click()
                    QApplication.processEvents()
                    self.assertEqual(splitter.sizes(), before)
            finally:
                window.close()


if __name__ == "__main__":
    unittest.main()
