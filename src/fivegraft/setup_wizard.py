"""First-run setup, shown once after Velopack's installer starts 5graft.

Choices take effect only on Finish; Cancel keeps the defaults and creates nothing.
Appearance and font preview live while the wizard is open.
"""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QLabel, QVBoxLayout, QWizard, QWizardPage,
)

from .appearance import appearance_options, apply_palette, apply_window_icon, resolve_theme, system_is_dark
from .install import DesktopIntegration
from .messages import show_error
from .settings import AppSettings, save_settings


def _page(title: str, text: str) -> tuple[QWizardPage, QVBoxLayout]:
    page = QWizardPage()
    page.setTitle(title)
    layout = QVBoxLayout(page)
    label = QLabel(text)
    label.setWordWrap(True)
    layout.addWidget(label)
    return page, layout


class SetupWizard(QWizard):
    def __init__(self, settings: AppSettings, integration: DesktopIntegration | None = None, parent=None):
        super().__init__(parent)
        from .app import available_fonts

        self.setWindowTitle("Set up 5graft")
        # The classic style follows the application palette, so the live preview reaches every page.
        self.setWizardStyle(QWizard.WizardStyle.ClassicStyle)
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage)
        self.setMinimumWidth(460)
        self.draft = deepcopy(settings)
        self.integration = integration

        installed = "5graft is installed for your Windows account and is in the Start menu. " if integration else ""
        welcome, _ = _page("Welcome to 5graft", installed + "Choose a few options to get started. "
                           "You can change any of them later in Settings.")
        self.addPage(welcome)

        self.desktop_shortcut = self.file_association = None
        if integration is not None:
            page, layout = _page("Shortcuts and files", "Choose how you would like to start 5graft.")
            self.desktop_shortcut = QCheckBox("Create a desktop shortcut")
            self.desktop_shortcut.setAccessibleName("Create a desktop shortcut")
            self.file_association = QCheckBox("Open .5graft projects with 5graft")
            self.file_association.setAccessibleName("Open .5graft projects with 5graft")
            self.file_association.setToolTip("Double-click a project file to open it in 5graft.")
            for checkbox in (self.desktop_shortcut, self.file_association):
                checkbox.setChecked(True)
                layout.addWidget(checkbox)
            layout.addStretch()
            self.addPage(page)

        page, layout = _page("Preferences", "Changes preview right away.")
        form = QFormLayout()
        self.appearance = QComboBox()
        # Custom colors need their own editor; it stays available in Settings.
        self.appearance.addItems([option for option in appearance_options() if option != "Custom"])
        self.appearance.setCurrentText(self.draft.appearance)
        self.appearance.setAccessibleName("Appearance")
        form.addRow("Appearance", self.appearance)
        self.font = QComboBox()
        for label, filename in available_fonts():
            self.font.addItem(label, filename)
        self.font.setCurrentIndex(max(0, self.font.findData(self.draft.font)))
        self.font.setAccessibleName("Font")
        form.addRow("Font", self.font)
        self.check_updates_on_startup = QCheckBox("Check for updates at startup")
        self.check_updates_on_startup.setChecked(self.draft.check_updates_on_startup)
        self.check_updates_on_startup.setAccessibleName("Check for updates at startup")
        self.check_updates_on_startup.setToolTip("Only release information is requested; projects are never uploaded.")
        form.addRow("Updates", self.check_updates_on_startup)
        layout.addLayout(form)
        layout.addStretch()
        self.addPage(page)

        self.appearance.currentTextChanged.connect(self._choices_changed)
        self.font.currentIndexChanged.connect(self._choices_changed)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._apply_look)
        self._choices_changed()

    def _choices_changed(self, *_):
        self.draft.appearance = self.appearance.currentText()
        self.draft.font = self.font.currentData() or "W95F.otf"
        self._apply_look()

    def _apply_look(self, *_):
        from .app import apply_app_font

        theme = resolve_theme(self.draft, system_dark=system_is_dark())
        apply_palette(theme)
        apply_window_icon(self, theme)
        apply_app_font(QApplication.instance(), self.draft.font)

    def accept(self):
        self._choices_changed()
        self.draft.check_updates_on_startup = self.check_updates_on_startup.isChecked()
        try:
            save_settings(self.draft)
        except OSError as error:
            show_error(self, "Settings", "saved", error)
        if self.integration is not None:
            for enabled, change, subject, on, off in (
                (self.desktop_shortcut.isChecked(), self.integration.set_shortcut,
                 "Desktop shortcut", "created", "removed"),
                (self.file_association.isChecked(), self.integration.set_file_association,
                 "Opening .5graft files with 5graft", "set up", "turned off"),
            ):
                try:
                    change(enabled)
                except OSError as error:
                    show_error(self, subject, on if enabled else off, error)
        super().accept()


def run_setup_wizard(settings: AppSettings, integration: DesktopIntegration | None) -> AppSettings:
    """Show the wizard before the editor; return the chosen settings, or the given ones if cancelled."""
    app = QApplication.instance()
    # No editor window exists yet; closing the wizard must not end the application.
    quit_on_close = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    wizard = SetupWizard(settings, integration)
    try:
        return wizard.draft if wizard.exec() == QDialog.DialogCode.Accepted else settings
    finally:
        wizard.deleteLater()
        app.setQuitOnLastWindowClosed(quit_on_close)
