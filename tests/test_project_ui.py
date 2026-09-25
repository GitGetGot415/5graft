import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtGui import QColor, QPalette

from fivegraft.main_window import MainWindow, SettingsDialog
from fivegraft.project import Project
from fivegraft.project_browser import ProjectBrowser, discover_projects
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings


class ProjectUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.project = Project.create("UI project", 3, 3, initially_saved=True)
        self.save_settings_patch = patch("fivegraft.main_window.save_settings")
        self.save_settings_patch.start()
        with patch("fivegraft.main_window.load_settings", return_value=AppSettings()):
            self.window = MainWindow(self.project)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.project.mark_saved()
        self.window.close()
        self.save_settings_patch.stop()

    def test_animation_selection_updates_canvas_and_timeline(self):
        first = self.project.active_animation
        first.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        second = self.project.add_animation("Other", 2, 2)
        second.add_frame()
        self.window._adopt_workspace_document()
        self.assertEqual(self.window.animation_list.count(), 2)
        self.assertEqual(self.window.timeline_list.count(), 2)
        self.assertIs(self.window.document, second.active_frame.drawing)
        self.window.animation_list.setCurrentRow(0)
        self.assertIs(self.window.document, first.active_frame.drawing)
        self.assertEqual(self.window.timeline_list.count(), 1)
        self.assertEqual(self.window.document.pixel(0, 0), (255, 0, 0, 255))

    def test_project_save_and_reopen_preserves_animation_selection(self):
        second = self.project.add_animation("Other", 2, 2)
        second.add_frame().drawing.set_pixel(1, 1, (1, 2, 3, 4))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ui.5graft"
            save_project(path, self.project)
            reopened = load_project(path)
        self.assertEqual(reopened.active_animation.name, "Other")
        self.assertEqual(reopened.active_animation.frame_count, 2)
        self.assertEqual(reopened.active_document.pixel(1, 1), (1, 2, 3, 4))

    def test_discovery_keeps_malformed_item_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "bad.5graft"
            bad.write_bytes(b"not a zip")
            listings, error = discover_projects(folder)
        self.assertIsNone(error)
        self.assertEqual(len(listings), 1)
        self.assertIsNotNone(listings[0].error)

    def test_browser_lists_and_opens_selected_project(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "browser.5graft"
            save_project(path, Project.create("Browser project", 2, 2))
            renamed = Path(folder) / "Renamed in Explorer.5graft"
            path.rename(renamed)
            browser = ProjectBrowser(AppSettings(project_folder=folder))
            try:
                self.assertEqual(browser.project_list.count(), 1)
                self.assertTrue(browser.project_list.item(0).text().startswith("Renamed in Explorer"))
                self.assertTrue(browser.open_button.isEnabled())
                with patch.object(browser, "open_project") as opened:
                    browser.open_selected()
                self.assertEqual(opened.call_args.args[0].name, "Renamed in Explorer")
                self.assertEqual(opened.call_args.args[1], renamed)
            finally:
                browser.close()

    def test_browser_uses_saved_interface_colors_before_opening_editor(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = ProjectBrowser(AppSettings(project_folder=folder, appearance="Dark",
                                                 accent="#123456", secondary="#E877AD"))
            try:
                palette = self.app.palette()
                self.assertEqual(palette.color(QPalette.ColorRole.Highlight), QColor("#123456"))
                self.assertEqual(palette.color(QPalette.ColorRole.Accent), QColor("#E877AD"))
                icon = browser.windowIcon().pixmap(60, 60).toImage()
                self.assertTrue(any(icon.pixelColor(x, y) == QColor("#123456")
                                    for y in range(icon.height()) for x in range(icon.width())))
            finally:
                browser.close()

    def test_browser_heading_updates_on_appearance_change(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = ProjectBrowser(AppSettings(project_folder=folder, appearance="Dark"))
            try:
                browser.show()
                self.app.processEvents()
                self.assertEqual(browser.heading.palette().color(QPalette.ColorRole.WindowText),
                                 QColor("#F5F5F7"))
                browser.settings.appearance = "Light"
                browser._apply_appearance()
                self.app.processEvents()
                self.assertEqual(browser.heading.palette().color(QPalette.ColorRole.WindowText),
                                 QColor("#202026"))
            finally:
                browser.close()

    def test_editor_settings_remain_current_in_project_browser(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = ProjectBrowser(AppSettings(project_folder=folder))
            try:
                browser.open_project(self.project, Path(folder) / "ui.5graft")

                def accept_secondary(dialog):
                    dialog.draft.secondary = "#123456"
                    return QDialog.DialogCode.Accepted

                with patch.object(SettingsDialog, "exec", accept_secondary):
                    browser.editor.open_settings()
                self.assertEqual(browser.settings.secondary, "#123456")
            finally:
                if browser.editor is not None:
                    browser.editor.close()
                browser.close()


if __name__ == "__main__":
    unittest.main()
