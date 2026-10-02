import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from fivegraft import __version__
from fivegraft.main_window import MainWindow
from fivegraft.project import Project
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
        self.window = MainWindow(self.project, settings=AppSettings())
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.project.mark_saved()
        self.window.close()
        self.save_settings_patch.stop()

    def test_default_project_has_large_stage_and_independent_sprite_size(self):
        project = Project.create()
        self.assertEqual((project.width, project.height), (512, 512))
        self.assertEqual((project.active_document.width, project.active_document.height), (256, 256))

    def test_startup_shows_editor_with_saved_settings(self):
        from fivegraft.app import main

        settings = AppSettings(appearance="Dark")
        with (patch("fivegraft.diagnostics.install_diagnostics"),
              patch("fivegraft.app.QApplication") as app_type,
              patch("fivegraft.app.sys.argv", ["5graft"]),
              patch("fivegraft.settings.load_settings", return_value=settings),
              patch("fivegraft.app.apply_app_font"),
              patch("fivegraft.main_window.MainWindow") as editor_type):
            self.assertEqual(main(), app_type.return_value.exec.return_value)
        editor_type.assert_called_once_with(None, None, settings=settings)
        editor_type.return_value.show.assert_called_once_with()

    def test_startup_opens_project_passed_by_file_association(self):
        from fivegraft.app import main

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "A project with spaces.5graft"
            save_project(path, Project.create(width=2, height=3))
            with (patch("fivegraft.diagnostics.install_diagnostics"),
                  patch("fivegraft.app.QApplication"),
                  patch("fivegraft.app.sys.argv", ["5graft.exe", str(path)]),
                  patch("fivegraft.settings.load_settings", return_value=AppSettings()),
                  patch("fivegraft.app.apply_app_font"),
                  patch("fivegraft.main_window.MainWindow") as editor_type):
                main()
            loaded, opened_path = editor_type.call_args.args
            self.assertEqual(opened_path, path)
            self.assertEqual((loaded.width, loaded.height), (2, 3))
            self.assertEqual(loaded.name, path.stem)
            editor_type.return_value.show.assert_called_once_with()

    def test_startup_reports_unreadable_project_and_opens_blank_editor(self):
        from fivegraft.app import main

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "broken.5graft"
            path.write_bytes(b"not a project")
            with (patch("fivegraft.diagnostics.install_diagnostics"),
                  patch("fivegraft.app.QApplication"),
                  patch("fivegraft.app.sys.argv", ["5graft.exe", str(path)]),
                  patch("fivegraft.settings.load_settings", return_value=AppSettings()),
                  patch("fivegraft.app.apply_app_font"),
                  patch("fivegraft.app.QMessageBox.warning") as warning,
                  patch("fivegraft.main_window.MainWindow") as editor_type):
                main()
            editor_type.assert_called_once()
            self.assertEqual(editor_type.call_args.args, (None, None))
            warning.assert_called_once()
            self.assertEqual(warning.call_args.args[1], "Project could not be opened")

    def test_editor_defaults_to_blank_unsaved_project(self):
        editor = MainWindow(settings=AppSettings())
        try:
            self.assertIsNone(editor.project_path)
            self.assertEqual(editor.project.name, "Untitled")
            self.assertFalse(editor.project.dirty)
            self.assertIsNone(editor.document.visible_bounds())
            self.assertIs(editor.editor_tabs.currentWidget(), editor.code_panel)
        finally:
            editor.close()

    def test_projects_menu_keeps_project_commands_available(self):
        menu = self.window.projects_button.menu()
        self.assertEqual([action.text() for action in menu.actions() if not action.isSeparator()], [
            "New Project", "Open Project", "Save Project", "Save As", "Open error logs",
            "Check for updates", f"5graft version {__version__}",
        ])
        with tempfile.TemporaryDirectory() as folder:
            self.window.project_path = Path(folder) / "menu-save.5graft"
            menu.actions()[2].trigger()
            self.assertTrue(self.window.project_path.exists())

    def test_new_project_opens_blank_editor_without_creating_file(self):
        self.window.project_path = Path("previous.5graft")
        self.window.new_project()
        self.assertEqual(self.window.project.name, "Untitled")
        self.assertIsNone(self.window.project_path)
        self.assertFalse(self.window.project.dirty)
        self.assertIsNone(self.window.document.visible_bounds())
        self.assertEqual((self.window.project.width, self.window.project.height), (512, 512))
        self.assertEqual((self.window.document.width, self.window.document.height), (256, 256))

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


if __name__ == "__main__":
    unittest.main()
