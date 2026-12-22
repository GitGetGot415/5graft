from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QWizard

from fivegraft.appearance import color_from_hex, resolve_theme
from fivegraft.dialogs import SettingsDialog
from fivegraft import settings as settings_module
from fivegraft.settings import AppSettings, load_settings
from fivegraft.setup_wizard import SetupWizard, run_setup_wizard
from qt_helpers import flush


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
