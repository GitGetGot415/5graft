"""Startup browser for local 5graft project files."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re

from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)

from .appearance import appearance_colors, apply_palette, apply_window_icon, css_color
from .loading_ui import loading_screen, run_loading
from .main_window import CanvasSizeDialog, MainWindow, SettingsDialog
from .model import DEFAULT_SIZE, DEFAULT_STAGE_SIZE
from .project import Project
from .project_io import ProjectError, load_project, save_project
from .settings import AppSettings, load_settings, save_settings

PATH_ROLE = Qt.ItemDataRole.UserRole
ERROR_ROLE = Qt.ItemDataRole.UserRole + 1


@dataclass(frozen=True)
class ProjectListing:
    path: Path
    name: str
    modified: datetime | None
    size_bytes: int | None
    error: str | None = None


def discover_projects(folder: str | Path) -> tuple[list[ProjectListing], str | None]:
    location = Path(folder)
    if not location.is_dir():
        return [], f"Project folder does not exist or is not readable: {location}"
    try:
        paths = sorted(location.glob("*.5graft"), key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError as error:
        return [], f"Could not read this folder: {error}"
    listings: list[ProjectListing] = []
    for path in paths:
        try:
            project = load_project(path)
            info = path.stat()
            modified = datetime.fromtimestamp(info.st_mtime)
            listings.append(ProjectListing(path, project.name, modified, info.st_size))
        except (ProjectError, OSError) as error:
            try:
                info = path.stat()
                modified = datetime.fromtimestamp(info.st_mtime)
                size_bytes = info.st_size
            except OSError:
                modified = None
                size_bytes = None
            listings.append(ProjectListing(path, path.stem, modified, size_bytes, str(error)))
    return listings, None


class ProjectCreateDialog(CanvasSizeDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__("Create project", DEFAULT_STAGE_SIZE, DEFAULT_STAGE_SIZE, parent)
        self.name_input = QLineEdit("Untitled")
        self.name_input.setAccessibleName("Project name")
        form = QFormLayout()
        form.addRow("Project name", self.name_input)
        self.layout().insertLayout(1, form)

    def accept(self) -> None:
        if not self.name_input.text().strip():
            QMessageBox.warning(self, "Project name required", "Enter a project name.")
            return
        super().accept()


class ProjectBrowser(QMainWindow):
    def __init__(self, settings: AppSettings | None = None):
        super().__init__()
        self.settings = settings or load_settings()
        self.editor: MainWindow | None = None
        self.setWindowTitle("5graft Projects")
        self.resize(720, 500)
        self.setMinimumSize(520, 360)
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        self.heading = QLabel("Projects")
        heading_row = QHBoxLayout()
        heading_row.addWidget(self.heading)
        heading_row.addStretch()
        self.settings_button = QPushButton("Settings")
        self.settings_button.clicked.connect(self.open_settings)
        heading_row.addWidget(self.settings_button)
        self.error_logs_button = QPushButton("Open error logs")
        self.error_logs_button.setToolTip("Open the folder containing app.log and crash.log")
        self.error_logs_button.clicked.connect(self.open_error_logs)
        heading_row.addWidget(self.error_logs_button)
        layout.addLayout(heading_row)
        self.folder_label = QLabel()
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.folder_label)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        self.project_list = QListWidget()
        self.project_list.setAccessibleName("Projects in selected folder")
        self.project_list.itemDoubleClicked.connect(lambda _item: self.open_selected())
        self.project_list.currentItemChanged.connect(lambda *_args: self._refresh_open_state())
        layout.addWidget(self.project_list, 1)
        actions = QHBoxLayout()
        self.open_button = QPushButton("Open Selected")
        self.open_button.clicked.connect(self.open_selected)
        actions.addWidget(self.open_button)
        self.rename_button = QPushButton("Rename")
        self.rename_button.setAccessibleName("Rename selected project")
        self.rename_button.clicked.connect(self.rename_selected)
        actions.addWidget(self.rename_button)
        self.delete_button = QPushButton("Delete")
        self.delete_button.setAccessibleName("Delete selected project")
        self.delete_button.clicked.connect(self.delete_selected)
        actions.addWidget(self.delete_button)
        create = QPushButton("Create Project")
        create.clicked.connect(self.create_project)
        actions.addWidget(create)
        choose = QPushButton("Choose Folder")
        choose.clicked.connect(self.choose_folder)
        actions.addWidget(choose)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(lambda: self.refresh())
        actions.addWidget(refresh)
        actions.addStretch()
        layout.addLayout(actions)
        self._apply_appearance()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._system_appearance_changed)
        self.refresh()

    def open_error_logs(self) -> None:
        from .diagnostics import open_error_logs
        open_error_logs(self)

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        previous_folder = self.settings.project_folder
        self.settings = dialog.draft
        from .app import apply_app_font

        apply_app_font(QApplication.instance(), self.settings.font)
        self._apply_appearance()
        if self.settings.project_folder != previous_folder:
            self.refresh()

    def _apply_appearance(self) -> None:
        dark = apply_palette(self.settings)
        text = css_color(appearance_colors(self.settings)[0]["text"])
        self.heading.setStyleSheet(f"font-size: 20px; font-weight: bold; color: {text};")
        apply_window_icon(self, self.settings, dark)

    def _system_appearance_changed(self, *_args) -> None:
        if self.settings.appearance == "System":
            self._apply_appearance()

    def refresh(self, select_path: Path | None = None) -> None:
        folder = Path(self.settings.project_folder)
        self.folder_label.setText(str(folder))
        listings, folder_error = run_loading(self, "Reading projects…", lambda: discover_projects(folder))
        self.error_label.setText(folder_error or ("No projects found. Create one to get started." if not listings else ""))
        self.project_list.clear()
        for listing in listings:
            date = listing.modified.strftime("%Y-%m-%d %H:%M") if listing.modified else "unknown date"
            size = (QLocale().formattedDataSize(listing.size_bytes, 1)
                    if listing.size_bytes is not None else "unknown size")
            text = f"{listing.name}    {date}    {size}"
            if listing.error:
                text += "    [Could not read]"
            item = QListWidgetItem(text)
            item.setData(PATH_ROLE, str(listing.path))
            item.setData(ERROR_ROLE, listing.error)
            if listing.error:
                item.setToolTip(listing.error)
            self.project_list.addItem(item)
        if self.project_list.count():
            selected = next((index for index, listing in enumerate(listings)
                             if listing.path == select_path), 0)
            self.project_list.setCurrentRow(selected)
        self._refresh_open_state()

    def _refresh_open_state(self) -> None:
        item = self.project_list.currentItem()
        self.open_button.setEnabled(item is not None and not item.data(ERROR_ROLE))
        self.rename_button.setEnabled(item is not None)
        self.delete_button.setEnabled(item is not None)

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose projects folder", self.settings.project_folder)
        if not folder:
            return
        self.settings.project_folder = folder
        try:
            save_settings(self.settings)
        except OSError as error:
            QMessageBox.warning(self, "Folder preference could not be saved", str(error))
        self.refresh()

    @staticmethod
    def _filename_for(name: str) -> str:
        filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
        return (filename or "Untitled") + ".5graft"

    def rename_selected(self) -> None:
        item = self.project_list.currentItem()
        if item is None:
            return
        source = Path(item.data(PATH_ROLE))
        name, accepted = QInputDialog.getText(self, "Rename project", "Project name", text=source.stem)
        if not accepted:
            return
        name = name.strip()
        if not name:
            QMessageBox.warning(self, "Project name required", "Enter a project name.")
            return
        destination = source.with_name(self._filename_for(name))
        if destination.name == source.name:
            return
        if destination.exists() and not destination.samefile(source):
            QMessageBox.warning(self, "Project already exists", f"{destination.name} already exists.")
            return
        try:
            source.rename(destination)
        except OSError as error:
            QMessageBox.warning(self, "Project could not be renamed", str(error))
            return
        self.refresh(destination)

    def delete_selected(self) -> None:
        item = self.project_list.currentItem()
        if item is None:
            return
        path = Path(item.data(PATH_ROLE))
        choice = QMessageBox.question(
            self, "Delete project?", f"Permanently delete {path.name}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return
        try:
            path.unlink()
        except OSError as error:
            QMessageBox.warning(self, "Project could not be deleted", str(error))
            return
        self.refresh()

    def create_project(self) -> None:
        dialog = ProjectCreateDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name = dialog.name_input.text().strip()
        destination = Path(self.settings.project_folder) / self._filename_for(name)
        if destination.exists():
            choice = QMessageBox.question(
                self, "Replace project?", f"Replace {destination.name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if choice != QMessageBox.StandardButton.Yes:
                return
        project = Project.create(name, dialog.width_input.value(), dialog.height_input.value(),
                                 sprite_width=DEFAULT_SIZE, sprite_height=DEFAULT_SIZE)
        try:
            run_loading(self, "Creating project…", lambda: save_project(destination, project))
        except ProjectError as error:
            QMessageBox.warning(self, "Project could not be created", str(error))
            return
        self.open_project(project, destination)

    def open_selected(self) -> None:
        item = self.project_list.currentItem()
        if item is None:
            return
        error = item.data(ERROR_ROLE)
        if error:
            QMessageBox.warning(self, "Project could not be opened", error)
            return
        path = Path(item.data(PATH_ROLE))
        try:
            project = run_loading(self, "Opening project…", lambda: load_project(path))
        except ProjectError as load_error:
            QMessageBox.warning(self, "Project could not be opened", str(load_error))
            self.refresh()
            return
        self.open_project(project, path)

    def open_project(self, project: Project, path: Path) -> None:
        with loading_screen(self, "Preparing project…"):
            self.editor = MainWindow(project, path, project_browser=self)
        self.editor.show()
        self.hide()

    def editor_closed(self) -> None:
        self.editor = None
        self._apply_appearance()
        self.refresh()
        self.show()
        self.raise_()
