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

    def test_sections_hide_controls_without_editing_project_and_remember_state(self):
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
                self.assertFalse(align.content.isHidden())
                self.assertTrue(window.center_image_button.isVisible())
                self.assertEqual(align.header.accessibleName(), "Collapse Align image")
                self.assertTrue(settings.section_expanded["image_align"])
                self.assertFalse(project.dirty)
                save.assert_called()

                window.workspace_tabs.setCurrentIndex(1)
                self.assertFalse(window.sections["timeline"].is_expanded())
                for key in ("animation_stage", "sprite_sources", "sprite_instances",
                            "keyframes", "frame_onion", "animation_exchange", "audio"):
                    window.sections[key].set_expanded(True)
                QApplication.processEvents()
                scroll = window.workspace_tabs.widget(1)
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
            finally:
                window.close()

            reopened = MainWindow(Project.create(initially_saved=True))
            try:
                self.assertTrue(reopened.sections["image_align"].is_expanded())
                self.assertTrue(reopened.sections["sprite_sources"].is_expanded())
            finally:
                reopened.close()

    def test_closed_and_open_headers_both_highlight_on_hover(self):
        with (patch("fivegraft.main_window.load_settings",
                    return_value=AppSettings(appearance="Dark")),
              patch("fivegraft.main_window.save_settings")):
            window = MainWindow(Project.create(initially_saved=True))
            try:
                window.show()
                QApplication.processEvents()
                header = window.sections["image_align"].header

                def background():
                    image = header.grab().toImage()
                    return image.pixelColor(header.width() - 20, header.height() // 2).rgb()

                QTest.mouseMove(window.canvas, QPoint(10, 10))
                QApplication.processEvents()
                closed_idle = background()
                QTest.mouseMove(header, QPoint(15, 15))
                QApplication.processEvents()
                self.assertNotEqual(background(), closed_idle)

                header.click()
                QTest.mouseMove(window.canvas, QPoint(10, 10))
                QApplication.processEvents()
                open_idle = background()
                QTest.mouseMove(header, QPoint(15, 15))
                QApplication.processEvents()
                self.assertNotEqual(background(), open_idle)
            finally:
                window.close()


if __name__ == "__main__":
    unittest.main()
