"""Update notifications, independent of project editing.

Installed Windows copies fetch updates in the background, then ask when to
install: Yes (restart now), Later (when 5graft closes), or No (ask again at the
next startup check). Other copies link to the GitHub release page instead.
"""

from PySide6.QtCore import QObject, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QMessageBox

from . import __version__
from .updates import InstalledUpdater, UpdateChecker, installed_update_manager
from .versioning import bump_kind, parse_version


def migration_note(version) -> str:
    """A minor or major update converts saved data that older versions then cannot read."""
    try:
        kind = bump_kind(parse_version(__version__), parse_version(str(version)))
    except ValueError:
        return ""
    if kind == "patch":
        return ""
    return (" This update converts projects and settings to a newer format; "
            "projects you save afterwards can't be opened by earlier versions of 5graft.")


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
        self._ready = None  # a downloaded update, installed only if the user chooses to
        self._install_on_close = False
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
        if not self.window.settings.check_updates_on_startup:
            return
        if self._ready is not None:
            # Downloaded earlier but declined (No) or never answered: ask again.
            self._show_ready()
        else:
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
        if release.version > parse_version(__version__):
            self._show_message(
                f"5graft {release.version} is available. You have version {__version__}.",
                "View the release notes and download the update from GitHub. "
                "Save your work before replacing the app. Your project files stay on your computer."
                + migration_note(release.version),
                choices=(("View update", lambda: self._open_release(release)), ("Later", None)),
            )
        elif manual:
            self._show_message(f"5graft {__version__} is up to date.")

    def _checked(self, update):
        if update is None:
            self._completed_up_to_date()
            return
        self._downloading = update.TargetFullRelease.Version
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
        version = getattr(self._ready, "TargetFullRelease", self._ready).Version
        self._show_message(
            "A new 5graft update is available. Would you like to update?",
            f"Yes restarts 5graft and installs version {version}. "
            "Later installs it when you close 5graft. "
            f"No keeps version {__version__} for now. Your projects and settings are kept."
            + migration_note(version),
            choices=(("Yes", self._install_now), ("Later", self._install_later), ("No", self._decline)),
        )

    def _install_now(self):
        # Closing asks about unsaved changes; dispose() then starts the install.
        # If that close is cancelled, the update still installs on the next close.
        self._install_on_close = True
        self._restart = True
        if not self.window.close():
            self._restart = False

    def _install_later(self):
        self._install_on_close = True

    def discard_pending_install(self):
        """Never install a downloaded update after exit, for example because 5graft is being uninstalled."""
        self._install_on_close = False

    def _decline(self):
        # The download is kept, so the next startup check asks again without downloading.
        self._install_on_close = False

    def _open_release(self, release):
        if not QDesktopServices.openUrl(QUrl(release.url)):
            self._show_message("Could not open your browser.", f"Download the update at {release.url}")

    def _show_message(self, text, details="", *, choices=()):
        """choices: (label, callback) pairs; the last one also answers Esc or closing the box."""
        box = QMessageBox(self.window)
        box.setWindowTitle("5graft updates")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setInformativeText(details)
        box.setIcon(QMessageBox.Icon.Information)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setWindowModality(Qt.WindowModality.NonModal)
        buttons = []
        checkbox = None
        if choices:
            for index, (label, _) in enumerate(choices):
                last = index == len(choices) - 1
                buttons.append(box.addButton(label, QMessageBox.ButtonRole.RejectRole if last else QMessageBox.ButtonRole.AcceptRole))
            # Enter picks Later (never an immediate restart); Esc and closing pick the last choice.
            box.setDefaultButton(buttons[1])
            box.setEscapeButton(buttons[-1])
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
            if choices:
                # Closing the box without a click (or dispose) counts as the last choice.
                clicked = box.clickedButton()
                index = next((i for i, button in enumerate(buttons) if button == clicked), len(choices) - 1)
                callback = choices[index][1]
                if callback is not None:
                    callback()

        box.finished.connect(finished)
        # Nonmodal: startup notifications never interrupt a drawing action or a save dialog.
        box.show()

    def dispose(self):
        self._startup_timer.stop()
        self.checker.cancel()
        if self.installed is not None:
            self.installed.cancel()
            if self._ready is not None and self._install_on_close:
                ready, self._ready = self._ready, None
                self.installed.install_after_exit(ready, restart=self._restart)
        if self._dialog is not None:
            self._dialog.reject()
