import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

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
        project.add_animation()
        project.mark_saved()
        with (patch("fivegraft.main_window.load_settings", return_value=settings),
              patch("fivegraft.main_window.save_settings") as save):
            window = MainWindow(project)
            try:
                window.workspace_tabs.setCurrentIndex(0)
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
                self.assertFalse(window.workspace_tabs.isAncestorOf(align))
                self.assertEqual(align.header.accessibleName(), "Collapse Align image")
                self.assertTrue(settings.section_expanded["image_align"])
                self.assertFalse(project.dirty)
                save.assert_called()

                window.workspace_tabs.setCurrentIndex(1)
                self.assertTrue(align.isVisible())
                self.assertTrue(align.is_expanded())
                self.assertTrue(window.sections["timeline"].is_expanded())
                for key in ("animation_stage", "onion_skins", "animation_exchange", "audio"):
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
                self.assertFalse(reopened.sections["animation_stage"].is_expanded())
                reopened.project.add_animation()
                reopened._adopt_workspace_document()
                self.assertTrue(reopened.sections["animation_stage"].is_expanded())
            finally:
                reopened.project.mark_saved()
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

    def test_animation_sections_require_an_active_animation_in_both_themes(self):
        for appearance in ("Light", "Dark"):
            with self.subTest(appearance=appearance):
                settings = AppSettings(appearance=appearance)
                settings.section_expanded["animation_stage"] = True
                project = Project.create(initially_saved=True)
                with (patch("fivegraft.main_window.load_settings", return_value=settings),
                      patch("fivegraft.main_window.save_settings")):
                    window = MainWindow(project)
                    try:
                        window.show()
                        window.workspace_tabs.setCurrentIndex(1)
                        QApplication.processEvents()
                        dependent = ("animation_stage", "onion_skins", "animation_exchange",
                                     "audio", "timeline")
                        for key in dependent:
                            self.assertFalse(window.sections[key].header.isEnabled())
                            self.assertFalse(window.sections[key].is_expanded())
                            self.assertTrue(window.sections[key].content.isHidden())
                        self.assertTrue(settings.section_expanded["animation_stage"])
                        self.assertTrue(settings.section_expanded["timeline"])
                        buttons = window.sections["animations"].content.findChildren(QPushButton)
                        self.assertTrue(next(button for button in buttons if button.text() == "+").isEnabled())
                        self.assertTrue(all(not button.isEnabled() for button in
                                            window.animation_selection_buttons))

                        for key in ("animation_stage", "onion_skins"):
                            header = window.sections[key].header
                            initial_state = header.isChecked()
                            QTest.mouseMove(window.canvas, QPoint(10, 10))
                            QApplication.processEvents()
                            image = header.grab().toImage()
                            idle = image.pixelColor(header.width() - 20, header.height() // 2).rgb()
                            QTest.mouseMove(header, QPoint(15, 15))
                            QApplication.processEvents()
                            image = header.grab().toImage()
                            hovered = image.pixelColor(header.width() - 20, header.height() // 2).rgb()
                            self.assertEqual(hovered, idle)
                            QTest.mouseClick(header, Qt.MouseButton.LeftButton)
                            self.assertEqual(header.isChecked(), initial_state)

                        animation = project.add_animation()
                        window._adopt_workspace_document()
                        self.assertTrue(all(window.sections[key].header.isEnabled()
                                            for key in dependent))
                        self.assertTrue(window.sections["animation_stage"].is_expanded())
                        self.assertTrue(window.sections["timeline"].is_expanded())
                        self.assertFalse(window.sections["onion_skins"].is_expanded())
                        self.assertTrue(all(button.isEnabled() for button in
                                            window.animation_selection_buttons))
                        project.delete_animation(animation.id)
                        window._adopt_workspace_document()
                        self.assertTrue(all(not window.sections[key].header.isEnabled()
                                            for key in dependent))
                        self.assertTrue(all(not window.sections[key].is_expanded()
                                            for key in dependent))
                    finally:
                        with patch.object(window, "_confirm_unsaved", return_value=True):
                            window.close()


if __name__ == "__main__":
    unittest.main()
