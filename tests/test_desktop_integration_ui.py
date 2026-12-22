from unittest.mock import Mock, patch

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWizard

from fivegraft.appearance import color_from_hex, resolve_theme
from fivegraft.dialogs import SettingsDialog
from fivegraft import settings as settings_module
from fivegraft.settings import AppSettings, load_settings
from fivegraft.setup_wizard import SetupWizard, run_setup_wizard
from qt_helpers import flush, make_window


@pytest.fixture(autouse=True)
def _restore_look(app):
    """The wizard previews appearance and font application-wide; later tests expect the defaults."""
    palette, font = QApplication.palette(), QApplication.font()
    yield
    app.setPalette(palette)
    app.setFont(font)


class FakeIntegration:
    def __init__(self, shortcut=False, association=False, failure=None):
        self.shortcut = shortcut
        self.association = association
        self.failure = failure
        self.calls = []

    def has_shortcut(self):
        return self.shortcut

    def has_file_association(self):
        return self.association

    def set_shortcut(self, enabled):
        self.calls.append(("shortcut", enabled))
        if self.failure:
            raise OSError(self.failure)
        self.shortcut = enabled

    def set_file_association(self, enabled):
        self.calls.append(("association", enabled))
        self.association = enabled


def finish(wizard):
    wizard.show()  # A wizard has no current page until it is shown.
    for _ in wizard.pageIds()[1:]:
        wizard.button(QWizard.WizardButton.NextButton).click()
    assert wizard.currentId() == wizard.pageIds()[-1]
    wizard.button(QWizard.WizardButton.FinishButton).click()
    flush()


def test_finishing_setup_saves_preferences_and_creates_chosen_integration(app):
    integration = FakeIntegration()
    wizard = SetupWizard(AppSettings(), integration)
    wizard.show()
    assert len(wizard.pageIds()) == 3
    assert wizard.desktop_shortcut.isChecked() and wizard.file_association.isChecked()
    wizard.file_association.setChecked(False)
    wizard.appearance.setCurrentText("Dark")
    wizard.check_updates_on_startup.setChecked(False)
    assert "Custom" not in [wizard.appearance.itemText(i) for i in range(wizard.appearance.count())]
    finish(wizard)

    assert wizard.result() == QDialog.DialogCode.Accepted
    assert integration.calls == [("shortcut", True), ("association", False)]
    saved = load_settings()
    assert saved.appearance == "Dark" and not saved.check_updates_on_startup


def test_setup_previews_appearance_and_font_while_open(app):
    wizard = SetupWizard(AppSettings(), FakeIntegration())
    wizard.show()
    wizard.appearance.setCurrentText("Dark")
    flush()
    expected = resolve_theme(wizard.draft).colors["background"]
    assert QApplication.palette().window().color() == color_from_hex(expected)
    index = wizard.font.findData("Roboto-Regular.ttf")
    assert index >= 0
    wizard.font.setCurrentIndex(index)
    assert wizard.draft.font == "Roboto-Regular.ttf"
    assert QApplication.font().family() == "Roboto"
    wizard.reject()


def test_cancelling_setup_keeps_defaults_and_creates_nothing(app):
    integration = FakeIntegration()
    settings = AppSettings()

    def cancel(wizard):
        wizard.appearance.setCurrentText("Dark")
        wizard.reject()
        return QDialog.DialogCode.Rejected

    quit_on_close = app.quitOnLastWindowClosed()
    with patch.object(SetupWizard, "exec", cancel):
        assert run_setup_wizard(settings, integration) is settings
    assert settings.appearance == "System"
    assert integration.calls == []
    assert not settings_module.settings_path().exists()
    assert app.quitOnLastWindowClosed() == quit_on_close


def test_setup_without_an_installed_copy_skips_shortcut_choices(app):
    wizard = SetupWizard(AppSettings(), None)
    assert wizard.desktop_shortcut is None and len(wizard.pageIds()) == 2
    finish(wizard)
    assert settings_module.settings_path().exists()


def test_setup_reports_integration_failures_and_still_finishes(app):
    integration = FakeIntegration(failure="Desktop is read-only")
    wizard = SetupWizard(AppSettings(), integration)
    with patch("fivegraft.setup_wizard.show_error") as error:
        finish(wizard)
    assert wizard.result() == QDialog.DialogCode.Accepted
    error.assert_called_once()
    assert "Desktop is read-only" in str(error.call_args.args[3])
    assert ("association", True) in integration.calls


def test_settings_change_only_the_integration_the_user_toggled(app):
    integration = FakeIntegration(shortcut=True, association=False)
    dialog = SettingsDialog(AppSettings(), integration=integration)
    assert dialog.desktop_shortcut.isChecked() and not dialog.file_association.isChecked()
    dialog.file_association.setChecked(True)
    dialog._save()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert integration.calls == [("association", True)]

    dialog = SettingsDialog(AppSettings(), integration=integration)
    dialog.desktop_shortcut.setChecked(False)
    dialog._save()
    assert integration.calls[-1] == ("shortcut", False) and not integration.shortcut


def test_settings_hide_integration_for_copies_that_are_not_installed(app):
    dialog = SettingsDialog(AppSettings())
    assert dialog.desktop_shortcut is None and dialog.file_association is None


def menu_action(window, text):
    return next(action for action in window.projects_button.menu().actions() if action.text() == text)


def test_browse_local_files_opens_the_data_folder(app, tmp_path):
    window = make_window()
    folder = tmp_path / "5graft"
    with patch("fivegraft.main_window.data_directory", return_value=folder), \
            patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=True) as open_url:
        menu_action(window, "Browse local files").trigger()
    assert folder.is_dir()
    assert open_url.call_args.args[0].toLocalFile() == folder.as_posix()
    with patch("fivegraft.main_window.data_directory", return_value=folder), \
            patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=False), \
            patch("fivegraft.messages.QMessageBox.warning") as warning:
        menu_action(window, "Browse local files").trigger()
    assert str(folder) in warning.call_args.args[2]


def installed_window(tmp_path):
    with patch("fivegraft.main_window.install_root", return_value=tmp_path / "install"):
        window = make_window()
    window.updates.installed = Mock()
    window.updates._ready = object()
    window.updates._install_on_close = True  # An update chosen with Later must not install.
    return window


def test_uninstall_is_offered_only_for_installed_copies(app, tmp_path):
    assert not menu_action(make_window(), "Uninstall 5graft…").isVisible()
    assert menu_action(installed_window(tmp_path), "Uninstall 5graft…").isVisible()


def test_uninstall_closes_5graft_then_starts_the_uninstaller(app, tmp_path):
    window = installed_window(tmp_path)
    window.show()
    with patch("fivegraft.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(window, "_confirm_unsaved", return_value=True), \
            patch("fivegraft.main_window.start_uninstaller") as start:
        menu_action(window, "Uninstall 5graft…").trigger()
    start.assert_called_once_with(tmp_path / "install")
    assert not window.isVisible()
    window.updates.installed.install_after_exit.assert_not_called()


def test_uninstall_stops_when_declined_or_when_closing_is_cancelled(app, tmp_path):
    window = installed_window(tmp_path)
    window.show()
    with patch("fivegraft.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No), \
            patch("fivegraft.main_window.start_uninstaller") as start:
        menu_action(window, "Uninstall 5graft…").trigger()
    with patch("fivegraft.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(window, "_confirm_unsaved", return_value=False), \
            patch("fivegraft.main_window.start_uninstaller") as start_after_cancel:
        menu_action(window, "Uninstall 5graft…").trigger()
    start.assert_not_called()
    start_after_cancel.assert_not_called()
    assert window.isVisible() and not window._uninstall_on_close
    window.updates._install_on_close = False
    with patch.object(window, "_confirm_unsaved", return_value=True):
        window.close()


def test_uninstall_failure_points_to_installed_apps(app, tmp_path):
    window = installed_window(tmp_path)
    window.show()
    with patch("fivegraft.main_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
            patch.object(window, "_confirm_unsaved", return_value=True), \
            patch("fivegraft.main_window.start_uninstaller", side_effect=OSError("Update.exe is missing")), \
            patch("fivegraft.main_window.show_error") as error:
        menu_action(window, "Uninstall 5graft…").trigger()
    assert "Update.exe is missing" in error.call_args.args[3]
    assert "Installed apps" in error.call_args.args[3]
