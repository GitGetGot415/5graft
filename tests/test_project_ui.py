import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
from PySide6.QtGui import QColor, QPalette

from fivegraft.main_window import MainWindow, SettingsDialog
from fivegraft.project import Project
from fivegraft.project_browser import ProjectBrowser, ProjectCreateDialog, discover_projects
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings


class ProjectUiTests(unittest.TestCase):
    def test_default_project_has_large_stage_and_independent_sprite_size(self):
        project = Project.create()
        self.assertEqual((project.width, project.height), (512, 512))
        self.assertEqual((project.active_document.width, project.active_document.height), (256, 256))
        dialog = ProjectCreateDialog()
        self.assertEqual((dialog.width_input.value(), dialog.height_input.value()), (512, 512))
        dialog.close()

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

    def test_costume_selection_updates_canvas_and_timeline(self):
        sprite = self.project.active_track.sprite
        sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        second = sprite.add_costume()
        second.drawing.set_pixel(1, 1, (1, 2, 3, 4))
        self.window._adopt_workspace_document()
        self.assertFalse(hasattr(self.window, "sprite_list"))
        self.assertEqual(len(sprite.costumes), 2)
        self.assertIs(self.window.document, second.drawing)
        self.window._select_costume(self.project.active_track.id, sprite.costumes[0].id, 0)
        self.assertIs(self.window.document, sprite.costumes[0].drawing)
        self.assertEqual(self.window.document.pixel(0, 0), (255, 0, 0, 255))

    def test_projects_menu_keeps_project_commands_available(self):
        menu = self.window.projects_button.menu()
        self.assertEqual([action.text() for action in menu.actions() if not action.isSeparator()], [
            "Project Browser", "New Project", "Open Project", "Save Project", "Save As",
            "Open error logs",
        ])
        with tempfile.TemporaryDirectory() as folder:
            self.window.project_path = Path(folder) / "menu-save.5graft"
            menu.actions()[3].trigger()
            self.assertTrue(self.window.project_path.exists())

    def test_project_save_and_reopen_preserves_selected_costume(self):
        sprite = self.project.active_track.sprite
        second = sprite.add_costume()
        second.drawing.set_pixel(1, 1, (1, 2, 3, 4))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ui.5graft"
            save_project(path, self.project)
            reopened = load_project(path)
        self.assertEqual(reopened.active_track.sprite.costume_count, 2)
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

    def test_browser_renames_selected_project_without_replacing_another(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "first.5graft"
            occupied = Path(folder) / "taken.5graft"
            save_project(source, Project.create(width=2, height=2))
            save_project(occupied, Project.create(width=3, height=3))
            browser = ProjectBrowser(AppSettings(project_folder=folder))
            try:
                browser.project_list.setCurrentRow(next(
                    index for index in range(browser.project_list.count())
                    if browser.project_list.item(index).data(Qt.ItemDataRole.UserRole) == str(source)))
                self.assertTrue(browser.rename_button.isEnabled())
                with (patch("fivegraft.project_browser.QInputDialog.getText",
                            return_value=("taken", True)),
                      patch("fivegraft.project_browser.QMessageBox.warning") as warning):
                    browser.rename_selected()
                warning.assert_called_once()
                self.assertTrue(source.exists())
                self.assertEqual(load_project(occupied).width, 3)
                with patch("fivegraft.project_browser.QInputDialog.getText",
                           return_value=("renamed", True)):
                    browser.rename_button.click()
                destination = Path(folder) / "renamed.5graft"
                self.assertFalse(source.exists())
                self.assertEqual(load_project(destination).name, "renamed")
                self.assertEqual(browser.project_list.currentItem().data(Qt.ItemDataRole.UserRole),
                                 str(destination))
            finally:
                browser.close()

    def test_browser_delete_requires_confirmation_and_updates_list(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "remove.5graft"
            save_project(path, Project.create(width=2, height=2))
            browser = ProjectBrowser(AppSettings(project_folder=folder))
            try:
                self.assertTrue(browser.delete_button.isEnabled())
                with patch("fivegraft.project_browser.QMessageBox.question",
                           return_value=QMessageBox.StandardButton.No):
                    browser.delete_button.click()
                self.assertTrue(path.exists())
                with patch("fivegraft.project_browser.QMessageBox.question",
                           return_value=QMessageBox.StandardButton.Yes):
                    browser.delete_button.click()
                self.assertFalse(path.exists())
                self.assertEqual(browser.project_list.count(), 0)
                self.assertFalse(browser.rename_button.isEnabled())
                self.assertFalse(browser.delete_button.isEnabled())
            finally:
                browser.close()

    def test_browser_uses_saved_interface_colors_before_opening_editor(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = ProjectBrowser(AppSettings(project_folder=folder, appearance="Custom",
                                                 custom_primary="#123456", custom_secondary="#E877AD"))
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
                                 self.app.palette().color(QPalette.ColorRole.WindowText))
                browser.settings.appearance = "Light"
                browser._apply_appearance()
                self.app.processEvents()
                self.assertEqual(browser.heading.palette().color(QPalette.ColorRole.WindowText),
                                 self.app.palette().color(QPalette.ColorRole.WindowText))
            finally:
                browser.close()

    def test_browser_settings_button_applies_changes_before_opening_project(self):
        with tempfile.TemporaryDirectory() as original_folder, tempfile.TemporaryDirectory() as new_folder:
            browser = ProjectBrowser(AppSettings(project_folder=original_folder))
            try:
                def accept_settings(dialog):
                    dialog.draft.appearance = "Custom"
                    dialog.draft.custom_primary = "#123456"
                    dialog.draft.project_folder = new_folder
                    return QDialog.DialogCode.Accepted

                with patch.object(SettingsDialog, "exec", accept_settings):
                    browser.settings_button.click()

                self.assertEqual(browser.settings.custom_primary, "#123456")
                self.assertEqual(self.app.palette().color(QPalette.ColorRole.Highlight), QColor("#123456"))
                self.assertEqual(browser.folder_label.text(), new_folder)
                browser.open_project(self.project, Path(new_folder) / "ui.5graft")
                self.assertIs(browser.editor.settings, browser.settings)
            finally:
                if browser.editor is not None:
                    browser.editor.close()
                browser.close()

    def test_editor_settings_remain_current_in_project_browser(self):
        with tempfile.TemporaryDirectory() as folder:
            browser = ProjectBrowser(AppSettings(project_folder=folder))
            try:
                browser.open_project(self.project, Path(folder) / "ui.5graft")

                def accept_secondary(dialog):
                    dialog.draft.appearance = "Custom"
                    dialog.draft.custom_secondary = "#123456"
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
