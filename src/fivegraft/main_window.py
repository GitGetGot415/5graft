"""Editor window: project and editor state, playback, tool rail, and shortcuts."""

from __future__ import annotations

from copy import copy
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, QElapsedTimer
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout,
    QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QSpinBox, QToolButton,
    QVBoxLayout, QWidget, QInputDialog, QLineEdit, QSlider, QStyleFactory, QMenu, QScrollArea,
    QSplitter, QTabWidget, QSizePolicy,
)

from .values import size_text
from .messages import IMPORT_COSTUMES, show_error
from .canvas import CanvasWidget, StagePreviewWidget, image_for
from . import __version__
from .browsers import CostumeBrowser, SpriteBrowser
from .appearance import (
    apply_palette, apply_window_icon, color_from_hex, contrast_text, css_color, resolve_theme,
    system_is_dark,
)
from .color_picker import ColorPicker, color_to_hex
from .model import DEFAULT_SIZE, PixelDocument, RGBA
from .menu_button import MenuButton
from .loading_ui import LoadingDialog, loading_screen, run_loading
from .png_io import PngError, save_png
from .project import Project, SpriteTrack, TICKS_PER_SECOND, MAX_PROJECT_RGBA_BYTES
from .animation import Sprite, new_id
from .code import clamp_translation, translate_path
from .runtime import pixel_position, RuntimeDiagnostic, EvaluationCancelled
from .graphics import render_graphics
from .timeline_ui import TimelineController
from .media_ui import ANIMATION_FORMATS, MediaController
from .project_io import ProjectError, load_project, save_project
from .resources import accent_asset_pixmap
from .settings import (
    ACTION_LABELS, DEFAULT_TOOL_SHORTCUTS, RECENT_COLOR_LIMIT, AppSettings, load_settings, save_settings,
)
from .tools import TOOL_INFO, TOOLS, tool_icon
from .text_ui import TextDialog
from .nested_code_ui import CodeEditor
from .playback_audio import AudioPlayback
from .dialogs import CanvasResizeDialog, SettingsDialog
from .install import (
    RECOVERED_PROJECTS, DesktopIntegration, data_directory, install_root, projects_folder, start_uninstaller,
    user_font_folder,
)


CONTROL_ICONS = {
    "zoom_out": "-.png",
    "fit": "Fit.png",
    "zoom_in": "+.png",
    "settings": "Settings.png",
}


ZOOM_BUTTON_SIZE = 30


def _existing_folder(folder: Path) -> Path:
    """Create a default dialog folder if possible; a file dialog falls back by itself otherwise."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return folder


class SectionHeaderButton(QToolButton):
    """A section header with the native collapsed and expanded triangles."""

    def refresh_arrow(self) -> None:
        self.setIcon(QIcon())
        self.setArrowType(Qt.ArrowType.DownArrow if self.isChecked() else Qt.ArrowType.RightArrow)


class CollapsibleSection(QWidget):
    """A keyboard-operable heading that removes hidden controls from the layout."""

    def __init__(self, title: str, expanded: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.title = title
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = SectionHeaderButton()
        self.header.setCheckable(True)
        self.header.setChecked(expanded)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.setMinimumHeight(30)
        layout.addWidget(self.header)
        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(5, 5, 5, 7)
        self.content_layout.setSpacing(5)
        layout.addWidget(self.content)
        self.header.toggled.connect(self._update_expanded)
        self._update_expanded(expanded)

    def _update_expanded(self, expanded: bool) -> None:
        self.header.refresh_arrow()
        self.header.setText(self.title)
        self.header.setAccessibleName(("Collapse " if expanded else "Expand ") + self.title)
        self.header.setToolTip(("Collapse " if expanded else "Expand ") + self.title)
        self.content.setVisible(expanded)
        self.updateGeometry()

    def is_expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        self.header.setChecked(expanded)

    def set_accent(self, accent: str, dark: bool, surfaces: dict[str, QColor], *, custom: bool = False) -> None:
        background = css_color(surfaces["section"])
        border = css_color(surfaces["section_border"])
        selected = color_from_hex(accent)
        brightness = (299 * selected.red() + 587 * selected.green() + 114 * selected.blue()) / 1000
        if brightness < 145 and not custom:
            selected = QColor(*(round(channel * .4 + 153) for channel in
                                (selected.red(), selected.green(), selected.blue())))
        selected_color = css_color(selected)
        hover = QColor(*(round(channel * .7 + 76.5) for channel in
                         (selected.red(), selected.green(), selected.blue())), selected.alpha())
        hover_color = css_color(hover)
        selected_text = contrast_text(selected).name()
        hover_text = contrast_text(hover).name()
        self.header.setStyleSheet(
            f"QToolButton {{ text-align: left; padding: 4px 7px; font-weight: 600; "
            f"background-color: {background}; border: 1px solid {border}; "
            f"border-radius: 4px; color: {css_color(accent)}; }}"
            f"QToolButton:hover {{ background-color: {selected_color}; "
            f"border-color: {hover_color}; color: {selected_text}; }}"
            f"QToolButton:checked {{ background-color: {selected_color}; border-color: {selected_color}; "
            f"color: {selected_text}; }}"
            f"QToolButton:checked:hover {{ background-color: {hover_color}; "
            f"border-color: {hover_color}; color: {hover_text}; }}"
        )


class MainWindow(QMainWindow):
    def __init__(self, project: Project | None = None, project_path: str | Path | None = None,
                 *, settings: AppSettings | None = None):
        super().__init__()
        self.settings = settings if settings is not None else load_settings()
        self.settings.section_expanded["timeline"] = False
        self.project = project or Project.create(initially_saved=True)
        from .evaluation_ui import EvaluationProgress
        self.project.evaluation_progress = EvaluationProgress(self)
        self.project_path = Path(project_path) if project_path is not None else None
        self.document = self.project.active_document
        self.theme = resolve_theme(self.settings, system_dark=system_is_dark())
        self.active_color: RGBA = color_from_hex(self.theme.accent).getRgb()
        self.last_folder = str(self.project_path.parent if self.project_path else projects_folder())
        self._shortcuts: list[QShortcut] = []
        self.sections: dict[str, CollapsibleSection] = {}
        self._sprite_undo: list[tuple] = []
        self._sprite_redo: list[tuple] = []
        self._sprite_checkpoint = self.project.snapshot()
        self._play_tick = self.project.playhead_tick
        self._showing_previous_costume = False
        self._hover_tick: int | None = None
        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_step)
        self._play_clock = QElapsedTimer()
        self._play_base_tick = 0
        self.audio = AudioPlayback(self)
        self.timeline = TimelineController(self)
        self.media = MediaController(self)
        self.timeline.playback_toggle_requested.connect(self.toggle_play)
        self.timeline.playback_stop_requested.connect(self.stop_playback)
        self.timeline.seek_requested.connect(self.seek)
        self.timeline.project_changed.connect(self._sprite_edited)
        self.timeline.selection_requested.connect(self._select_costume)
        self.timeline.track_enabled_requested.connect(self._set_track_enabled)
        self.timeline.track_step_requested.connect(self._step_track)
        self.timeline.sound_requested.connect(self._show_sound)
        self.timeline.hover_requested.connect(self._preview_hover_tick)
        self.install_root = install_root()
        self._uninstall_on_close = False
        self._build_ui()
        from .update_ui import UpdateController
        self.updates = UpdateController(self)
        self.desktop_integration = DesktopIntegration.for_this_copy()
        self._bind_shortcuts()
        self._apply_appearance()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._system_appearance_changed)
        self._adopt_workspace_document()
        self.resize(1260, 830)
        if self.timeline.timeline_section.is_expanded():
            self.workspace_splitter.setSizes([600, 180])
        self.setMinimumSize(720, 480)

    def _add_section(self, parent_layout: QVBoxLayout, key: str, title: str) -> CollapsibleSection:
        section = CollapsibleSection(title, self.settings.section_expanded[key])
        section.header.toggled.connect(lambda expanded, name=key: self._section_toggled(name, expanded))
        self.sections[key] = section
        parent_layout.addWidget(section)
        return section

    def _section_toggled(self, key: str, expanded: bool) -> None:
        self.settings.section_expanded[key] = expanded
        if key == "timeline":
            self._set_timeline_expanded(expanded)
        try:
            save_settings(self.settings)
        except OSError as error:
            self.statusBar().showMessage(f"Panel layout could not be saved: {error}", 5000)

    def _set_timeline_expanded(self, expanded: bool) -> None:
        pane = self.workspace_splitter.widget(1)
        sizes = self.workspace_splitter.sizes()
        total = sum(sizes)
        if expanded:
            pane.setMaximumHeight(16777215)
            pane.layout().activate()
            height = self._expanded_timeline_height or pane.sizeHint().height()
        else:
            if self._expanded_timeline_height is None or pane.maximumHeight() == 16777215:
                self._expanded_timeline_height = sizes[1] if pane.isVisible() else None
            height = self.timeline.timeline_section.header.sizeHint().expandedTo(
                self.timeline.timeline_section.header.minimumSize()).height()
            pane.setMaximumHeight(height)
        self.workspace_splitter.handle(1).setEnabled(expanded)
        self.workspace_splitter.setSizes([max(0, total - height), height])

    def _build_ui(self) -> None:
        self.setWindowTitle("5graft")
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(7)

        top = QHBoxLayout()
        outer.addLayout(top)
        self.projects_button = MenuButton("Projects")
        self.projects_button.setAccessibleName("Projects menu")
        projects_menu = QMenu(self.projects_button)
        projects_menu.setToolTipsVisible(True)
        projects_menu.addAction("New Project", self.new_project)
        self.project_open_action = projects_menu.addAction(ACTION_LABELS["open"], self.open_project_dialog)
        self.project_save_action = projects_menu.addAction(ACTION_LABELS["save"], self.save_project)
        projects_menu.addAction("Save As", self.save_project_as)
        projects_menu.addSeparator()
        projects_menu.addAction("Open GitHub", self.open_github)
        projects_menu.addAction("Open error logs", self.open_error_logs)
        projects_menu.addAction("Check for updates", lambda: self.updates.check(manual=True))
        projects_menu.addSeparator()
        projects_menu.addAction("Browse local files", self.browse_local_files).setToolTip(
            "Open the folder holding your 5graft settings, error logs, and added fonts")
        self.uninstall_action = projects_menu.addAction("Uninstall 5graft…", self.uninstall_app)
        self.uninstall_action.setToolTip("Remove 5graft, its shortcuts, settings, logs, and added fonts; "
                                         "projects are kept")
        # Only copies installed by 5graft-win-Setup.exe have an uninstaller.
        self.uninstall_action.setVisible(self.install_root is not None)
        projects_menu.addSeparator()
        projects_menu.addAction(f"5graft v{__version__}").setEnabled(False)
        self.projects_button.setMenu(projects_menu)
        top.addWidget(self.projects_button)
        self.export_button = MenuButton("Export")
        self.export_button.setAccessibleName("Export menu")
        export_menu = QMenu(self.export_button)
        for format in ANIMATION_FORMATS:
            export_menu.addAction(format).triggered.connect(lambda _=False, f=format: self.media.export(f))
        self.export_button.setMenu(export_menu)
        top.addWidget(self.export_button)
        top.addSpacing(8)
        self.history_controls = QWidget()
        history_layout = QHBoxLayout(self.history_controls)
        history_layout.setContentsMargins(0, 0, 0, 0)
        history_layout.setSpacing(0)
        for name, label, handler in (("undo", "Undo", self.undo), ("redo", "Redo", self.redo)):
            button = QToolButton()
            button.setObjectName(name)
            button.setText(label)
            button.setAccessibleName(label)
            button.setFixedSize(48, 26)
            button.clicked.connect(handler)
            history_layout.addWidget(button)
            setattr(self, f"{name}_button", button)
        top.addWidget(self.history_controls, alignment=Qt.AlignmentFlag.AlignVCenter)
        top.addStretch()

        self.save_reminder_button = QPushButton()
        self.save_reminder_button.setFlat(True)
        self.save_reminder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_reminder_button.clicked.connect(self.save_project)
        top.addWidget(self.save_reminder_button, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.zoom_controls = QWidget()
        zoom_stack = QVBoxLayout(self.zoom_controls)
        zoom_stack.setContentsMargins(0, 0, 0, 0)
        zoom_stack.setSpacing(2)
        zoom_buttons = QHBoxLayout()
        zoom_buttons.setContentsMargins(0, 0, 0, 0)
        zoom_buttons.setSpacing(0)
        zoom_stack.addLayout(zoom_buttons)
        self.canvas_checker_button = self._make_checker_button("canvas")
        zoom_buttons.addWidget(self.canvas_checker_button)
        zoom_buttons.addSpacing(6)
        for attribute, object_name, text, name, handler in (
            ("zoom_out_button", "zoomOut", "-", "Zoom out", self._zoom_out),
            ("fit_button", "zoomFit", "Fit", "Fit canvas to window", self._fit),
            ("zoom_in_button", "zoomIn", "+", "Zoom in", self._zoom_in),
        ):
            button = QToolButton()
            button.setObjectName(object_name)
            button.setText(text)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setFixedSize(ZOOM_BUTTON_SIZE, ZOOM_BUTTON_SIZE)
            button.clicked.connect(handler)
            zoom_buttons.addWidget(button)
            setattr(self, attribute, button)
        self.zoom_label = QLabel()
        self.zoom_label.setAccessibleName("Current zoom")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zoom_stack.addWidget(self.zoom_label)

        self.settings_button = QToolButton()
        self.settings_button.setText("S")
        self.settings_button.setAccessibleName("Settings")
        self.settings_button.setToolTip("Settings")
        self.settings_button.setFixedSize(42, 42)
        self.settings_button.clicked.connect(self.open_settings)
        top.addWidget(self.settings_button, alignment=Qt.AlignmentFlag.AlignTop)

        self.workspace_splitter = QSplitter(Qt.Orientation.Vertical)
        self.workspace_splitter.setHandleWidth(8)
        self.workspace_splitter.setChildrenCollapsible(False)
        outer.addWidget(self.workspace_splitter, 1)
        self.stage_editor_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.stage_editor_splitter.setHandleWidth(8)
        self.stage_editor_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.addWidget(self.stage_editor_splitter)
        self.stage_panel = QWidget()
        stage_layout = QVBoxLayout(self.stage_panel)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        self.timeline._build_stage_timeline(stage_layout)
        self.stage_dimensions = QLabel()
        self.stage_dimensions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.resize_button = self._add_resize_header(
            stage_layout, self.stage_dimensions, "Resize project stage", self.resize_sprite_stage)
        self.preview = StagePreviewWidget()
        # Leave room to enlarge the timeline while the sprite cards are open.
        self.preview.setMinimumHeight(120)
        self.preview.pick_sprite = self._pick_stage_sprite
        self.preview.move_preview.connect(self._preview_stage_move)
        self.preview.move_finished.connect(self._finish_stage_move)
        self.stage_zoom_controls = QWidget()
        stage_zoom_layout = QVBoxLayout(self.stage_zoom_controls)
        stage_zoom_layout.setContentsMargins(0, 0, 0, 0)
        stage_zoom_layout.setSpacing(2)
        stage_buttons = QHBoxLayout()
        stage_buttons.setSpacing(0)
        stage_zoom_layout.addLayout(stage_buttons)
        self.stage_checker_button = self._make_checker_button("stage")
        stage_buttons.addWidget(self.stage_checker_button)
        stage_buttons.addSpacing(6)
        for attribute, object_name, text, name, handler in (
            ("stage_zoom_out_button", "zoomOut", "-", "Zoom out stage", lambda: self.preview.zoom_out()),
            ("stage_fit_button", "zoomFit", "Fit", "Fit stage to window", self.preview.fit_to_window),
            ("stage_zoom_in_button", "zoomIn", "+", "Zoom in stage", lambda: self.preview.zoom_in()),
        ):
            button = QToolButton()
            button.setObjectName(object_name)
            button.setText(text)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setFixedSize(ZOOM_BUTTON_SIZE, ZOOM_BUTTON_SIZE)
            button.clicked.connect(handler)
            stage_buttons.addWidget(button)
            setattr(self, attribute, button)
        self.stage_zoom_label = QLabel()
        self.stage_zoom_label.setAccessibleName("Current stage zoom")
        self.stage_zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        stage_zoom_layout.addWidget(self.stage_zoom_label)
        self.preview.zoom_changed.connect(lambda zoom: self.stage_zoom_label.setText(f"{round(zoom * 100)}%"))
        self._attach_zoom_controls(self.preview, self.stage_zoom_controls)
        self.stage_sprites_splitter = QSplitter(Qt.Orientation.Vertical)
        self.stage_sprites_splitter.setAccessibleName("Stage and sprite browser divider")
        self.stage_sprites_splitter.setHandleWidth(8)
        self.stage_sprites_splitter.setChildrenCollapsible(False)
        self.stage_sprites_splitter.addWidget(self.preview)
        stage_layout.addWidget(self.stage_sprites_splitter, 1)
        self.sprites_panel = QWidget()
        self.sprites_panel.setAccessibleName("Sprites")
        self.sprites_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        sprites_layout = QVBoxLayout(self.sprites_panel)
        sprites_layout.setContentsMargins(0, 0, 0, 0)
        sprites_layout.setSpacing(5)
        self.stage_sprites_splitter.addWidget(self.sprites_panel)
        self.sprite_search = QLineEdit()
        self.sprite_search.setPlaceholderText("Search sprites…")
        self.sprite_search.setAccessibleName("Search sprites")
        self.sprite_search.setClearButtonEnabled(True)
        sprite_commands = QHBoxLayout()
        sprite_commands.addWidget(self.sprite_search, 1)
        self.add_sprite_button = MenuButton("Add sprite")
        self.add_sprite_button.setAccessibleName("Add sprite")
        self.add_sprite_button.setFixedWidth(100)
        add_menu = QMenu(self.add_sprite_button)
        add_menu.addAction("Blank sprite").triggered.connect(self.add_sprite_track)
        for format in ANIMATION_FORMATS:
            add_menu.addAction(format).triggered.connect(lambda _=False, f=format: self.media.import_animation(f))
        self.add_sprite_button.setMenu(add_menu)
        sprite_commands.addWidget(self.add_sprite_button)
        sprites_layout.addLayout(sprite_commands)
        self.sprite_browser = SpriteBrowser()
        self.sprite_search.textChanged.connect(self.sprite_browser.set_search)
        self.sprite_browser.sprite_selected.connect(self._select_sprite)
        self.sprite_browser.sprite_menu_requested.connect(self._show_sprite_menu)
        sprites_layout.addWidget(self.sprite_browser)
        self.stage_sprites_splitter.setStretchFactor(0, 1)
        self.stage_sprites_splitter.setStretchFactor(1, 0)
        self.stage_sprites_splitter.setSizes([400, 160])
        self.stage_sprites_splitter.handle(1).setAccessibleName("Resize stage and sprite browser")
        self.stage_sprites_splitter.handle(1).setToolTip("Drag to resize the stage and sprite browser")
        self.stage_sprites_splitter.handle(1).setCursor(Qt.CursorShape.SplitVCursor)
        self.stage_editor_splitter.addWidget(self.stage_panel)
        rail_panel = QWidget()
        rail = QVBoxLayout(rail_panel)
        rail.setContentsMargins(4, 6, 4, 6)
        rail.setSpacing(6)
        rail_scroll = QScrollArea()
        rail_scroll.setWidgetResizable(True)
        rail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rail_scroll.setFixedWidth(160)
        rail_scroll.setAccessibleName("Tools and sprite controls")
        rail_scroll.setWidget(rail_panel)
        self.controls_tray = rail_scroll
        self.color_button = QPushButton()
        self.color_button.setAccessibleName("Current drawing color; click to change")
        self.color_button.clicked.connect(self.choose_color)
        self.color_button.setFixedWidth(72)
        color_row = QWidget()
        color_controls = QHBoxLayout(color_row)
        color_controls.setContentsMargins(0, 0, 0, 0)
        color_controls.setSpacing(6)
        color_height = self.color_button.sizeHint().height()
        self.color_button.setFixedHeight(color_height)
        color_controls.addWidget(self.color_button)
        rail.addWidget(color_row, alignment=Qt.AlignmentFlag.AlignHCenter)
        rail.addSpacing(14)
        self.stroke_size_spin = QSpinBox()
        self.stroke_size_spin.setRange(1, 32)
        self.stroke_size_spin.setValue(1)
        self.stroke_size_spin.setFixedWidth(48)
        # Windows 11 places spin buttons side by side; Fusion keeps them stacked.
        stroke_style = QStyleFactory.create("Fusion")
        stroke_style.setParent(self.stroke_size_spin)
        self.stroke_size_spin.setStyle(stroke_style)
        self.stroke_size_spin.setAccessibleName("Stroke size in pixels")
        stroke_row = QWidget()
        stroke_row.setFixedWidth(106)
        stroke_controls = QHBoxLayout(stroke_row)
        stroke_controls.setContentsMargins(0, 0, 0, 0)
        stroke_controls.setSpacing(6)
        stroke_controls.addWidget(self.stroke_size_spin)
        self.stroke_size_slider = QSlider(Qt.Orientation.Horizontal)
        self.stroke_size_slider.setRange(1, 32)
        self.stroke_size_slider.setValue(1)
        self.stroke_size_slider.setAccessibleName("Stroke size in pixels")
        self.stroke_size_slider.setToolTip("Stroke size (1–32 pixels)")
        stroke_controls.addWidget(self.stroke_size_slider)
        rail.addWidget(stroke_row, alignment=Qt.AlignmentFlag.AlignHCenter)
        rail.addSpacing(14)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_buttons: dict[str, QToolButton] = {}
        tool_grid_widget = QWidget()
        tool_grid_widget.setFixedWidth(104)
        tool_grid = QGridLayout(tool_grid_widget)
        tool_grid.setContentsMargins(0, 0, 0, 0)
        tool_grid.setHorizontalSpacing(12)
        tool_grid.setVerticalSpacing(6)
        grid_index = 0
        for tool in TOOLS:
            info = TOOL_INFO[tool]
            button = QToolButton()
            button.setText(info.symbol)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setToolTip(info.label)
            button.setAccessibleName(info.label)
            button.setCheckable(True)
            button.setFixedSize(46, 38)
            button.clicked.connect(lambda checked=False, selected=tool: self.select_tool(selected))
            self.tool_group.addButton(button)
            self.tool_buttons[tool] = button
            if tool == "eyedropper":
                button.setFixedSize(28, color_height)
                color_controls.addWidget(button)
            else:
                tool_grid.addWidget(button, grid_index // 2, grid_index % 2)
                grid_index += 1
        rail.addWidget(tool_grid_widget, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.tool_buttons["brush"].setChecked(True)
        rail.addSpacing(12)
        selection_layout = QVBoxLayout()
        rail.addLayout(selection_layout)
        selection_controls = QHBoxLayout()
        selection_controls.setSpacing(3)
        selection_controls.addStretch()
        for attribute, label, description, callback in (
            ("copy_selection_button", "Copy", "Copy selection", self.copy_selection),
            ("paste_selection_button", "Paste", "Paste selection", self.paste_selection),
            ("delete_selection_button", "Delete", "Delete selection", self.delete_selection),
        ):
            button = QPushButton(label)
            button.setAccessibleName(description)
            button.setToolTip(description)
            button.clicked.connect(callback)
            button.setFixedWidth(42)
            setattr(self, attribute, button)
            selection_controls.addWidget(button)
        selection_controls.addStretch()
        selection_layout.addLayout(selection_controls)
        selection_edits = QHBoxLayout()
        selection_edits.setSpacing(3)
        selection_edits.addStretch()
        for attribute, label, description, callback in (
            ("flip_horizontal_button", "Flip H", "Flip selection horizontally", self.flip_selection_horizontal),
            ("flip_vertical_button", "Flip V", "Flip selection vertically", self.flip_selection_vertical),
        ):
            button = QPushButton(label)
            button.setAccessibleName(description)
            button.setToolTip(description)
            button.clicked.connect(callback)
            button.setFixedWidth(48)
            setattr(self, attribute, button)
            selection_edits.addWidget(button)
        selection_edits.addStretch()
        selection_layout.addLayout(selection_edits)
        alignment_layout = self._add_section(rail, "image_align", "Align image").content_layout
        self.image_alignment_layout = QGridLayout()
        self.image_alignment_layout.setSpacing(3)
        alignment_layout.addLayout(self.image_alignment_layout)
        self.image_alignment_buttons: dict[tuple[str, str], QPushButton] = {}
        alignments = (
            ("top", "left"), ("top", "center"), ("top", "right"),
            ("center", "left"), ("center", "center"), ("center", "right"),
            ("bottom", "left"), ("bottom", "center"), ("bottom", "right"),
        )
        for index, (vertical, horizontal) in enumerate(alignments):
            label = ("TL", "Top", "TR", "Left", "Center", "Right", "BL", "Bottom", "BR")[index]
            button = QPushButton(label)
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setFixedHeight(self.flip_horizontal_button.sizeHint().height())
            button.clicked.connect(
                lambda checked=False, h=horizontal, v=vertical: self.align_image(h, v))
            self.image_alignment_layout.addWidget(button, index // 3, index % 3)
            self.image_alignment_buttons[(vertical, horizontal)] = button
        for column in range(3):
            self.image_alignment_layout.setColumnStretch(column, 1)
        self.center_image_button = self.image_alignment_buttons[("center", "center")]
        self.canvas = CanvasWidget(self.document)
        self._attach_zoom_controls(self.canvas, self.zoom_controls)
        self.canvas.set_color(self.active_color)
        self.stroke_size_spin.valueChanged.connect(self._set_stroke_size)
        self.stroke_size_slider.valueChanged.connect(self.stroke_size_spin.setValue)
        self.canvas.grid_enabled = self.settings.grid_enabled
        self.canvas.rotation_snap_enabled = self.settings.rotation_snap_enabled
        self.canvas.rotation_snap_range = self.settings.rotation_snap_range
        self.canvas.rotation_handle_placement = self.settings.rotation_handle_placement
        self.canvas.edited.connect(self._canvas_edited)
        self.canvas.previous_costume.connect(self._previous_costume_changed)
        self.canvas.will_edit.connect(self._before_canvas_edit)
        self.canvas.color_picked.connect(self._picked_color)
        self.canvas.text_requested.connect(self.add_text)
        self.canvas.zoom_changed.connect(self._update_zoom_label)
        self.canvas.selection_changed.connect(self._refresh_selection_actions)
        self.canvas.operation_rejected.connect(lambda message: self.statusBar().showMessage(message, 3500))
        self.canvas_panel = QWidget()
        canvas_layout = QVBoxLayout(self.canvas_panel)
        canvas_layout.setContentsMargins(0, 0, 0, 0)
        self.dimensions = QLabel()
        self.dimensions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dimensions.setAccessibleName("Selected sprite dimensions")
        self.canvas_resize_button = self._add_resize_header(
            canvas_layout, self.dimensions, "Resize selected sprite canvas", self.resize_sprite_canvas)
        canvas_layout.addWidget(self.canvas, 1)
        self._build_onion_section(rail)
        rail.addStretch()
        self.costume_browser = CostumeBrowser()
        self.costume_browser.costume_selected.connect(self._select_costume)
        self.costume_browser.costume_moved.connect(self._move_preview_costume)
        self.costume_browser.drag_started.connect(self.stop_playback)
        self.costume_browser.costume_menu_requested.connect(
            lambda tid, fid, tick, position: self._show_costume_menu(
                self.costume_browser.viewport(), tid, fid, tick, position))
        self.costume_browser_panel = QWidget()
        self.costume_browser_panel.setFixedWidth(140)
        costume_browser_layout = QVBoxLayout(self.costume_browser_panel)
        costume_browser_layout.setContentsMargins(0, 0, 0, 0)
        costume_browser_layout.addWidget(self.costume_browser, 1)
        self.add_preview_costume_button = QPushButton("New costume")
        self.add_preview_costume_button.setAccessibleName("Append costume to selected sprite")
        self.add_preview_costume_button.setToolTip("Append a blank costume to the selected sprite")
        self.add_preview_costume_button.clicked.connect(lambda: self.add_costume(at_end=True))
        costume_browser_layout.addWidget(self.add_preview_costume_button)
        self.import_costume_button = QPushButton(IMPORT_COSTUMES)
        self.import_costume_button.setAccessibleName("Import images as costumes into selected sprite")
        self.import_costume_button.setToolTip("Import images as costumes after the selected costume; SVGs become pixels")
        self.import_costume_button.clicked.connect(self.media.import_costumes)
        costume_browser_layout.addWidget(self.import_costume_button)
        self.editor_panel = QWidget()
        editor_layout = QHBoxLayout(self.editor_panel)
        editor_layout.setSpacing(6)
        editor_layout.addWidget(self.costume_browser_panel)
        editor_layout.addWidget(self.controls_tray)
        editor_layout.addWidget(self.canvas_panel, 1)
        self.editor_tabs = QTabWidget()
        self.editor_tabs.setObjectName("editorTabs")
        self.editor_tabs.setAccessibleName("Editor mode")
        self.editor_tabs.tabBar().setAccessibleName("Code, Costumes, Sound, and Variables")
        self.code_panel = CodeEditor(self)
        self.editor_tabs.addTab(self.code_panel, "Code")
        self.editor_tabs.addTab(self.editor_panel, "Costumes")
        from .sound_ui import SoundsPanel
        self.sounds_panel = SoundsPanel(self)
        self.editor_tabs.addTab(self.sounds_panel, "Sound")
        from .variables_ui import VariablesPanel
        self.variables_panel = VariablesPanel(self)
        self.editor_tabs.addTab(self.variables_panel, "Variables")
        self.editor_tabs.currentChanged.connect(lambda: self.sounds_panel.stop_preview())
        self.editor_tabs.setCurrentWidget(self.code_panel)
        self.editor_tabs.setStyleSheet("""
            QTabWidget#editorTabs::pane {
                border: 1px solid palette(mid);
                background: palette(window);
                top: -1px;
            }
            QTabWidget#editorTabs > QTabBar::tab {
                background: palette(button);
                color: palette(button-text);
                border: 1px solid palette(mid);
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
                padding: 9px 24px;
                margin-top: 4px;
            }
            QTabWidget#editorTabs > QTabBar::tab:selected {
                background: palette(window);
                color: palette(highlight);
                border-bottom-color: palette(window);
                margin-top: 0;
                padding-top: 13px;
            }
            QTabWidget#editorTabs > QTabBar::tab:focus {
                border-top-color: palette(highlight);
            }
        """)
        self.stage_editor_splitter.addWidget(self.editor_tabs)
        self.stage_editor_splitter.setStretchFactor(0, 1)
        self.stage_editor_splitter.setStretchFactor(1, 1)
        self.stage_editor_splitter.setSizes([380, 840])
        self.stage_editor_splitter.handle(1).setToolTip("Drag to resize the stage and canvas editor")
        timeline_widget = QWidget()
        timeline_layout = QVBoxLayout(timeline_widget)
        timeline_layout.setContentsMargins(0, 0, 0, 0)
        self.timeline._build_timeline(timeline_layout)
        self.workspace_splitter.addWidget(timeline_widget)
        self.workspace_splitter.setStretchFactor(0, 1)
        self.workspace_splitter.setStretchFactor(1, 0)
        self.workspace_splitter.handle(1).setToolTip("Drag to resize the multitrack timeline")
        self._expanded_timeline_height = None
        if not self.timeline.timeline_section.is_expanded():
            self._set_timeline_expanded(False)

    @staticmethod
    def _attach_zoom_controls(view: QWidget, controls: QWidget) -> None:
        overlay = QVBoxLayout(view)
        overlay.setContentsMargins(8, 8, 8, 8)
        overlay.addStretch()
        controls.setAutoFillBackground(True)
        overlay.addWidget(controls, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)

    def _make_checker_button(self, target: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("checkerToggle")
        button.setText("C")
        button.setCheckable(True)
        button.setFixedSize(ZOOM_BUTTON_SIZE, ZOOM_BUTTON_SIZE)
        button.setAccessibleName(f"Dark checkerboard for {target}")
        button.setToolTip(f"Toggle light/dark {target} checkerboard (independent of app theme)")
        button.toggled.connect(lambda dark: self._set_checker_dark(target, dark))
        return button

    def _set_checker_dark(self, target: str, dark: bool) -> None:
        setattr(self.settings, f"{target}_checker_dark", dark)
        view = self.canvas if target == "canvas" else self.preview
        view.set_checker_dark(dark)
        self._refresh_checker_icon(getattr(self, f"{target}_checker_button"))
        self._save_settings_quietly()

    def _refresh_checker_icon(self, button: QToolButton) -> None:
        color = (contrast_text(color_from_hex(self.theme.secondary)) if button.isChecked()
                 else color_from_hex(self.theme.accent))
        self._set_accent_button_icon(button, "Crescent.png", color, 16)

    def _build_onion_section(self, rail: QVBoxLayout) -> None:
        layout = self._add_section(rail, "onion_skins", "Onion skins").content_layout
        self.onion_enabled = QCheckBox("Show onion skins")
        self.onion_enabled.setAccessibleName("Enable onion skin")
        self.onion_enabled.setChecked(self.settings.onion_enabled)
        self.onion_enabled.toggled.connect(self._onion_enabled_changed)
        layout.addWidget(self.onion_enabled)

        grid = QGridLayout()
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(3)
        self.sprite_previous = QSpinBox()
        self.sprite_next = QSpinBox()
        self.sprite_past_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sprite_future_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sprite_past_tint = QComboBox()
        self.sprite_future_tint = QComboBox()
        for column, (side, count, opacity, tint) in enumerate((
                ("Before", self.sprite_previous, self.sprite_past_opacity, self.sprite_past_tint),
                ("After", self.sprite_next, self.sprite_future_opacity, self.sprite_future_tint))):
            grid.addWidget(QLabel(side), 0, column)
            count.setRange(0, 4)
            count.setValue(1)
            count.setAccessibleName(f"{side} costume neighbor count")
            count.setToolTip("Adjacent costumes in browser order, independent of playback")
            count.valueChanged.connect(self._update_onion_documents)
            grid.addWidget(count, 1, column)
            grid.addWidget(QLabel("Opacity"), 2, column)
            opacity.setRange(5, 90)
            opacity.setValue(30)
            opacity.setAccessibleName(f"{side} opacity")
            opacity.valueChanged.connect(self._update_onion_documents)
            grid.addWidget(opacity, 3, column)
            grid.addWidget(QLabel("Tint"), 4, column)
            tint.addItems(["Original", "Blue", "Red", "Green"])
            tint.setAccessibleName(f"{side} tint")
            tint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            tint.currentTextChanged.connect(self._update_onion_documents)
            grid.addWidget(tint, 5, column)
            grid.setColumnStretch(column, 1)
        layout.addLayout(grid)
        self.onion_reset_button = QPushButton("Restore defaults")
        self.onion_reset_button.setAccessibleName("Restore onion skin defaults")
        self.onion_reset_button.clicked.connect(self._reset_onion_skins)
        layout.addWidget(self.onion_reset_button)

    def _reset_onion_skins(self):
        controls = (self.onion_enabled, self.sprite_previous, self.sprite_next,
                    self.sprite_past_opacity, self.sprite_future_opacity,
                    self.sprite_past_tint, self.sprite_future_tint)
        blockers = [QSignalBlocker(control) for control in controls]
        self.onion_enabled.setChecked(AppSettings().onion_enabled)
        for control in (self.sprite_previous, self.sprite_next):
            control.setValue(1)
        for control in (self.sprite_past_opacity, self.sprite_future_opacity):
            control.setValue(30)
        for control in (self.sprite_past_tint, self.sprite_future_tint):
            control.setCurrentText("Original")
        del blockers
        self._onion_enabled_changed(self.onion_enabled.isChecked())


    def _previous_costume_changed(self, active: bool) -> None:
        # The canvas also reports "released" whenever it loses focus.
        if active == self._showing_previous_costume:
            return
        self._showing_previous_costume = active
        self._refresh_stage_preview()
        self.canvas.update()


    def delete_costume(self) -> None:
        sprite = self.project.active_track.sprite
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            sprite.delete_costume(sprite.active_costume_id)
        except ValueError as error:
            show_error(self, "Costume", "deleted", error)
            return
        self._costume_list_changed()

    def move_costume(self, offset: int) -> None:
        sprite = self.project.active_track.sprite
        self.stop_playback()
        self.canvas.commit_floating()
        if sprite.move_costume(sprite.active_costume_id, offset):
            self._costume_list_changed()

    def _move_preview_costume(self, track_id: str, costume_id: str, index: int) -> None:
        track = self.project.active_track
        if track.id != track_id:
            self.costume_browser.refresh(track)
            return
        sprite = track.sprite
        self.stop_playback()
        self.canvas.commit_floating()
        if sprite.move_costume(costume_id, index - sprite.costume_index(costume_id)):
            sprite.active_costume_id = costume_id
            self._costume_list_changed()


    def _progress_callback(self, title: str, maximum: int):
        self.stop_playback()
        self.sounds_panel.stop_preview()
        dialog = LoadingDialog(self, title, maximum=maximum, cancellable=True)
        dialog.show()
        dialog.repaint()

        def update(value: int, total: int) -> bool:
            dialog.setMaximum(maximum if maximum >= total else total)
            dialog.setValue(value)
            QApplication.processEvents()
            return not dialog.wasCanceled()

        return dialog, update


    def _choose_export_path(self, title: str, suffix: str, *, name: str | None = None) -> Path | None:
        sprite = self.project.active_track.sprite
        path, _ = QFileDialog.getSaveFileName(self, title,
                                              str(Path(self.last_folder) / f"{name or sprite.name}{suffix}"),
                                              f"{suffix.upper()} files (*{suffix})")
        if not path:
            return None
        destination = Path(path)
        if destination.suffix.lower() != suffix:
            destination = destination.with_name(destination.name + suffix)
        if destination.exists() and QMessageBox.question(
            self, "Replace file?", f"Replace {destination.name}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return None
        return destination

    def export_costume_png(self, *, track_id=None, costume_id=None) -> bool:
        sprite = (self._visual_track(track_id) if track_id is not None else self.project.active_track).sprite
        costume = sprite.costumes[sprite.costume_index(costume_id)] if costume_id is not None else sprite.active_costume
        destination = self._choose_export_path("Export costume PNG", ".png", name=costume.name)
        if destination is None:
            return False
        if costume.drawing is self.document:
            self.canvas.commit_floating()
        try:
            run_loading(self, "Exporting costume…", lambda: save_png(destination, costume.drawing))
        except (PngError, OSError) as error:
            show_error(self, "Costume", "exported", error)
            return False
        self.last_folder = str(destination.parent)
        return True

    def _update_onion_documents(self) -> None:
        sprite = self.project.active_track.sprite
        previous: list[PixelDocument] = []
        future: list[PixelDocument] = []
        if self.onion_enabled.isChecked():
            index = sprite.costume_index(sprite.active_costume_id)
            for distance in range(1, self.sprite_previous.value() + 1):
                if index - distance >= 0:
                    previous.append(sprite.costumes[index - distance].drawing)
            for distance in range(1, self.sprite_next.value() + 1):
                if index + distance < sprite.costume_count:
                    future.append(sprite.costumes[index + distance].drawing)
        self.canvas.set_onion_documents(previous, self.sprite_past_opacity.value() / 100,
                                        future, "top left", self.sprite_future_opacity.value() / 100,
                                        self._onion_tint(self.sprite_past_tint.currentText()),
                                        self._onion_tint(self.sprite_future_tint.currentText()))

    @staticmethod
    def _onion_tint(name: str) -> QColor | None:
        return {"Blue": QColor("#5799FF"), "Red": QColor("#FF6868"),
                "Green": QColor("#66D9A3")}.get(name)

    def _onion_enabled_changed(self, checked: bool) -> None:
        self.settings.onion_enabled = checked
        self._update_onion_documents()
        self._save_settings_quietly()

    def center_image(self) -> None:
        self.align_image("center", "center")

    def align_image(self, horizontal: str, vertical: str) -> None:
        self.stop_playback()
        self.canvas.clear_selection()
        if self.document.align_image(horizontal, vertical):
            self._canvas_edited()
            message = ("Current costume centered" if (horizontal, vertical) == ("center", "center")
                       else f"Current costume aligned {vertical} {horizontal}")
            self.statusBar().showMessage(message, 2500)
        else:
            position = "centered" if (horizontal, vertical) == ("center", "center") else f"aligned {vertical} {horizontal}"
            self.statusBar().showMessage(f"Current costume is empty or already {position}", 2500)

    def _bind_shortcuts(self) -> None:
        for shortcut in self._shortcuts:
            shortcut.setParent(None)
            shortcut.deleteLater()
        self._shortcuts.clear()
        handlers = {
            **{tool: (lambda selected=tool: self._tool_shortcut(selected)) for tool in DEFAULT_TOOL_SHORTCUTS},
            "undo": self.undo, "redo": self.redo, "open": self.open_project_dialog,
            "save": self.save_project, "zoom_in": self._zoom_in, "zoom_out": self._zoom_out,
            "copy_selection": self.copy_selection, "paste_selection": self.paste_selection,
        }
        for action, value in self.settings.shortcuts.items():
            if value and action in handlers:
                shortcut = QShortcut(QKeySequence(value), self)
                shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
                shortcut.activated.connect(handlers[action])
                self._shortcuts.append(shortcut)
        for tool, button in self.tool_buttons.items():
            sequence = self.settings.shortcuts.get(tool, "")
            button.setToolTip(TOOL_INFO[tool].label + (f" ({QKeySequence(sequence).toString(QKeySequence.SequenceFormat.NativeText)})" if sequence else ""))
        self.project_open_action.setToolTip(ACTION_LABELS["open"] + " " + self._shortcut_text("open"))
        self.project_save_action.setToolTip(ACTION_LABELS["save"] + " " + self._shortcut_text("save"))
        self.undo_button.setToolTip("Undo " + self._shortcut_text("undo"))
        self.redo_button.setToolTip("Redo " + self._shortcut_text("redo"))
        self.zoom_in_button.setToolTip("Zoom in " + self._shortcut_text("zoom_in"))
        self.zoom_out_button.setToolTip("Zoom out " + self._shortcut_text("zoom_out"))
        for button, action in ((self.copy_selection_button, "copy_selection"),
                               (self.paste_selection_button, "paste_selection")):
            button.setToolTip(button.accessibleName() + " " + self._shortcut_text(action))

    def _shortcut_text(self, action: str) -> str:
        return QKeySequence(self.settings.shortcuts.get(action, "")).toString(QKeySequence.SequenceFormat.NativeText)

    def _tool_shortcut(self, tool: str) -> None:
        if QApplication.focusWidget() is self.canvas:
            self.select_tool(tool)

    def select_tool(self, tool: str) -> None:
        self.canvas.set_tool(tool)
        self.tool_buttons[tool].setChecked(True)
        size_enabled = tool in ("brush", "eraser", "line", "outlined_rectangle", "outlined_ellipse")
        signals_were_blocked = self.stroke_size_spin.blockSignals(True)
        try:
            if size_enabled:
                self.stroke_size_spin.setSpecialValueText("")
                self.stroke_size_spin.setMinimum(1)
                self.stroke_size_spin.setValue(self.canvas.stroke_size)
            else:
                self.stroke_size_spin.setMinimum(0)
                self.stroke_size_spin.setSpecialValueText("X")
                self.stroke_size_spin.setValue(0)
        finally:
            self.stroke_size_spin.blockSignals(signals_were_blocked)
        self.stroke_size_spin.setEnabled(size_enabled)
        self.stroke_size_slider.setEnabled(size_enabled)
        self._style_tool_buttons()
        self.statusBar().showMessage(f"{TOOL_INFO[tool].label} selected", 2500)
        self.canvas.setFocus()

    def _set_stroke_size(self, size: int) -> None:
        self.canvas.stroke_size = size
        self.stroke_size_slider.setValue(size)
        self.canvas.update()

    def _style_tool_buttons(self) -> None:
        accent = css_color(self.theme.accent)
        for tool, button in self.tool_buttons.items():
            button.setStyleSheet(
                f"QToolButton {{ border: 2px solid {accent}; border-radius: 4px; font-weight: bold; }}"
                if button.isChecked() else ""
            )

    def _style_zoom_controls(self, surfaces: dict[str, QColor]) -> None:
        border, background, hover, pressed = (css_color(surfaces[name]) for name in
                                              ("border", "button", "hover", "pressed"))
        text = css_color(self.theme.colors["text"])
        self.zoom_controls.setStyleSheet(
            f"QToolButton {{ border: 1px solid {border}; border-radius: 0; "
            f"background: {background}; color: {text}; }}"
            f"QToolButton:hover {{ background: {hover}; }}"
            f"QToolButton:pressed {{ background: {pressed}; }}"
            "QToolButton#zoomOut { border-top-left-radius: 5px; border-bottom-left-radius: 5px; }"
            "QToolButton#zoomFit, QToolButton#zoomIn { border-left: 0; }"
            "QToolButton#zoomIn { border-top-right-radius: 5px; border-bottom-right-radius: 5px; }"
            "QToolButton#checkerToggle { border-radius: 5px; }"
            f"QToolButton#checkerToggle:checked {{ background: {css_color(self.theme.secondary)}; "
            f"color: {contrast_text(color_from_hex(self.theme.secondary)).name()}; }}"
        )
        self.stage_zoom_controls.setStyleSheet(self.zoom_controls.styleSheet())
        self.code_panel.zoom_controls.setStyleSheet(self.zoom_controls.styleSheet())
        self.history_controls.setStyleSheet(
            f"QToolButton {{ border: 1px solid {border}; border-radius: 0; "
            f"background: {background}; color: {text}; }}"
            f"QToolButton:hover {{ background: {hover}; }}"
            f"QToolButton:pressed {{ background: {pressed}; }}"
            f"QToolButton:disabled {{ color: {border}; }}"
            "QToolButton#undo { border-top-left-radius: 5px; border-bottom-left-radius: 5px; }"
            "QToolButton#redo { border-left: 0; border-top-right-radius: 5px; border-bottom-right-radius: 5px; }"
        )

    def _apply_appearance(self, *, font_changed: bool = False) -> None:
        self.theme = resolve_theme(self.settings, system_dark=system_is_dark())
        apply_palette(self.theme)
        dark = self.theme.dark
        save_font = QApplication.font()
        save_font.setBold(True)
        self.save_reminder_button.setFont(save_font)
        surfaces = self.theme.surfaces
        search_palette = QApplication.palette()
        placeholder = search_palette.color(QPalette.ColorRole.Text)
        placeholder.setAlpha(160)
        search_palette.setColor(QPalette.ColorRole.PlaceholderText, placeholder)
        self.sprite_search.setPalette(search_palette)
        # Resolve palette() entries again when the theme changes; Qt otherwise
        # retains the tab stylesheet's previous palette in its child widgets.
        self.editor_tabs.setPalette(QApplication.palette())
        self.editor_tabs.setStyleSheet(self.editor_tabs.styleSheet())
        self.code_panel.refresh_appearance(font_changed=font_changed)
        for target, view, button in (("canvas", self.canvas, self.canvas_checker_button),
                                     ("stage", self.preview, self.stage_checker_button)):
            checker_dark = getattr(self.settings, f"{target}_checker_dark")
            view.set_checker_dark(checker_dark)
            button.blockSignals(True)
            button.setChecked(checker_dark)
            button.blockSignals(False)
        for section in self.sections.values():
            section.set_accent(self.theme.accent, dark, surfaces,
                               custom=self.settings.appearance == "Custom")
        self._style_zoom_controls(surfaces)
        self._refresh_sprite_ui()
        self._refresh_asset_icons(dark)
        self.timeline._refresh_play_icons()
        self.sounds_panel.refresh_play_icon()
        self._style_tool_buttons()
        self._refresh_color_button()
        self.canvas.update()

    def _add_resize_header(self, layout, label, name, handler):
        header = QHBoxLayout()
        header.addStretch()
        header.addWidget(label)
        button = QToolButton()
        button.setText("R")
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.setFixedSize(26, 26)
        button.clicked.connect(handler)
        header.addWidget(button)
        header.addStretch()
        layout.addLayout(header)
        return button

    def _refresh_asset_icons(self, dark: bool) -> None:
        accent = color_from_hex(self.theme.accent)
        for button, label in ((self.undo_button, "Undo"), (self.redo_button, "Redo")):
            button.setIcon(QIcon())
            button.setText(label)
        for tool, button in self.tool_buttons.items():
            self._set_accent_button_icon(button, tool_icon(tool), accent, 16 if tool == "eyedropper" else 22)
        for name, button in (
            ("zoom_out", self.zoom_out_button), ("fit", self.fit_button),
            ("zoom_in", self.zoom_in_button),
            ("zoom_out", self.stage_zoom_out_button), ("fit", self.stage_fit_button),
            ("zoom_in", self.stage_zoom_in_button),
        ):
            self._set_accent_button_icon(button, CONTROL_ICONS[name], accent, 16)
        self._set_accent_button_icon(self.settings_button, CONTROL_ICONS["settings"], accent, 24)
        for button in (self.resize_button, self.canvas_resize_button):
            self._set_accent_button_icon(button, "Resize.png", accent, 16)
        for button in (self.canvas_checker_button, self.stage_checker_button):
            self._refresh_checker_icon(button)
        apply_window_icon(self, self.theme)

    @staticmethod
    def _set_accent_button_icon(button: QToolButton, filename: str, accent: QColor, size: int) -> None:
        pixmap = accent_asset_pixmap(filename, accent, size)
        if pixmap.isNull():
            button.setIcon(QIcon())
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            return
        button.setIcon(QIcon(pixmap))
        button.setIconSize(QSize(size, size))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

    def _system_appearance_changed(self, *_args) -> None:
        if self.settings.appearance == "System":
            self._apply_appearance()

    def _refresh_color_button(self) -> None:
        color = self.active_color
        text_color = contrast_text(QColor(*color[:3])).name()
        self.color_button.setText(color_to_hex(color))
        self.color_button.setStyleSheet(
            f"background-color: rgb({color[0]}, {color[1]}, {color[2]}); color: {text_color}; font-weight: bold;")
        self.color_button.setToolTip("Current drawing color " + color_to_hex(color))


    def _refresh_alignment_actions(self) -> None:
        target = "active costume"
        for (vertical, horizontal), button in self.image_alignment_buttons.items():
            name = ("center" if (vertical, horizontal) == ("center", "center")
                    else f"{vertical} {horizontal}")
            if name == "center":
                button.setAccessibleName(f"Center {target} on canvas")
            else:
                button.setAccessibleName(f"Align {target} {name} on canvas")
            button.setToolTip(f"Align the {target}'s visible pixels {name} on the canvas")

    def _refresh_selection_actions(self) -> None:
        self._refresh_save_reminder()
        selected = self.canvas.selection is not None
        self.copy_selection_button.setEnabled(selected)
        self.paste_selection_button.setEnabled(self.canvas._clipboard is not None)
        self.delete_selection_button.setEnabled(selected)
        self.flip_horizontal_button.setEnabled(selected)
        self.flip_vertical_button.setEnabled(selected)

    def _refresh_save_reminder(self) -> None:
        label = f"Save As {self.project.name}.5graft"
        self.save_reminder_button.setText(label)
        self.save_reminder_button.setAccessibleName(label)
        self.save_reminder_button.setVisible(self.project.dirty or self.canvas.has_floating_selection)

    def delete_selection(self) -> None:
        self.canvas.delete_selection()

    def flip_selection_horizontal(self) -> None:
        self.canvas.flip_selection(horizontal=True)

    def flip_selection_vertical(self) -> None:
        self.canvas.flip_selection(horizontal=False)

    def copy_selection(self) -> None:
        if self.canvas.copy_selection(costume_id=self.project.active_track.sprite.active_costume_id):
            self._refresh_selection_actions()
            self.statusBar().showMessage("Selection copied", 2500)

    def add_text(self, x: int, y: int) -> None:
        self.stop_playback()
        dialog = TextDialog(self.document.width, self.document.height, self.active_color,
                            getattr(self, "_text_size", 16), self,
                            font_name=getattr(self, "_text_font", "W95F.otf"))
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.block is None:
            return
        self._text_size = dialog.size_input.value()
        self._text_font = dialog.font_input.currentData()
        self.select_tool("select")
        self.canvas.place_floating(dialog.block, x, y)
        self.canvas.setFocus()
        self.statusBar().showMessage("Drag text to place; Enter confirms, Escape cancels", 5000)

    def paste_selection(self) -> None:
        if self.canvas._clipboard is not None and self.canvas.tool != "select":
            self.select_tool("select")
        if self.canvas.paste_selection(costume_id=self.project.active_track.sprite.active_costume_id):
            self.canvas.setFocus()
            self.statusBar().showMessage("Drag to place; Enter confirms, Escape cancels", 4500)
        else:
            self.statusBar().showMessage("Copied selection does not fit on this canvas", 3500)

    def _zoom_in(self) -> None:
        target = self.code_panel.view if self.editor_tabs.currentWidget() is self.code_panel else self.canvas
        target.zoom_in()

    def _zoom_out(self) -> None:
        target = self.code_panel.view if self.editor_tabs.currentWidget() is self.code_panel else self.canvas
        target.zoom_out()

    def _fit(self) -> None:
        target = self.code_panel.view if self.editor_tabs.currentWidget() is self.code_panel else self.canvas
        target.fit_to_window()

    def _update_zoom_label(self, zoom: float) -> None:
        self.zoom_label.setText(f"{round(zoom * 100)}%")

    def undo(self) -> None:
        if self.canvas.has_floating_selection:
            self.canvas.clear_selection(commit_floating=False)
            return
        self._restore_sprite_history(self._sprite_undo, self._sprite_redo)

    def redo(self) -> None:
        if self.canvas.has_floating_selection:
            return
        self._restore_sprite_history(self._sprite_redo, self._sprite_undo)


    def _record_color(self, color: RGBA) -> None:
        code = color_to_hex(color, always_alpha=True)
        self.settings.recent_colors = ([code] + [item for item in self.settings.recent_colors if item != code]
                                       [:RECENT_COLOR_LIMIT - 1])
        self._save_recent_colors()

    def _save_recent_colors(self) -> None:
        try:
            save_settings(self.settings)
        except OSError as error:
            self.statusBar().showMessage(f"Recent colors could not be saved: {error}", 5000)

    def _save_settings_quietly(self) -> None:
        try:
            save_settings(self.settings)
        except OSError as error:
            self.statusBar().showMessage(f"Settings could not be saved: {error}", 5000)

    def _picked_color(self, color: RGBA) -> None:
        self.active_color = color
        self.canvas.set_color(color)
        self._record_color(color)
        self._refresh_color_button()

    def choose_color(self) -> None:
        picker = ColorPicker(self.active_color, self.settings.recent_colors, self)
        result = picker.exec()
        recents_changed = picker.recent_colors != self.settings.recent_colors
        self.settings.recent_colors = picker.recent_colors
        if result == QDialog.DialogCode.Accepted:
            self._picked_color(picker.current)
        elif recents_changed:
            self._save_recent_colors()

    def _confirm_unsaved(self) -> bool:
        if not self.project.dirty and not self.canvas.has_floating_selection:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved edits")
        box.setText("Save your project changes before continuing?")
        save_button = box.addButton(ACTION_LABELS["save"], QMessageBox.ButtonRole.AcceptRole)
        discard_button = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(save_button)
        box.exec()
        if box.clickedButton() is save_button:
            return self.save_project()
        return box.clickedButton() is discard_button

    def new_project(self) -> None:
        if not self._confirm_unsaved():
            return
        project = Project.create(initially_saved=True)
        self.active_color = color_from_hex(self.theme.colors["primary"]).getRgb()
        self.canvas.set_color(self.active_color)
        with loading_screen(self, "Preparing project…"):
            self._replace_project(project, None)

    def open_project_dialog(self) -> None:
        if not self._confirm_unsaved():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, ACTION_LABELS["open"], str(_existing_folder(projects_folder())), "5graft projects (*.5graft)")
        if not path:
            return
        self.stop_playback()
        self.sounds_panel.stop_preview()
        try:
            project = run_loading(self, "Opening project…", lambda: load_project(path))
        except ProjectError as error:
            show_error(self, "Project", "opened", error)
            return
        with loading_screen(self, "Preparing project…"):
            self._replace_project(project, Path(path))


    def _choose_project_save_path(self) -> Path | None:
        # A new project goes in the projects folder; Save As keeps a copy beside the original.
        folder = self.project_path.parent if self.project_path is not None else _existing_folder(projects_folder())
        suggested = folder / f"{self.project.name}.5graft"
        path, _ = QFileDialog.getSaveFileName(
            self, ACTION_LABELS["save"], str(suggested), "5graft projects (*.5graft)")
        if not path:
            return None
        destination = Path(path)
        if destination.suffix.lower() != ".5graft":
            destination = destination.with_name(destination.name + ".5graft")
        if destination.exists() and destination != self.project_path:
            choice = QMessageBox.question(
                self, "Replace project?", f"Replace {destination.name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if choice != QMessageBox.StandardButton.Yes:
                return None
        return destination

    def save_project(self) -> bool:
        self.stop_playback()
        self.sounds_panel.stop_preview()
        self.canvas.commit_floating()
        if self.project_path is None:
            return self.save_project_as()
        try:
            run_loading(self, "Saving project…", lambda: save_project(self.project_path, self.project))
        except ProjectError as error:
            show_error(self, "Project", "saved", error)
            return False
        self._sprite_checkpoint = self._sprite_state()
        self._refresh()
        return True

    def save_project_as(self) -> bool:
        self.stop_playback()
        self.sounds_panel.stop_preview()
        self.canvas.commit_floating()
        destination = self._choose_project_save_path()
        if destination is None:
            return False
        try:
            run_loading(self, "Saving project…", lambda: save_project(destination, self.project))
        except ProjectError as error:
            show_error(self, "Project", "saved", error)
            return False
        self.project_path = destination
        self.last_folder = str(destination.parent)
        self._sprite_checkpoint = self._sprite_state()
        self._refresh()
        return True

    def open_error_logs(self) -> None:
        from .diagnostics import open_error_logs
        open_error_logs(self)

    def browse_local_files(self) -> None:
        from .diagnostics import open_folder
        try:
            user_font_folder().mkdir(parents=True, exist_ok=True)  # Show where added fonts go.
        except OSError:
            pass  # open_folder reports a folder that cannot be created.
        open_folder(self, data_directory(), "Local files")

    def uninstall_app(self) -> None:
        if self.install_root is None:
            return
        answer = QMessageBox.question(
            self, "Uninstall 5graft",
            "Uninstall 5graft from this computer?\n\nThis removes 5graft, its shortcuts, its settings and "
            "error logs, and the fonts you added. Your .5graft projects and other files are kept; any projects "
            f"saved inside 5graft's program folder are moved to Documents\\{RECOVERED_PROJECTS}.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        # Closing asks about unsaved changes first; closeEvent then starts the uninstaller.
        self._uninstall_on_close = True
        if not self.close():
            self._uninstall_on_close = False

    def open_github(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from .updates import REPOSITORY_URL

        if not QDesktopServices.openUrl(QUrl(REPOSITORY_URL)):
            show_error(self, "GitHub page", "opened", f"Open this address in your browser:\n{REPOSITORY_URL}")

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self, integration=self.desktop_integration)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            font_changed = (self.settings.font != dialog.draft.font or
                            self.settings.block_icons != dialog.draft.block_icons)
            self.settings = dialog.draft
            self.updates.settings_changed()
            self.code_panel.refresh_block_tray()
            from .app import apply_app_font
            apply_app_font(QApplication.instance(), self.settings.font)
            for key, section in self.sections.items():
                section.set_expanded(self.settings.section_expanded[key])
            self.canvas.grid_enabled = self.settings.grid_enabled
            self.canvas.rotation_snap_enabled = self.settings.rotation_snap_enabled
            self.canvas.rotation_snap_range = self.settings.rotation_snap_range
            self.canvas.rotation_handle_placement = self.settings.rotation_handle_placement
            self.onion_enabled.blockSignals(True)
            self.onion_enabled.setChecked(self.settings.onion_enabled)
            self.onion_enabled.blockSignals(False)
            self._bind_shortcuts()
            self._apply_appearance(font_changed=font_changed)
            self._refresh()


    def _sprite_state(self):
        return self.project.snapshot()


    def _edit_project(self, change, *, code_layout_only=False):
        """Finish pending canvas work, then commit one project edit or restore it."""
        self.stop_playback()
        self.canvas.commit_floating()
        checkpoint = self._sprite_state()
        active_track_id = self.project.active_visual_track_id
        try:
            change(self.project)
        except ValueError:
            self.project.restore(checkpoint)
            self._adopt_workspace_document(preserve_view=True)
            raise
        if self.document is not self.project.active_document:
            self.document = self.project.active_document
            self.canvas.set_document(self.document, preserve_view=active_track_id == self.project.active_visual_track_id)
        self._sprite_checkpoint = checkpoint
        self._sprite_edited(code_layout_only=code_layout_only)


    def _sprite_edited(self, *, code_layout_only=False):
        self.preview.cancel_drag()
        self._sprite_undo.append(self._sprite_checkpoint)
        self._sprite_undo = self._sprite_undo[-12:]
        self._sprite_redo.clear()
        self._play_tick = min(self._play_tick, self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        self._sprite_checkpoint = self._sprite_state()
        had_hover_tick = self._hover_tick is not None
        self._hover_tick = None
        if code_layout_only:
            # Workspace coordinates do not affect the stage or timeline.
            # Keep undo and save indicators current without rendering them.
            self._update_window_title()
            self._refresh_save_reminder()
            self.undo_button.setEnabled(bool(self._sprite_undo))
            self.redo_button.setEnabled(bool(self._sprite_redo))
            if had_hover_tick:
                self._refresh_stage_preview()
            self.code_panel.sync()
        else:
            self.audio.sync()
            self._refresh()


    def _canvas_edited(self):
        self._sprite_edited()


    def _before_canvas_edit(self):
        self.stop_playback()


    def _adopt_workspace_document(self, *, preserve_view=False):
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=preserve_view)
        self.canvas.set_display_provider(self._sprite_display)
        self._sprite_checkpoint = self._sprite_state()
        self.audio.sync()
        self._refresh()


    def _visible_timeline_tick(self, tick):
        """The end boundary displays the final interval without extending any row."""
        return min(tick, max(0, self.project.duration_ticks - 1))


    def _stage_preview_tick(self):
        drag = getattr(self, "_stage_drag", None)
        if drag is not None:
            return drag["tick"]
        tick = self._hover_tick if self._hover_tick is not None else self._play_tick
        if self._showing_previous_costume:
            tick = max(0, tick - 1)
        return self._visible_timeline_tick(tick)


    def _stage_display(self, width=None, height=None):
        tick = self._stage_preview_tick()
        project = self.project
        if width is not None and height is not None:
            # A resize preview shares read-only sprites without changing the project.
            project = copy(project)
            project.resize_stage(width, height)
        drag = getattr(self, "_stage_drag", None)
        overrides = {drag["track_id"]: drag["position"]} if drag is not None else None
        try:
            return project.composite(tick, position_overrides=overrides)
        except (RuntimeDiagnostic, EvaluationCancelled) as error:
            self.stop_playback()
            self.statusBar().showMessage(str(error))
            return PixelDocument(project.width, project.height)


    def _pick_stage_sprite(self, x, y):
        self.stop_playback()
        self.canvas.commit_floating()
        self._hover_tick = None
        self._showing_previous_costume = False
        tick = self._visible_timeline_tick(self._play_tick)
        try:
            evaluation = self.project.evaluator().evaluate(tick)
        except (RuntimeDiagnostic, EvaluationCancelled) as error:
            self.statusBar().showMessage(str(error))
            return False
        for track in reversed(self.project.layered_tracks(tick, _evaluation=evaluation)):
            costume = track.costume_at_tick(tick, self.project) if track.enabled else None
            if costume is None:
                continue
            sprite = track.sprite
            displayed = pixel_position(self.project.state_at(sprite, tick))
            local_x, local_y = x - displayed[0], y - displayed[1]
            if costume.drawing.in_bounds(local_x, local_y):
                self._select_costume(track.id, costume.id, self._play_tick)
                try:
                    clamp_translation(sprite, 0, 0)
                except ValueError as error:
                    self.statusBar().showMessage(str(error))
                    return False
                self._stage_drag = {"track_id": track.id, "origin": (sprite.x, sprite.y),
                                    "display_origin": displayed, "tick": tick, "delta": (0, 0),
                                    "position": displayed}
                return True
        self._refresh_stage_preview()
        return False


    def _preview_stage_move(self, dx, dy):
        drag = getattr(self, "_stage_drag", None)
        if drag is None:
            return
        sprite = self._visual_track(drag["track_id"]).sprite
        dx, dy = clamp_translation(sprite, dx, dy)
        drag["delta"] = (dx, dy)
        x, y = drag["display_origin"]
        drag["position"] = (x + dx, y + dy)
        self._refresh_stage_preview()


    def _finish_stage_move(self, commit):
        drag = getattr(self, "_stage_drag", None)
        self._stage_drag = None
        if drag is None:
            return
        if commit and drag["delta"] != (0, 0):
            sprite = self._visual_track(drag["track_id"]).sprite
            translate_path(sprite, *drag["delta"])
            self._sprite_edited()
        else:
            self._refresh()


    def _sprite_display(self):
        """Keep editing and temporal previews in the selected sprite's coordinates."""
        if self._hover_tick is None and not self._showing_previous_costume:
            return self.document
        tick = self._stage_preview_tick()
        track = self.project.active_track
        try:
            costume = track.costume_at_tick(tick, self.project)
            state = self.project.state_at(track.sprite, tick)
        except (RuntimeDiagnostic, EvaluationCancelled) as error:
            self.statusBar().showMessage(str(error))
            return PixelDocument(track.sprite.width, track.sprite.height)
        return render_graphics(costume.drawing, state) if costume is not None else PixelDocument(track.sprite.width, track.sprite.height)


    def _preview_hover_tick(self, tick):
        self._hover_tick = tick
        self.canvas.update()
        self._refresh_stage_preview()


    def _select_sprite(self, track_id):
        track = self._visual_track(track_id)
        self._select_costume(track_id, track.sprite.active_costume_id)


    def _select_costume(self, track_id, costume_id, tick=-1):
        self.stop_playback()
        self.canvas.commit_floating()
        same_sprite = track_id == self.project.active_visual_track_id
        self.project.select_visual_track(track_id, costume_id)
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=same_sprite)
        if tick >= 0:
            self.seek(tick)
        self._refresh()
        track = self.project.active_track
        self.statusBar().showMessage(
            f"Editing {track.name} / costume {track.sprite.costume_index(track.sprite.active_costume_id) + 1}", 4000)


    def _show_costume_menu(self, cell, track_id, costume_id, tick, position):
        menu = self._costume_menu(track_id, costume_id, tick)
        menu.exec(cell.mapToGlobal(position))
        menu.deleteLater()


    def _costume_menu(self, track_id, costume_id, tick):
        menu = QMenu(self)
        rename = menu.addAction("Rename costume")
        rename.triggered.connect(lambda: self._rename_costume(track_id, costume_id))
        duplicate = menu.addAction("Duplicate costume")
        delete = menu.addAction("Delete costume")
        track = next(track for track in self.project.visual_tracks if track.id == track_id)
        delete.setEnabled(track.sprite.costume_count > 1)
        duplicate.triggered.connect(
            lambda: self._apply_costume_menu_action(track_id, costume_id, tick, self.duplicate_costume))
        delete.triggered.connect(
            lambda: self._apply_costume_menu_action(track_id, costume_id, tick, self.delete_costume))
        export = menu.addAction("Export PNG")
        export.triggered.connect(lambda: self.export_costume_png(track_id=track_id, costume_id=costume_id))
        return menu


    def _rename_costume(self, track_id, costume_id):
        sprite = self._visual_track(track_id).sprite
        costume = sprite.costumes[sprite.costume_index(costume_id)]
        name, accepted = QInputDialog.getText(self, "Rename costume", "Name", text=costume.name)
        if accepted:
            try:
                if sprite.rename_costume(costume_id, name):
                    self._sprite_edited()
            except ValueError as error:
                show_error(self, "Costume", "renamed", error)


    def _apply_costume_menu_action(self, track_id, costume_id, tick, action):
        self._select_costume(track_id, costume_id, tick)
        action()


    def seek(self, tick):
        self.preview.cancel_drag()
        self.stop_playback()
        self._play_tick = min(max(0, tick), self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        self._hover_tick = None
        self.audio.seek()
        for lane in self.timeline._timeline_lanes:
            lane.update()
        self.timeline._position_playhead()
        self.timeline._update_time_label()
        self._refresh_stage_preview()
        self.canvas.update()


    def _visual_track(self, track_id):
        return next(track for track in self.project.visual_tracks if track.id == track_id)


    def _set_track_enabled(self, track_id, enabled):
        track = self.project.track(track_id)
        if track.enabled != enabled:
            self.project.set_enabled(track_id, enabled)
            self._sprite_edited()


    def _show_sprite_menu(self, track_id, position):
        menu = self._sprite_menu(track_id)
        menu.exec(self.sprite_browser.viewport().mapToGlobal(position))
        menu.deleteLater()


    def _sprite_menu(self, track_id):
        menu = QMenu(self)
        menu.addAction("Rename sprite").triggered.connect(lambda: self._rename_sprite(track_id))
        menu.addAction("Duplicate sprite").triggered.connect(lambda: self.duplicate_sprite(track_id=track_id))
        delete = menu.addAction("Delete sprite")
        delete.setEnabled(len(self.project.visual_tracks) > 1)
        delete.triggered.connect(lambda: self._remove_visual(track_id))
        for format in ANIMATION_FORMATS:
            menu.addAction(f"Export {format}").triggered.connect(
                lambda _=False, f=format: self.media.export(f, track_id))
        return menu


    def _rename_sprite(self, track_id):
        track = self._visual_track(track_id)
        name, accepted = QInputDialog.getText(self, "Rename sprite", "Sprite name:", text=track.name)
        if accepted:
            self._rename_track(track_id, name)


    def _rename_track(self, track_id, name):
        track = self.project.track(track_id)
        if name.strip() == track.name:
            return
        try:
            self.project.rename_track(track_id, name)
        except ValueError as error:
            show_error(self, "Sprite", "renamed", error)
            self._refresh_sprite_ui()
            return
        self._sprite_edited()


    def _step_track(self, track_id, direction):
        order = self.project.timeline_order
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            destination = 0 if direction > 0 else len(order) - 1
        else:
            destination = order.index(track_id) - direction
        destination = max(0, min(len(order) - 1, destination))
        if self.project.move_track(track_id, destination):
            self._sprite_edited()


    def _remove_visual(self, track_id):
        self.stop_playback()
        if len(self.project.visual_tracks) == 1:
            show_error(self, "Sprite", "deleted", "The final sprite cannot be deleted")
            return
        track = self._visual_track(track_id)
        if self.project.dirty and QMessageBox.question(
                self, "Delete sprite?", f"Delete {track.name} and its costumes? Unsaved work in this sprite will be lost.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.project.remove_visual_track(track_id)
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._sprite_edited()


    def duplicate_sprite(self, *, track_id=None):
        self.stop_playback()
        self.preview.cancel_drag()
        self.canvas.commit_floating()
        try:
            self.project.duplicate_sprite(self.project.active_visual_track_id if track_id is None else track_id)
        except ValueError as error:
            show_error(self, "Sprite", "duplicated", error)
            return
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._sprite_edited()


    def add_sprite_track(self):
        self.stop_playback()
        sprite = Sprite(new_id(), "Sprite", DEFAULT_SIZE, DEFAULT_SIZE)
        track = SpriteTrack(new_id(), "Sprite", sprite)
        try:
            self.project.add_visual_track(track)
        except ValueError as error:
            show_error(self, "Sprite", "added", error)
            return
        self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self._sprite_edited()


    def _costume_list_changed(self):
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=True)
        self._sprite_edited()


    def _check_new_costumes(self, count, sprite=None):
        sprite = sprite or self.project.active_track.sprite
        if self.project.rgba_bytes + count * sprite.width * sprite.height * 4 > MAX_PROJECT_RGBA_BYTES:
            raise ValueError(f"Project RGBA costumes would exceed {size_text(MAX_PROJECT_RGBA_BYTES)}")


    def add_costume(self, *, track_id=None, at_end=False):
        self.stop_playback()
        self.canvas.commit_floating()
        track = self.project.active_track if track_id is None else self._visual_track(track_id)
        try:
            self._check_new_costumes(1, track.sprite)
            track.sprite.add_costume(index=track.sprite.costume_count if at_end else None)
        except ValueError as error:
            show_error(self, "Costume", "added", error)
            return
        if track.id == self.project.active_visual_track_id:
            self._costume_list_changed()
        else:
            self._sprite_edited()


    def duplicate_costume(self):
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            self._check_new_costumes(1)
            self.project.active_track.sprite.add_costume(duplicate=True)
        except ValueError as error:
            show_error(self, "Costume", "duplicated", error)
            return
        self._costume_list_changed()


    def _update_window_title(self):
        track = self.project.active_track
        self.setWindowTitle(f"{'*' if self.project.dirty else ''}{self.project.name} · "
                            f"{track.name} / costume {track.sprite.costume_index(track.sprite.active_costume_id) + 1} - 5graft")


    def _refresh(self, *, preserve_view=False):
        self.variables_panel.refresh()
        self._play_tick = min(self._play_tick, self.project.duration_ticks)
        self.project.playhead_tick = self._play_tick
        self._update_window_title()
        self._refresh_save_reminder()
        self.dimensions.setText(f"Canvas {self.document.width} x {self.document.height}")
        self.dimensions.setToolTip(f"Selected sprite; project stage: {self.project.width} x {self.project.height}")
        self.undo_button.setEnabled(bool(self._sprite_undo))
        self.redo_button.setEnabled(bool(self._sprite_redo))
        self._update_zoom_label(self.canvas.zoom)
        self._refresh_color_button()
        self._refresh_stage_preview(preserve_view=preserve_view)
        self._refresh_sprite_ui()
        self._update_onion_documents()
        self.canvas.update()
        self._refresh_selection_actions()
        self._refresh_alignment_actions()


    def _refresh_stage_preview(self, *, preserve_view=False):
        self.stage_dimensions.setText(f"Stage {self.project.width} x {self.project.height}")
        self.preview.set_image(image_for(self._stage_display()), preserve_view=preserve_view)
        track = self.project.active_track
        sprite = track.sprite
        drag = getattr(self, "_stage_drag", None)
        try:
            position = drag["position"] if drag is not None else pixel_position(self.project.state_at(sprite, self._stage_preview_tick()))
        except (RuntimeDiagnostic, EvaluationCancelled) as error:
            self.preview.selection_bounds = None
            self.statusBar().showMessage(str(error))
            return
        self.preview.selection_bounds = ((*position, sprite.width, sprite.height)
                                         if track.enabled and track.costume_at_tick(self._stage_preview_tick(), self.project) is not None else None)
        self.preview.setToolTip("Drag anywhere inside a sprite's bounds to move it, including transparent pixels; Escape cancels. "
                               f"Project stage: {self.project.width} x {self.project.height}")


    def _restore_sprite_history(self, source, destination):
        self.preview.cancel_drag()
        if not source:
            return
        self.stop_playback()
        destination.append(self._sprite_state())
        self.project.restore(source.pop())
        self._play_tick = self.project.playhead_tick
        self.document = self.project.active_document
        self.canvas.set_document(self.document, preserve_view=True)
        self._sprite_checkpoint = self._sprite_state()
        self.audio.sync()
        self._refresh(preserve_view=True)


    def resize_sprite_canvas(self):
        self.stop_playback()
        self.canvas.commit_floating()
        sprite = self.project.active_track.sprite
        dialog = CanvasResizeDialog(
            sprite.width, sprite.height, self,
            crop_document=sprite.active_costume.drawing, crop_bounds=sprite.visible_bounds(),
            explanation="Resize every costume of the selected sprite without scaling. "
                        "Growing adds transparency; shrinking crops the right or bottom edge. "
                        "Crop to visible pixels uses the shared bounds of every costume and keeps stage placement.")
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        try:
            crop = dialog.crop_to_content_checkbox is not None and dialog.crop_to_content_checkbox.isChecked()
            if crop:
                changed = self.project.crop_sprite_to_content(self.project.active_visual_track_id)
            else:
                changed = self.project.resize_sprite(
                    self.project.active_visual_track_id, dialog.width_input.value(), dialog.height_input.value())
        except ValueError as error:
            show_error(self, "Sprite", "resized", error)
            return
        if changed:
            if crop:
                self._costume_list_changed()
            else:
                self.canvas.document_resized()
                self._sprite_edited()


    def resize_sprite_stage(self):
        self.stop_playback()
        self.canvas.commit_floating()
        dialog = CanvasResizeDialog(self.project.width, self.project.height, self,
                                    canvas_document=self._stage_display(),
                                    explanation="Change the project output area without resizing sprite costumes. "
                                    "Sprite pixels and row positions are preserved.",
                                    preview_document=self._stage_display)
        dialog.setWindowTitle("Resize project stage")
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        try:
            changed = self.project.resize_stage(dialog.width_input.value(), dialog.height_input.value())
        except ValueError as error:
            show_error(self, "Stage", "resized", error)
            return
        if changed:
            self._sprite_edited()


    def toggle_play(self):
        self.preview.cancel_drag()
        if self._play_timer.isActive():
            self.stop_playback()
            return
        self.canvas.commit_floating()
        if self._play_tick >= self.project.duration_ticks:
            self.seek(0)
        self.sounds_panel.stop_preview()
        try:
            # Prepare future voices before starting the clock; effect boundaries never decode on a timer tick.
            self.audio.prepare(self.project.sound_schedule(), self._play_tick)
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(str(error), 8000)
            return
        self._play_base_tick = self._play_tick
        self.audio.seek(play=True)
        self._play_clock.start()
        self._play_timer.start(16)
        self.timeline.play_button.setText("Pause")
        self.timeline.stage_play_button.setText("Pause")
        self.timeline._refresh_play_icons()


    def stop_playback(self):
        self._play_timer.stop()
        self.audio.stop()
        self.timeline.play_button.setText("Play")
        self.timeline.stage_play_button.setText("Play")
        self.timeline._refresh_play_icons()


    def _play_step(self):
        tick = min(self.project.duration_ticks,
                   self._play_base_tick + self._play_clock.elapsed() * TICKS_PER_SECOND // 1000)
        if tick == self._play_tick:
            return
        self._play_tick = tick
        self.project.playhead_tick = tick
        self.audio.seek(play=True, drift_only=True)
        for lane in self.timeline._timeline_lanes:
            lane.update()
        self.timeline._position_playhead()
        self.timeline._update_time_label()
        self._refresh_stage_preview()
        self.canvas.update()
        if tick >= self.project.duration_ticks:
            self.stop_playback()


    def _show_sound(self, track_id, sound_id):
        self._select_sprite(track_id)
        self.editor_tabs.setCurrentWidget(self.sounds_panel)
        self.sounds_panel.select_sound(sound_id)


    def _replace_project(self, project, path):
        self.preview.cancel_drag()
        self.stop_playback()
        self.audio.release()
        self.project = project
        from .evaluation_ui import EvaluationProgress
        self.project.evaluation_progress = EvaluationProgress(self)
        self.project_path = path
        self._play_tick = project.playhead_tick
        self._sprite_undo.clear()
        self._sprite_redo.clear()
        self._sprite_checkpoint = self._sprite_state()
        if path is not None:
            self.last_folder = str(path.parent)
        self._adopt_workspace_document()


    def closeEvent(self, event):
        if self._confirm_unsaved():
            event.accept()
            if self._uninstall_on_close:
                self.updates.discard_pending_install()
            self.updates.dispose()
            self.stop_playback()
            self.sounds_panel.dispose()
            self.audio.release()
            if self._uninstall_on_close:
                try:
                    start_uninstaller(self.install_root)
                except OSError as error:
                    show_error(self, "5graft", "uninstalled",
                               f"{error}\nUninstall it from Settings > Apps > Installed apps instead.")
        else:
            event.ignore()


    def _refresh_sprite_ui(self):
        self.code_panel.sync()
        self.sounds_panel.refresh()
        self.costume_browser.refresh(self.project.active_track)
        self.sprite_browser.refresh(self.project)
        self.timeline.refresh()
