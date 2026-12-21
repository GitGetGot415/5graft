"""Update notifications, independent of project editing.

Installed copies download updates in the background and install them when
5graft closes, or at once through Restart now. Other copies link to the
GitHub release page instead.
"""

from PySide6.QtCore import QObject, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QMessageBox

from . import __version__
from .updates import InstalledUpdater, UpdateChecker, display_version, installed_update_manager, version_number


class UpdateController(QObject):
    def __init__(self, window, *, checker=None, installed=None):
        super().__init__(window)
        self.window = window
        self.checker = checker if checker is not None else UpdateChecker(self)
        self.checker.completed.connect(self._completed)
        self.checker.failed.connect(self._failed)
        if installed is None:
            manager = installed_update_manager()
            installed = InstalledUpdater(manager, self) if manager is not None else None
        self.installed = installed
        self._ready = None  # a downloaded update, installed when 5graft closes
        self._restart = False
        self._downloading = None  # version text while a download runs
        if installed is not None:
            installed.checked.connect(self._checked)
            installed.progress.connect(self._progress)
            installed.downloaded.connect(self._downloaded)
            installed.failed.connect(self._failed)
            self._ready = installed.pending()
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
                if self.installed is not None and self.installed.busy:
                    self.installed.cancel()
                    self._end_download()

    def check(self, *, manual=False):
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        self._manual = self._manual or manual
        if self.installed is None:
            if manual:
                self.window.statusBar().showMessage("Checking GitHub for 5graft updates…", 10_000)
            self.checker.check()
            return
        if self._ready is not None:
            if self._manual:
                self._manual = False
                self._show_ready()
            return
        if manual and self._downloading is None:
            self.window.statusBar().showMessage("Checking GitHub for 5graft updates…", 10_000)
        # While a check or download runs, its result also answers this request.
        self.installed.check()

    def _completed(self, release):
        manual, self._manual = self._manual, False
        if manual:
            self.window.statusBar().clearMessage()
        if release.version > version_number(__version__):
            self._show_message(
                f"5graft {release.version} is available. You have version {__version__}.",
                "View the release notes and download the update from GitHub. "
                "Save your work before replacing the app. Your project files stay on your computer.",
                action="View update", on_action=lambda: self._open_release(release),
            )
        elif manual:
            self._show_message(f"5graft {__version__} is up to date.")

    def _checked(self, update):
        if update is None:
            self._completed_up_to_date()
            return
        self._downloading = display_version(update.TargetFullRelease.Version)
        self._progress(0)
        self.installed.download(update)

    def _completed_up_to_date(self):
        manual, self._manual = self._manual, False
        if manual:
            self.window.statusBar().clearMessage()
            self._show_message(f"5graft {__version__} is up to date.")

    def _progress(self, percent):
        if self._downloading is not None:
            self.window.statusBar().showMessage(f"Downloading 5graft {self._downloading}… {percent}%")

    def _downloaded(self, update):
        self._end_download()
        self._manual = False
        self._ready = update
        self._show_ready()

    def _end_download(self):
        if self._downloading is not None:
            self._downloading = None
            self.window.statusBar().clearMessage()

    def _failed(self, message):
        self._end_download()
        manual, self._manual = self._manual, False
        if manual:
            self.window.statusBar().clearMessage()
            self._show_message(message)

    def _show_ready(self):
        # A pending update from an earlier session is an asset; a fresh download is UpdateInfo.
        version = display_version(getattr(self._ready, "TargetFullRelease", self._ready).Version)
        self._show_message(
            f"5graft {version} is ready to install. You have version {__version__}.",
            "Restart now to update, or it installs when you close 5graft. "
            "Your projects and settings are kept.",
            action="Restart now", on_action=self._restart_now,
        )

    def _restart_now(self):
        # Closing asks about unsaved changes; dispose() then starts the install.
        self._restart = True
        if not self.window.close():
            self._restart = False

    def _open_release(self, release):
        if not QDesktopServices.openUrl(QUrl(release.url)):
            self._show_message("Could not open your browser.", f"Download the update at {release.url}")

    def _show_message(self, text, details="", *, action=None, on_action=None):
        box = QMessageBox(self.window)
        box.setWindowTitle("5graft updates")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setInformativeText(details)
        box.setIcon(QMessageBox.Icon.Information)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setWindowModality(Qt.WindowModality.NonModal)
        action_button = None
        checkbox = None
        if action is not None:
            action_button = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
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
            if action_button is not None and box.clickedButton() == action_button:
                on_action()

        box.finished.connect(finished)
        # Nonmodal: startup notifications never interrupt a drawing action or a save dialog.
        box.show()

    def dispose(self):
        self._startup_timer.stop()
        self.checker.cancel()
        if self.installed is not None:
            self.installed.cancel()
            if self._ready is not None:
                ready, self._ready = self._ready, None
                self.installed.install_after_exit(ready, restart=self._restart)
        if self._dialog is not None:
            self._dialog.reject()
