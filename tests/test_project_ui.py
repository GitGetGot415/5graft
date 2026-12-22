from pathlib import Path
from qt_helpers import qt_app
import tempfile
from unittest.mock import patch
from PySide6.QtWidgets import QApplication

from fivegraft import __version__
from fivegraft.main_window import MainWindow
from fivegraft.project import Project
from fivegraft.project_io import load_project, save_project
from fivegraft.settings import AppSettings


class TestProjectUi:
    @classmethod
    def setup_class(cls):
        cls.app = qt_app()

    def setup_method(self):
        self.project = Project.create("UI project", 3, 3, initially_saved=True)
        self.save_settings_patch = patch("fivegraft.main_window.save_settings")
        self.save_settings_patch.start()
        self.window = MainWindow(self.project, settings=AppSettings())
        self.window.show()
        self.app.processEvents()

    def teardown_method(self):
        self.window.project.mark_saved()
        self.window.close()
        self.save_settings_patch.stop()

    def test_default_project_has_large_stage_and_independent_sprite_size(self):
        project = Project.create()
        assert (project.width, project.height) == (512, 512)
        assert (project.active_document.width, project.active_document.height) == (256, 256)

    def test_startup_shows_editor_with_saved_settings(self):
        from fivegraft.app import main

        settings = AppSettings(appearance="Dark")
        with (patch("fivegraft.diagnostics.install_diagnostics"),
              patch("fivegraft.app.QApplication") as app_type,
              patch("fivegraft.app.sys.argv", ["5graft"]),
              patch("fivegraft.settings.load_settings", return_value=settings),
              patch("fivegraft.app.apply_app_font"),
              patch("fivegraft.main_window.MainWindow") as editor_type):
            assert main() == app_type.return_value.exec.return_value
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
            assert opened_path == path
            assert (loaded.width, loaded.height) == (2, 3)
            assert loaded.name == path.stem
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
                  patch("fivegraft.messages.QMessageBox.warning") as warning,
                  patch("fivegraft.main_window.MainWindow") as editor_type):
                main()
            editor_type.assert_called_once()
            assert editor_type.call_args.args == (None, None)
            warning.assert_called_once()
            assert warning.call_args.args[1] == "Project could not be opened"

    def test_editor_defaults_to_blank_unsaved_project(self):
        editor = MainWindow(settings=AppSettings())
        try:
            assert editor.project_path is None
            assert editor.project.name == "Untitled"
            assert not editor.project.dirty
            assert editor.document.visible_bounds() is None
            assert editor.editor_tabs.currentWidget() is editor.code_panel
        finally:
            editor.close()

    def test_projects_menu_keeps_project_commands_available(self):
        menu = self.window.projects_button.menu()
        assert ([action.text() for action in menu.actions() if not action.isSeparator()] == ([
            "New Project", "Open Project", "Save Project", "Save As", "Open GitHub",
            "Open error logs", "Check for updates", "Browse local files", "Browse program files",
            f"5graft v{__version__}",
        ]))
        with tempfile.TemporaryDirectory() as folder:
            self.window.project_path = Path(folder) / "menu-save.5graft"
            menu.actions()[2].trigger()
            assert self.window.project_path.exists()

    def test_open_github_opens_the_repository_or_shows_its_address(self):
        action = next(action for action in self.window.projects_button.menu().actions() if action.text() == "Open GitHub")
        with patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=True) as open_url, \
                patch("fivegraft.main_window.show_error") as error:
            action.trigger()
        assert open_url.call_args.args[0].toString() == "https://github.com/GitGetGot415/5graft"
        error.assert_not_called()
        with patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=False), \
                patch("fivegraft.main_window.show_error") as error:
            action.trigger()
        assert error.call_args.args[1:3] == ("GitHub page", "opened")
        assert "https://github.com/GitGetGot415/5graft" in error.call_args.args[3]

    def test_new_project_opens_blank_editor_without_creating_file(self):
        self.window.project_path = Path("previous.5graft")
        self.window.new_project()
        assert self.window.project.name == "Untitled"
        assert self.window.project_path is None
        assert not self.window.project.dirty
        assert self.window.document.visible_bounds() is None
        assert (self.window.project.width, self.window.project.height) == (512, 512)
        assert (self.window.document.width, self.window.document.height) == (256, 256)

    def test_costume_selection_updates_canvas_and_timeline(self):
        sprite = self.project.active_track.sprite
        sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        second = sprite.add_costume()
        second.drawing.set_pixel(1, 1, (1, 2, 3, 4))
        self.window._adopt_workspace_document()
        assert not hasattr(self.window, "sprite_list")
        assert len(sprite.costumes) == 2
        assert self.window.document is second.drawing
        self.window._select_costume(self.project.active_track.id, sprite.costumes[0].id, 0)
        assert self.window.document is sprite.costumes[0].drawing
        assert self.window.document.pixel(0, 0) == (255, 0, 0, 255)

    def test_project_save_and_reopen_preserves_selected_costume(self):
        sprite = self.project.active_track.sprite
        second = sprite.add_costume()
        second.drawing.set_pixel(1, 1, (1, 2, 3, 4))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ui.5graft"
            save_project(path, self.project)
            reopened = load_project(path)
        assert reopened.active_track.sprite.costume_count == 2
        assert reopened.active_document.pixel(1, 1) == (1, 2, 3, 4)


def test_open_and_new_project_saves_start_in_the_projects_folder(app, tmp_path):
    from qt_helpers import make_window
    from fivegraft.install import projects_folder

    window = make_window()  # conftest points %AppData% at the test's temporary folder.
    with patch("fivegraft.main_window.QFileDialog.getOpenFileName", return_value=("", "")) as open_dialog:
        window.open_project_dialog()
    assert open_dialog.call_args.args[2] == str(projects_folder())
    assert projects_folder().is_dir()

    with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=("", "")) as save_dialog:
        assert not window.save_project()
    assert Path(save_dialog.call_args.args[2]) == projects_folder() / f"{window.project.name}.5graft"
    assert projects_folder().is_dir()

    elsewhere = tmp_path / "Elsewhere" / "Saved.5graft"
    elsewhere.parent.mkdir()
    with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=(str(elsewhere), "")):
        assert window.save_project()
    # Save As suggests the saved project's own folder; Open still starts in the projects folder.
    with patch("fivegraft.main_window.QFileDialog.getSaveFileName", return_value=("", "")) as save_dialog:
        assert not window.save_project_as()
    assert Path(save_dialog.call_args.args[2]).parent == elsewhere.parent
    with patch("fivegraft.main_window.QFileDialog.getOpenFileName", return_value=("", "")) as open_dialog:
        window.open_project_dialog()
    assert open_dialog.call_args.args[2] == str(projects_folder())
    window.project.mark_saved()
