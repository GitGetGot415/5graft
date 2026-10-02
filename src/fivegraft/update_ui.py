"""Update notifications and download links, independent of project editing."""

from PySide6.QtCore import QObject, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QMessageBox

from . import __version__
from .updates import UpdateChecker, version_number


class UpdateController(QObject):
    def __init__(self, window, *, checker=None):
        super().__init__(window)
        self.window = window
        self.checker = checker if checker is not None else UpdateChecker(self)
        self.checker.completed.connect(self._completed)
        self.checker.failed.connect(self._failed)
        self._manual = False
        self._dialog = None
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.timeout.connect(self._startup_check)

    def schedule_startup(self):
        self._startup_timer.start(1500)

    def _startup_check(self):
        if self.window.settings.check_updates_on_startup:
            self.check()

    def settings_changed(self):
        if self._dialog is not None and self._dialog.checkBox() is not None:
            self._dialog.checkBox().setChecked(self.window.settings.check_updates_on_startup)
        if not self.window.settings.check_updates_on_startup:
            self._startup_timer.stop()
            if not self._manual:
                self.checker.cancel()

    def check(self, *, manual=False):
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        self._manual = self._manual or manual
        if manual:
            self.window.statusBar().showMessage("Checking GitHub for 5graft updates…", 10_000)
        self.checker.check()

    def _completed(self, release):
        manual, self._manual = self._manual, False
        if manual:
            self.window.statusBar().clearMessage()
        if release.version > version_number(__version__):
            self._show_message(
                f"5graft {release.version} is available. You have version {__version__}.",
                "View the release notes and download the update from GitHub. "
                "Save your work before replacing the app. Your project files stay on your computer.",
                release=release,
            )
        elif manual:
            self._show_message(f"5graft {__version__} is up to date.")

    def _failed(self, message):
        manual, self._manual = self._manual, False
        if manual:
            self.window.statusBar().clearMessage()
            self._show_message(message)

    def _show_message(self, text, details="", *, release=None):
        box = QMessageBox(self.window)
        box.setWindowTitle("5graft updates")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setInformativeText(details)
        box.setIcon(QMessageBox.Icon.Information)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setWindowModality(Qt.WindowModality.NonModal)
        download = None
        checkbox = None
        if release is not None:
            download = box.addButton("View update", QMessageBox.ButtonRole.AcceptRole)
            later = box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(later)
            checkbox = QCheckBox("Check for updates at startup", box)
            checkbox.setChecked(self.window.settings.check_updates_on_startup)
            box.setCheckBox(checkbox)
        else:
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
        self._dialog = box

        def finished(_):
            self._dialog = None
            if checkbox is not None and checkbox.isChecked() != self.window.settings.check_updates_on_startup:
                self.window.settings.check_updates_on_startup = checkbox.isChecked()
                self.window._save_settings_quietly()
                self.settings_changed()
            if download is not None and box.clickedButton() == download:
                if not QDesktopServices.openUrl(QUrl(release.url)):
                    self._show_message("Could not open your browser.", f"Download the update at {release.url}")

        box.finished.connect(finished)
        # Nonmodal: startup notifications never interrupt a drawing action or a save dialog.
        box.show()

    def dispose(self):
        self._startup_timer.stop()
        self.checker.cancel()
        if self._dialog is not None:
            self._dialog.reject()
