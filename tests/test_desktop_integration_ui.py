from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QWizard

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


def test_browse_local_files_opens_the_data_folder_with_a_fonts_folder(app):
    from fivegraft.install import data_directory

    window = make_window()
    folder = data_directory()  # conftest points %AppData% at the test's temporary folder.
    with patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=True) as open_url:
        menu_action(window, "Browse local files").trigger()
    assert (folder / "fonts").is_dir()
    assert open_url.call_args.args[0].toLocalFile() == folder.as_posix()
    with patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=False), \
            patch("fivegraft.messages.QMessageBox.warning") as warning:
        menu_action(window, "Browse local files").trigger()
    assert str(folder) in warning.call_args.args[2]


def test_program_files_are_offered_only_for_installed_copies_and_open_the_install_folder(app, tmp_path):
    assert not menu_action(make_window(), "Browse program files").isVisible()
    with patch("fivegraft.main_window.install_root", return_value=tmp_path / "install"):
        window = make_window()
    action = menu_action(window, "Browse program files")
    assert action.isVisible()
    assert "Uninstall" in action.toolTip()
    with patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=True) as open_url:
        action.trigger()
    assert open_url.call_args.args[0].toLocalFile() == (tmp_path / "install").as_posix()


def test_the_projects_menu_no_longer_uninstalls(app):
    texts = [action.text() for action in make_window().projects_button.menu().actions()]
    assert not any("Uninstall" in text for text in texts)


def uninstall_wizard(tmp_path, running=lambda executable: 0, projects=("One.5graft", "nested/Two.5graft")):
    from fivegraft.install import projects_folder
    from fivegraft.uninstall_wizard import UninstallWizard

    for name in projects:
        path = projects_folder() / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"project")
    root = tmp_path / "install"
    root.mkdir(exist_ok=True)
    wizard = UninstallWizard(root, AppSettings(), running=running)
    wizard.show()
    return wizard


def click(wizard, button):
    wizard.button(button).click()
    flush()


def test_uninstall_wizard_defaults_keep_projects_and_start_the_uninstaller(app, tmp_path):
    from fivegraft.install import UninstallChoices, load_uninstall_choices

    wizard = uninstall_wizard(tmp_path)
    click(wizard, QWizard.WizardButton.NextButton)
    page = wizard.choices_page
    assert page.project_buttons["keep"].isChecked()
    assert not page.keep_settings.isChecked() and not page.keep_logs.isChecked()
    click(wizard, QWizard.WizardButton.NextButton)
    assert wizard.currentPage() is wizard.summary_page
    assert "2 projects" in wizard.summary_page.summary.text()
    with patch("fivegraft.uninstall_wizard.start_uninstaller") as start:
        click(wizard, QWizard.WizardButton.FinishButton)
    start.assert_called_once_with(tmp_path / "install")
    assert wizard.result() == QDialog.DialogCode.Accepted
    assert load_uninstall_choices(tmp_path / "install") == UninstallChoices()


def test_uninstall_wizard_saves_the_chosen_options(app, tmp_path):
    from fivegraft.install import UninstallChoices, load_uninstall_choices

    wizard = uninstall_wizard(tmp_path)
    click(wizard, QWizard.WizardButton.NextButton)
    wizard.choices_page.project_buttons["move"].click()
    wizard.choices_page.keep_settings.click()
    wizard.choices_page.keep_logs.click()
    click(wizard, QWizard.WizardButton.NextButton)
    summary = wizard.summary_page.summary.text()
    assert "5graft_projects" in summary and "Your settings and added fonts" in summary.split("Kept:")[1]
    # Going back and changing a choice updates the summary.
    click(wizard, QWizard.WizardButton.BackButton)
    wizard.choices_page.keep_logs.click()
    click(wizard, QWizard.WizardButton.NextButton)
    assert "Error logs" in wizard.summary_page.summary.text().split("Kept:")[0]
    with patch("fivegraft.uninstall_wizard.start_uninstaller"):
        click(wizard, QWizard.WizardButton.FinishButton)
    assert load_uninstall_choices(tmp_path / "install") == UninstallChoices("move", True, False)


def test_uninstall_wizard_confirms_before_recycling_projects(app, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    wizard = uninstall_wizard(tmp_path)
    click(wizard, QWizard.WizardButton.NextButton)
    wizard.choices_page.project_buttons["recycle"].click()
    with patch("fivegraft.uninstall_wizard.QMessageBox.question",
               return_value=QMessageBox.StandardButton.No) as question:
        click(wizard, QWizard.WizardButton.NextButton)
    assert "2 projects" in question.call_args.args[2]
    assert wizard.currentPage() is wizard.choices_page
    with patch("fivegraft.uninstall_wizard.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
        click(wizard, QWizard.WizardButton.NextButton)
    assert wizard.currentPage() is wizard.summary_page
    assert "Recycle Bin" in wizard.summary_page.summary.text()
    wizard.reject()


def test_uninstall_wizard_without_projects_offers_only_keeping_them(app, tmp_path):
    wizard = uninstall_wizard(tmp_path, projects=())
    buttons = wizard.choices_page.project_buttons
    assert buttons["keep"].isEnabled()
    assert not buttons["move"].isEnabled() and not buttons["recycle"].isEnabled()
    wizard.reject()


def test_uninstall_wizard_waits_until_5graft_is_closed(app, tmp_path):
    open_copies = [1]
    wizard = uninstall_wizard(tmp_path, running=lambda executable: open_copies[0])
    click(wizard, QWizard.WizardButton.NextButton)
    assert wizard.currentPage() is wizard.welcome and wizard.welcome.running.isVisible()
    open_copies[0] = 0
    click(wizard, QWizard.WizardButton.NextButton)
    click(wizard, QWizard.WizardButton.NextButton)
    open_copies[0] = 2  # Opened again before Uninstall.
    with patch("fivegraft.uninstall_wizard.start_uninstaller") as start:
        click(wizard, QWizard.WizardButton.FinishButton)
        start.assert_not_called()
        assert wizard.isVisible() and wizard.summary_page.running.isVisible()
        open_copies[0] = 0
        click(wizard, QWizard.WizardButton.FinishButton)
    start.assert_called_once()


def test_uninstall_wizard_failure_discards_choices_and_points_to_installed_apps(app, tmp_path):
    wizard = uninstall_wizard(tmp_path)
    click(wizard, QWizard.WizardButton.NextButton)
    click(wizard, QWizard.WizardButton.NextButton)
    with patch("fivegraft.uninstall_wizard.start_uninstaller", side_effect=OSError("Update.exe is missing")), \
            patch("fivegraft.uninstall_wizard.show_error") as error:
        click(wizard, QWizard.WizardButton.FinishButton)
    assert "Update.exe is missing" in error.call_args.args[3]
    assert "Installed apps" in error.call_args.args[3]
    assert not (tmp_path / "install" / "uninstall-choices.json").exists()
    assert wizard.result() == QDialog.DialogCode.Rejected


def test_uninstall_wizard_needs_an_installed_copy(app):
    from fivegraft.uninstall_wizard import run_uninstall_wizard

    with patch("fivegraft.uninstall_wizard.show_error") as error:
        assert run_uninstall_wizard(None, AppSettings()) == 1
    error.assert_called_once()
