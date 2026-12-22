"""The uninstall wizard, opened by the "Uninstall 5graft" shortcut in the install folder.

It asks what happens to projects, settings, and logs, saves those choices beside the
shortcut for Velopack's before-uninstall hook (see install.remove_installed_data), and
starts Velopack's uninstaller. Nothing is removed until the last page's Uninstall button.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QGroupBox, QLabel, QMessageBox, QRadioButton, QVBoxLayout, QWizard,
    QWizardPage,
)

from .appearance import apply_palette, apply_window_icon, resolve_theme, system_is_dark
from .install import (
    MOVED_PROJECTS, RECOVERED_PROJECTS, UninstallChoices, discard_uninstall_choices, other_running_copies,
    project_files, projects_folder, save_uninstall_choices, start_uninstaller,
)
from .messages import show_error
from .settings import AppSettings

# Shown instead of full paths, which cannot wrap in a narrow wizard.
DATA_FOLDER = r"%AppData%\5graft"
PROJECTS_FOLDER = rf"{DATA_FOLDER}\projects"
PROJECT_LABELS = {
    "keep": "Keep them where they are",
    "move": rf"Move them to Documents\{MOVED_PROJECTS}",
    "recycle": "Move them to the Recycle Bin",
}


def _label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def _projects_text(count: int) -> str:
    return "1 project" if count == 1 else f"{count} projects"


class _WelcomePage(QWizardPage):
    def __init__(self, wizard: "UninstallWizard"):
        super().__init__()
        self._wizard = wizard
        self.setTitle("Uninstall 5graft")
        layout = QVBoxLayout(self)
        layout.addWidget(_label(
            "This removes 5graft from your Windows account, along with its Start menu and desktop shortcuts "
            "and the .5graft file association. Next, choose what happens to your projects, settings, and "
            "error logs."))
        self.running = _label("5graft is open. Save your work and close every 5graft window, then click Next.")
        self.running.setAccessibleName("5graft is open")
        self.running.setVisible(False)
        layout.addWidget(self.running)
        layout.addStretch()

    def validatePage(self) -> bool:
        return self._wizard.closed_everywhere(self.running)


class _ChoicesPage(QWizardPage):
    def __init__(self, wizard: "UninstallWizard"):
        super().__init__()
        self._wizard = wizard
        self.setTitle("Choose what to keep")
        layout = QVBoxLayout(self)

        projects = QGroupBox("Projects")
        projects_layout = QVBoxLayout(projects)
        count = len(wizard.projects)
        found = f"{_projects_text(count)} in {PROJECTS_FOLDER}" if count else f"No projects in {PROJECTS_FOLDER}"
        projects_layout.addWidget(_label(found + ". Other files in that folder are always kept."))
        self.project_choice = QButtonGroup(self)
        self.project_buttons: dict[str, QRadioButton] = {}
        for choice, text in PROJECT_LABELS.items():
            button = QRadioButton(text)
            button.setAccessibleName(text)
            button.setEnabled(choice == "keep" or count > 0)
            self.project_choice.addButton(button)
            self.project_buttons[choice] = button
            projects_layout.addWidget(button)
        self.project_buttons["keep"].setChecked(True)
        layout.addWidget(projects)

        others = QGroupBox("Settings and logs")
        others_layout = QVBoxLayout(others)
        self.keep_settings = QCheckBox("Keep my settings and added fonts for a later reinstall")
        self.keep_settings.setAccessibleName("Keep my settings and added fonts")
        self.keep_logs = QCheckBox("Keep error logs")
        self.keep_logs.setAccessibleName("Keep error logs")
        others_layout.addWidget(self.keep_settings)
        others_layout.addWidget(self.keep_logs)
        layout.addWidget(others)
        layout.addWidget(_label("The desktop shortcut and the .5graft file association are always removed, "
                                "because they would no longer work."))
        layout.addStretch()

    def project_action(self) -> str:
        return next(choice for choice, button in self.project_buttons.items() if button.isChecked())

    def validatePage(self) -> bool:
        if self.project_action() != "recycle":
            return True
        answer = QMessageBox.question(
            self, "Uninstall 5graft",
            f"Move {_projects_text(len(self._wizard.projects))} to the Recycle Bin when 5graft is uninstalled?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes


class _SummaryPage(QWizardPage):
    def __init__(self, wizard: "UninstallWizard"):
        super().__init__()
        self._wizard = wizard
        self.setTitle("Ready to uninstall")
        layout = QVBoxLayout(self)
        self.summary = _label()
        self.summary.setAccessibleName("Uninstall summary")
        layout.addWidget(self.summary)
        self.running = _label("5graft is open. Save your work and close every 5graft window, "
                              "then click Uninstall.")
        self.running.setVisible(False)
        layout.addWidget(self.running)
        layout.addStretch()

    def initializePage(self) -> None:
        self.running.setVisible(False)
        self.summary.setText(self._wizard.summary())


class UninstallWizard(QWizard):
    def __init__(self, root: Path, settings: AppSettings, *, running=other_running_copies, parent=None):
        super().__init__(parent)
        self.root = root
        self.settings = settings
        self._running = running
        self.projects_folder = projects_folder()
        self.projects = project_files(self.projects_folder)
        self.setWindowTitle("Uninstall 5graft")
        # The classic style follows the application palette, like the setup wizard.
        self.setWizardStyle(QWizard.WizardStyle.ClassicStyle)
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage)
        self.setButtonText(QWizard.WizardButton.FinishButton, "Uninstall")
        self.setMinimumWidth(500)
        self.welcome = _WelcomePage(self)
        self.choices_page = _ChoicesPage(self)
        self.summary_page = _SummaryPage(self)
        for page in (self.welcome, self.choices_page, self.summary_page):
            self.addPage(page)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._apply_look)
        self._apply_look()

    def _apply_look(self, *_):
        theme = resolve_theme(self.settings, system_dark=system_is_dark())
        apply_palette(theme)
        apply_window_icon(self, theme)

    def choices(self) -> UninstallChoices:
        page = self.choices_page
        return UninstallChoices(page.project_action(), page.keep_settings.isChecked(), page.keep_logs.isChecked())

    def closed_everywhere(self, notice: QLabel) -> bool:
        """False, showing the notice, while another 5graft window is open."""
        try:
            running = self._running(self.root / "current" / "5graft.exe")
        except OSError:
            running = 0  # Unknown; Velopack's uninstaller still closes 5graft itself.
        notice.setVisible(running > 0)
        return running == 0

    def summary(self) -> str:
        choices = self.choices()
        removed = ["5graft and its Start menu shortcut", "The desktop shortcut and the .5graft file association"]
        moved = [rf"Projects saved inside 5graft's program folder, to Documents\{RECOVERED_PROJECTS}"]
        kept = []
        (kept if choices.keep_settings else removed).append("Your settings and added fonts")
        (kept if choices.keep_logs else removed).append("Error logs")
        projects = f"Your {_projects_text(len(self.projects))}"
        if self.projects and choices.projects == "move":
            moved.insert(0, rf"{projects}, to Documents\{MOVED_PROJECTS}")
        elif self.projects and choices.projects == "recycle":
            moved.insert(0, f"{projects}, to the Recycle Bin")
        elif self.projects:
            kept.append(f"{projects} in {PROJECTS_FOLDER}")
        kept.append(f"Any other files you saved, including those in {DATA_FOLDER}")
        lines = []
        for heading, items in (("Removed:", removed), ("Moved:", moved), ("Kept:", kept)):
            lines += [heading, *(f"  •  {item}" for item in items), ""]
        return "\n".join(lines).rstrip()

    def accept(self):
        if not self.closed_everywhere(self.summary_page.running):
            return
        try:
            save_uninstall_choices(self.root, self.choices())
            start_uninstaller(self.root)
        except OSError as error:
            try:
                discard_uninstall_choices(self.root)  # A later uninstall must not reuse them.
            except OSError:
                pass
            show_error(self, "5graft", "uninstalled",
                       f"{error}\nUninstall it from Settings > Apps > Installed apps instead.")
            self.reject()
            return
        super().accept()


def run_uninstall_wizard(root: Path | None, settings: AppSettings) -> int:
    """Show the wizard as its own program; return the process exit code."""
    if root is None:
        show_error(None, "5graft", "uninstalled", "Only a copy installed with 5graft-win-Setup.exe can be "
                   "uninstalled. Delete this folder to remove it.")
        return 1
    wizard = UninstallWizard(root, settings)
    try:
        return 0 if wizard.exec() == QWizard.DialogCode.Accepted else 1
    finally:
        wizard.deleteLater()
        QApplication.processEvents()
