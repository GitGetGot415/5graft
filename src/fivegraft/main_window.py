"""Editor window, native dialogs, appearance, and settings UI."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl, QElapsedTimer, QPointF, QEvent
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QKeySequence, QPalette, QPixmap, QPainter, QShortcut, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QMainWindow,
    QMessageBox, QPushButton, QDoubleSpinBox, QSpinBox, QToolButton, QVBoxLayout, QWidget,
    QInputDialog, QListWidget, QListWidgetItem, QSlider, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QTabWidget, QScrollArea, QStackedWidget,
    QProgressDialog, QColorDialog, QSizePolicy,
)

from .canvas import CanvasWidget, DEFAULT_DRAW_COLOR, GRID_ZOOM_THRESHOLD, image_for
from .appearance import apply_palette, apply_window_icon
from .color_picker import ColorPicker, color_to_hex, parse_hex
from .model import DEFAULT_SIZE, MAX_SIZE, PixelDocument, RGBA
from .png_io import PngError, load_png, save_png
from .project import (MAX_IMAGES, MAX_PROJECT_ANIMATION_RGBA_BYTES, Project,
                      animation_artwork_bytes)
from .project_io import ProjectError, load_project, save_project
from .animation import ProjectAnimation, SpriteInstance, MAX_ANIMATIONS, new_id, easing
from .animation_io import AnimationIoError, load_apng, save_apng
from .media_io import MediaError, load_mp4, probe_mp4, save_mp4, verify_audio
from .animation import AudioClip
import os
import tempfile
from .resources import asset_path, recolor_accent_pixels
from .settings import (ACTION_LABELS, DEFAULT_TOOL_SHORTCUTS, MAX_ROTATION_SNAP_RANGE, RECENT_COLOR_LIMIT,
                       AppSettings, default_shortcuts, load_settings, save_settings, shortcut_conflict)
from .tools import TOOL_INFO, TOOLS

CONTROL_ICONS = {
    "zoom_out": "-.png",
    "fit": "Fit.png",
    "zoom_in": "+.png",
    "settings": "Settings.png",
}


ZOOM_BUTTON_SIZE = 30
IMAGE_NAME_ROLE = int(Qt.ItemDataRole.UserRole) + 1
IMAGE_SIZE_ROLE = int(Qt.ItemDataRole.UserRole) + 2


class ImageListDelegate(QStyledItemDelegate):
    """Draw names and bracketed dimensions in separate list columns."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.size_column_width = 0

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802 - Qt method
        hint = super().sizeHint(option, index)
        hint.setWidth(0)
        return hint

    def _column_rects(self, option: QStyleOptionViewItem) -> tuple[QRect, QRect]:
        style = option.widget.style() if option.widget else QApplication.style()
        text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, option.widget)
        size_left = text_rect.right() - self.size_column_width + 1
        name_width = max(0, size_left - 8 - text_rect.left())
        return (QRect(text_rect.left(), text_rect.top(), name_width, text_rect.height()),
                QRect(size_left, text_rect.top(), self.size_column_width, text_rect.height()))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        name = index.data(IMAGE_NAME_ROLE)
        size = index.data(IMAGE_SIZE_ROLE)
        if name is None or size is None:
            super().paint(painter, option, index)
            return
        display = QStyleOptionViewItem(option)
        self.initStyleOption(display, index)
        display.text = ""
        style = display.widget.style() if display.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, display, painter, display.widget)
        name_rect, size_rect = self._column_rects(display)
        painter.save()
        painter.setFont(display.font)
        painter.setPen(display.palette.color(QPalette.ColorRole.Text))
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         display.fontMetrics.elidedText(name, Qt.TextElideMode.ElideRight,
                                                        name_rect.width()))
        painter.drawText(size_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         size)
        painter.restore()


class CollapsibleSection(QWidget):
    """A keyboard-operable heading that removes hidden controls from the layout."""

    def __init__(self, title: str, expanded: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.title = title
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = QToolButton()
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
        self.header.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.header.setText(self.title)
        self.header.setAccessibleName(("Collapse " if expanded else "Expand ") + self.title)
        self.header.setToolTip(("Collapse " if expanded else "Expand ") + self.title)
        self.content.setVisible(expanded)
        self.updateGeometry()

    def is_expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        self.header.setChecked(expanded)

    def set_available(self, available: bool) -> None:
        self.setEnabled(available)
        if available:
            self.header.setToolTip(("Collapse " if self.is_expanded() else "Expand ") + self.title)
            self.header.setAccessibleDescription("")
        else:
            self.header.setToolTip("Create or select an animation to use this section")
            self.header.setAccessibleDescription("Create or select an animation first")

    def set_accent(self, accent: str, dark: bool) -> None:
        background = "#414147" if dark else "#F1F1F5"
        border = "#5B5B64" if dark else "#BFC0C9"
        disabled_background = "#303035" if dark else "#E5E5E9"
        disabled_border = "#45454B" if dark else "#D0D0D5"
        disabled_text = "#777780" if dark else "#8A8A91"
        selected = QColor(accent)
        brightness = (299 * selected.red() + 587 * selected.green() + 114 * selected.blue()) / 1000
        if brightness < 145:
            selected = QColor(*(round(channel * .4 + 153) for channel in
                                (selected.red(), selected.green(), selected.blue())))
        selected_color = selected.name()
        hover_color = QColor(*(round(channel * .7 + 76.5) for channel in
                               (selected.red(), selected.green(), selected.blue()))).name()
        self.header.setStyleSheet(
            f"QToolButton {{ text-align: left; padding: 4px 7px; font-weight: 600; "
            f"background-color: {background}; border: 1px solid {border}; "
            f"border-radius: 4px; color: {accent}; }}"
            f"QToolButton:hover {{ background-color: {selected_color}; "
            f"border-color: {hover_color}; color: #000000; }}"
            f"QToolButton:checked {{ background-color: {selected_color}; border-color: {selected_color}; "
            "color: #000000; }"
            f"QToolButton:checked:hover {{ background-color: {hover_color}; "
            f"border-color: {hover_color}; color: #000000; }}"
            "QToolButton:disabled, QToolButton:disabled:hover, "
            "QToolButton:checked:disabled, QToolButton:checked:disabled:hover { "
            f"background-color: {disabled_background}; border-color: {disabled_border}; "
            f"color: {disabled_text}; }}"
        )


class EasingPreview(QWidget):
    """The same easing function used by the animation renderer."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.curve = "linear"
        self.setMinimumHeight(55)

    def set_curve(self, curve: str) -> None:
        self.curve = curve
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt method
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        painter.setPen(QPen(self.palette().mid().color(), 1))
        painter.drawRect(self.rect().adjusted(4, 4, -5, -5))
        painter.setPen(QPen(QColor("#AA7FFF"), 2))
        left, top = 6, 6
        width, height = max(1, self.width() - 13), max(1, self.height() - 13)
        previous = QPointF(left, top + height)
        for index in range(1, 65):
            value = easing(self.curve, index / 64)
            current = QPointF(left + width * index / 64, top + height * (1 - value))
            painter.drawLine(previous, current)
            previous = current
        painter.end()


class CanvasSizeDialog(QDialog):
    def __init__(self, title: str, width: int, height: int, parent: QWidget | None = None,
                 explanation: str | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        if explanation:
            label = QLabel(explanation)
            label.setWordWrap(True)
            layout.addWidget(label)
        form = QFormLayout()
        self.width_input = QSpinBox()
        self.height_input = QSpinBox()
        for control, value in ((self.width_input, width), (self.height_input, height)):
            control.setRange(1, MAX_SIZE)
            control.setValue(value)
        form.addRow("Width (pixels)", self.width_input)
        form.addRow("Height (pixels)", self.height_input)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class CanvasResizeDialog(CanvasSizeDialog):
    def __init__(self, width: int, height: int, parent: QWidget | None = None):
        super().__init__(
            "Resize canvas", width, height, parent,
            "Pixels stay anchored at the top-left and are not scaled. "
            "Growing adds transparency; shrinking crops the right or bottom edge.",
        )


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(410)
        self.draft = deepcopy(settings)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.appearance = QComboBox()
        self.appearance.addItems(["System", "Light", "Dark"])
        self.appearance.setCurrentText(self.draft.appearance)
        form.addRow("Appearance", self.appearance)

        self.accent = QPushButton()
        self.accent.setAccessibleName("Choose interface accent color")
        self.accent.clicked.connect(self._choose_accent)
        self._refresh_accent()
        form.addRow("Accent color", self.accent)

        self.secondary = QPushButton()
        self.secondary.setAccessibleName("Choose secondary interface color")
        self.secondary.clicked.connect(self._choose_secondary)
        self._refresh_secondary()
        form.addRow("Secondary color", self.secondary)

        self.grid = QCheckBox(f"Show pixel grid from {GRID_ZOOM_THRESHOLD * 100}% zoom")
        self.grid.setChecked(self.draft.grid_enabled)
        form.addRow("Grid", self.grid)
        self.rotation_snap_enabled = QCheckBox("Snap rotation near 45° increments")
        self.rotation_snap_enabled.setChecked(self.draft.rotation_snap_enabled)
        form.addRow("Rotation", self.rotation_snap_enabled)
        self.rotation_snap_range = QDoubleSpinBox()
        self.rotation_snap_range.setRange(0, MAX_ROTATION_SNAP_RANGE)
        self.rotation_snap_range.setSingleStep(0.5)
        self.rotation_snap_range.setDecimals(1)
        self.rotation_snap_range.setSuffix("°")
        self.rotation_snap_range.setValue(self.draft.rotation_snap_range)
        self.rotation_snap_range.setAccessibleName("Rotation snap range in degrees")
        self.rotation_snap_range.setToolTip("Snap when the angle is within this many degrees of a 45° increment")
        self.rotation_snap_range.setEnabled(self.rotation_snap_enabled.isChecked())
        self.rotation_snap_enabled.toggled.connect(self.rotation_snap_range.setEnabled)
        form.addRow("Snap range (±)", self.rotation_snap_range)
        self.rotation_handle_placement = QComboBox()
        for label, value in (
            ("Above selection", "top"),
            ("Below selection", "bottom"),
            ("Closest to mouse", "closest"),
            ("Left of selection", "left"),
            ("Right of selection", "right"),
        ):
            self.rotation_handle_placement.addItem(label, value)
        self.rotation_handle_placement.setCurrentIndex(
            self.rotation_handle_placement.findData(self.draft.rotation_handle_placement))
        self.rotation_handle_placement.setAccessibleName("Initial rotation handle position")
        form.addRow("Rotation handle starts", self.rotation_handle_placement)
        layout.addLayout(form)
        layout.addWidget(QLabel("Keyboard shortcuts"))

        shortcut_form = QFormLayout()
        self.edits: dict[str, QKeySequenceEdit] = {}
        for action, label in ACTION_LABELS.items():
            edit = QKeySequenceEdit(QKeySequence(self.draft.shortcuts.get(action, "")))
            edit.setAccessibleName(f"{label} shortcut")
            shortcut_form.addRow(label, edit)
            self.edits[action] = edit
        layout.addLayout(shortcut_form)

        bottom = QHBoxLayout()
        restore = QPushButton("Restore Defaults")
        restore.clicked.connect(self._restore_defaults)
        bottom.addWidget(restore)
        bottom.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)

    def _refresh_accent(self) -> None:
        self.accent.setText(self.draft.accent)
        self.accent.setStyleSheet(f"background-color: {self.draft.accent}; color: #111; font-weight: bold;")

    def _choose_accent(self) -> None:
        self._choose_interface_color("accent", self._refresh_accent)

    def _refresh_secondary(self) -> None:
        self.secondary.setText(self.draft.secondary)
        self.secondary.setStyleSheet(f"background-color: {self.draft.secondary}; color: #111; font-weight: bold;")

    def _choose_secondary(self) -> None:
        self._choose_interface_color("secondary", self._refresh_secondary)

    def _choose_interface_color(self, name: str, refresh: Callable[[], None]) -> None:
        chosen = parse_hex(getattr(self.draft, name), 255)
        assert chosen is not None
        picker = ColorPicker(chosen, self.draft.recent_colors, self)
        result = picker.exec()
        self.draft.recent_colors = picker.recent_colors
        if result == QDialog.DialogCode.Accepted:
            setattr(self.draft, name, color_to_hex((*picker.current[:3], 255)))
            refresh()

    def _restore_defaults(self) -> None:
        self.draft = AppSettings()
        self.appearance.setCurrentText(self.draft.appearance)
        self.grid.setChecked(self.draft.grid_enabled)
        self.rotation_snap_enabled.setChecked(self.draft.rotation_snap_enabled)
        self.rotation_snap_range.setValue(self.draft.rotation_snap_range)
        self.rotation_handle_placement.setCurrentIndex(
            self.rotation_handle_placement.findData(self.draft.rotation_handle_placement))
        self._refresh_accent()
        self._refresh_secondary()
        for action, edit in self.edits.items():
            edit.setKeySequence(QKeySequence(self.draft.shortcuts[action]))

    def _save(self) -> None:
        self.draft.appearance = self.appearance.currentText()
        self.draft.grid_enabled = self.grid.isChecked()
        self.draft.rotation_snap_enabled = self.rotation_snap_enabled.isChecked()
        self.draft.rotation_snap_range = self.rotation_snap_range.value()
        self.draft.rotation_handle_placement = self.rotation_handle_placement.currentData()
        self.draft.shortcuts = {
            action: edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
            for action, edit in self.edits.items()
        }
        if conflict := shortcut_conflict(self.draft.shortcuts):
            first, second = (ACTION_LABELS[key] for key in conflict)
            QMessageBox.warning(self, "Duplicate shortcut", f"{first} and {second} use the same shortcut. Change one before saving.")
            return
        try:
            save_settings(self.draft)
        except OSError as error:
            QMessageBox.warning(self, "Settings could not be saved", str(error))
            return
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self, project: Project | None = None, project_path: str | Path | None = None,
                 *, project_browser=None):
        super().__init__()
        self.project_browser = project_browser
        self.settings = project_browser.settings if project_browser is not None else load_settings()
        self.project = project or Project.create(initially_saved=True)
        self.project_path = Path(project_path) if project_path is not None else None
        self.document = self.project.active_document
        self._empty_animation_document = PixelDocument(1, 1)
        self.active_color: RGBA = DEFAULT_DRAW_COLOR
        self.image_name = f"{self.project.active_image.name}.png"
        self.last_folder = str(self.project_path.parent if self.project_path else Path(self.settings.project_folder))
        self._shortcuts: list[QShortcut] = []
        self._closing_to_browser = False
        self.sections: dict[str, CollapsibleSection] = {}
        self._refreshing_images = False
        self._refreshing_animations = False
        self._animation_undo: list[tuple[list[ProjectAnimation], str | None]] = []
        self._animation_redo: list[tuple[list[ProjectAnimation], str | None]] = []
        self._animation_checkpoint = (deepcopy(self.project.animations), self.project.active_animation_id)
        self._play_tick = 0
        self._selected_instance_id: str | None = None
        self._editing_source_id: str | None = None
        self._copied_keyframe: tuple[str, int | bool, str] | None = None
        self._holding_previous = False
        self._hover_tick: int | None = None
        self._timeline_thumbnail_signature = None
        self._timeline_thumbnails: dict[str, tuple[tuple[int, int, int], QIcon]] = {}
        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_step)
        self._play_clock = QElapsedTimer()
        self._play_base_tick = 0
        self._loops_done = 0
        self._audio_temp_path: Path | None = None
        self._loaded_audio_signature = None
        self._audio_player = QMediaPlayer(self)
        self._audio_output = QAudioOutput(self)
        self._audio_player.setAudioOutput(self._audio_output)
        self._build_ui()
        self._bind_shortcuts()
        self._apply_appearance()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._system_appearance_changed)
        if self.project.active_animation is not None:
            self.workspace_tabs.setCurrentIndex(1)
        else:
            self._refresh()
        self.resize(1260, 730)
        self.setMinimumSize(720, 480)

    def _add_section(self, parent_layout: QVBoxLayout, key: str, title: str) -> CollapsibleSection:
        section = CollapsibleSection(title, self.settings.section_expanded[key])
        section.header.toggled.connect(lambda expanded, name=key: self._section_toggled(name, expanded))
        self.sections[key] = section
        parent_layout.addWidget(section)
        return section

    def _section_toggled(self, key: str, expanded: bool) -> None:
        self.settings.section_expanded[key] = expanded
        try:
            save_settings(self.settings)
        except OSError as error:
            self.statusBar().showMessage(f"Panel layout could not be saved: {error}", 5000)

    def _build_ui(self) -> None:
        self.setWindowTitle("5graft")
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(7)

        top = QHBoxLayout()
        outer.addLayout(top)
        for label, method in (
            ("Projects", self.return_to_browser), ("New Project", self.new_project),
            ("Open Project", self.open_project_dialog), ("Save Project", self.save_project),
            ("Save As", self.save_project_as), ("Resize Image", self.resize_canvas),
            ("Import PNG", self.open_png), ("Export PNG", self.save_png_dialog),
        ):
            button = QPushButton(label)
            button.setAccessibleName(label)
            button.clicked.connect(method)
            top.addWidget(button)
            if label == "Open Project":
                self.project_open_button = button
            elif label == "Save Project":
                self.project_save_button = button
            elif label == "Resize Image":
                self.resize_button = button
            elif label == "Import PNG":
                self.open_button = button
            elif label == "Export PNG":
                self.save_button = button
        top.addSpacing(8)
        self.undo_button = QPushButton("Undo")
        self.undo_button.clicked.connect(self.undo)
        self.redo_button = QPushButton("Redo")
        self.redo_button.clicked.connect(self.redo)
        top.addWidget(self.undo_button)
        top.addWidget(self.redo_button)
        top.addStretch()

        self.zoom_controls = QWidget()
        zoom_stack = QVBoxLayout(self.zoom_controls)
        zoom_stack.setContentsMargins(0, 0, 0, 0)
        zoom_stack.setSpacing(2)
        zoom_buttons = QHBoxLayout()
        zoom_buttons.setContentsMargins(0, 0, 0, 0)
        zoom_buttons.setSpacing(0)
        zoom_stack.addLayout(zoom_buttons)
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
        top.addWidget(self.zoom_controls, alignment=Qt.AlignmentFlag.AlignTop)

        self.settings_button = QToolButton()
        self.settings_button.setText("S")
        self.settings_button.setAccessibleName("Settings")
        self.settings_button.setToolTip("Settings")
        self.settings_button.setFixedSize(42, 42)
        self.settings_button.clicked.connect(self.open_settings)
        top.addWidget(self.settings_button, alignment=Qt.AlignmentFlag.AlignTop)

        body = QHBoxLayout()
        body.setSpacing(9)
        outer.addLayout(body, 1)
        rail_panel = QWidget()
        rail_panel.setFixedWidth(170)
        rail = QVBoxLayout(rail_panel)
        rail.setContentsMargins(0, 0, 0, 0)
        rail.setSpacing(6)
        rail_scroll = QScrollArea()
        rail_scroll.setWidgetResizable(True)
        rail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rail_scroll.setFixedWidth(190)
        rail_scroll.setWidget(rail_panel)
        body.addWidget(rail_scroll)
        self.preview = QLabel()
        self.preview.setFixedSize(98, 98)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setAccessibleName("Image preview")
        self.preview.setToolTip("Image preview")
        rail.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.dimensions = QLabel()
        self.dimensions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rail.addWidget(self.dimensions)
        self.color_button = QPushButton()
        self.color_button.setAccessibleName("Current drawing color; click to change")
        self.color_button.clicked.connect(self.choose_color)
        self.color_button.setFixedWidth(72)
        rail.addWidget(self.color_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        rail.addSpacing(14)
        self.stroke_size_spin = QSpinBox()
        self.stroke_size_spin.setRange(1, 32)
        self.stroke_size_spin.setValue(1)
        self.stroke_size_spin.setFixedWidth(68)
        self.stroke_size_spin.setAccessibleName("Stroke size in pixels")
        rail.addWidget(self.stroke_size_spin, alignment=Qt.AlignmentFlag.AlignHCenter)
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
        for index, tool in enumerate(TOOLS):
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
            tool_grid.addWidget(button, index // 2, index % 2)
        rail.addWidget(tool_grid_widget, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.tool_buttons["brush"].setChecked(True)
        rail.addSpacing(12)
        selection_layout = self._add_section(rail, "selection_actions", "Selection").content_layout
        selection_controls = QHBoxLayout()
        selection_controls.setSpacing(3)
        for attribute, label, description, callback in (
            ("copy_selection_button", "Copy", "Copy selection", self.copy_selection),
            ("paste_selection_button", "Paste", "Paste selection", self.paste_selection),
            ("delete_selection_button", "Delete", "Delete selection", self.delete_selection),
        ):
            button = QPushButton(label)
            button.setAccessibleName(description)
            button.setToolTip(description)
            button.clicked.connect(callback)
            button.setFixedWidth(48)
            setattr(self, attribute, button)
            selection_controls.addWidget(button)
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
        rail.addStretch()
        self.canvas = CanvasWidget(self.document)
        self.stroke_size_spin.valueChanged.connect(self._set_stroke_size)
        self.canvas.grid_enabled = self.settings.grid_enabled
        self.canvas.rotation_snap_enabled = self.settings.rotation_snap_enabled
        self.canvas.rotation_snap_range = self.settings.rotation_snap_range
        self.canvas.rotation_handle_placement = self.settings.rotation_handle_placement
        self.canvas.edited.connect(self._canvas_edited)
        self.canvas.stage_moved.connect(self._stage_moved)
        self.canvas.previous_hold.connect(self._previous_hold_changed)
        self.canvas.will_edit.connect(self.stop_playback)
        self.canvas.color_picked.connect(self._picked_color)
        self.canvas.zoom_changed.connect(self._update_zoom_label)
        self.canvas.selection_changed.connect(self._refresh_selection_actions)
        self.canvas.operation_rejected.connect(lambda message: self.statusBar().showMessage(message, 3500))
        self.canvas_stack = QStackedWidget()
        self.canvas_stack.addWidget(self.canvas)
        self.empty_animation_label = QLabel("No animation selected\nCreate or select an animation to start editing.")
        self.empty_animation_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_animation_label.setAccessibleName("No animation selected")
        self.canvas_stack.addWidget(self.empty_animation_label)
        body.addWidget(self.canvas_stack, 1)
        self._build_image_panel(body)
        self._build_timeline(outer)

    def _build_image_panel(self, body: QHBoxLayout) -> None:
        panel = QWidget()
        panel.setMinimumWidth(205)
        panel.setMaximumWidth(260)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Images"))
        self.image_list = QListWidget()
        self.image_list.setAccessibleName("Project images")
        self.image_list_delegate = ImageListDelegate(self.image_list)
        self.image_list.setItemDelegate(self.image_list_delegate)
        self.image_list.currentItemChanged.connect(self._active_image_changed)
        self.image_list.itemChanged.connect(self._image_item_changed)
        self.image_list.setMinimumHeight(120)
        layout.addWidget(self.image_list, 1)
        first_row = QHBoxLayout()
        for label, name, callback in (
            ("+", "Add image", self.add_image), ("Rename", "Rename image", self.rename_image),
            ("Copy", "Duplicate image", self.duplicate_image), ("-", "Delete image", self.delete_image),
        ):
            button = QPushButton(label)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.clicked.connect(callback)
            first_row.addWidget(button)
        layout.addLayout(first_row)
        order_row = QHBoxLayout()
        self.image_up_button = QPushButton("Move Up")
        self.image_up_button.setAccessibleName("Move image up")
        self.image_up_button.clicked.connect(lambda: self.move_image(-1))
        self.image_down_button = QPushButton("Move Down")
        self.image_down_button.setAccessibleName("Move image down")
        self.image_down_button.clicked.connect(lambda: self.move_image(1))
        order_row.addWidget(self.image_up_button)
        order_row.addWidget(self.image_down_button)
        layout.addLayout(order_row)

        alignment_layout = self._add_section(layout, "image_align", "Align image").content_layout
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
            name = "center" if (vertical, horizontal) == ("center", "center") else f"{vertical} {horizontal}"
            label = "Center" if name == "center" else name.title().replace(" ", "\n")
            button = QPushButton(label)
            button.setMinimumHeight(38)
            button.setAccessibleName(f"Align active image {name} on canvas")
            button.setToolTip(f"Align the active image's visible pixels {name} on the canvas")
            button.clicked.connect(
                lambda checked=False, h=horizontal, v=vertical: self.align_image(h, v))
            self.image_alignment_layout.addWidget(button, index // 3, index % 3)
            self.image_alignment_buttons[(vertical, horizontal)] = button
        self.center_image_button = self.image_alignment_buttons[("center", "center")]
        self.center_image_button.setAccessibleName("Center active image on canvas")
        self.center_image_button.setToolTip("Center the active image's visible pixels on the canvas")
        onion_layout = self._add_section(layout, "image_references", "Image references").content_layout
        self.onion_enabled = QCheckBox("Show references")
        self.onion_enabled.setAccessibleName("Enable onion skin")
        self.onion_enabled.setChecked(self.settings.onion_enabled)
        self.onion_previous = QCheckBox("Previous image (behind)")
        self.onion_previous.setChecked(self.settings.onion_previous)
        self.onion_next = QCheckBox("Next image (front)")
        self.onion_next.setChecked(self.settings.onion_next)
        self.onion_alignment = QComboBox()
        self.onion_alignment.addItems(["Top left", "Top right", "Bottom left", "Bottom right"])
        self.onion_alignment.setCurrentText(self.settings.onion_alignment.title())
        self.onion_alignment.setAccessibleName("Onion skin alignment")
        self.onion_opacity = QSlider(Qt.Orientation.Horizontal)
        self.onion_opacity.setRange(5, 90)
        self.onion_opacity.setValue(self.settings.onion_opacity)
        self.onion_opacity.setAccessibleName("Onion skin opacity")
        onion_layout.addWidget(self.onion_enabled)
        onion_layout.addWidget(self.onion_previous)
        onion_layout.addWidget(self.onion_next)
        onion_layout.addWidget(QLabel("Align reference images"))
        onion_layout.addWidget(self.onion_alignment)
        onion_layout.addWidget(QLabel("Opacity"))
        onion_layout.addWidget(self.onion_opacity)
        for control in (self.onion_enabled, self.onion_previous, self.onion_next):
            control.toggled.connect(self._onion_settings_changed)
        self.onion_opacity.valueChanged.connect(self._onion_settings_changed)
        self.onion_alignment.currentTextChanged.connect(self._onion_settings_changed)
        self.workspace_tabs = QTabWidget()
        self.workspace_tabs.setMinimumWidth(235)
        self.workspace_tabs.setMaximumWidth(320)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        self.workspace_tabs.addTab(scroll, "Images")
        self._build_animation_panel()
        self.workspace_tabs.currentChanged.connect(self._switch_workspace)
        body.addWidget(self.workspace_tabs)

    def _build_animation_panel(self) -> None:
        panel = QWidget()
        root_layout = QVBoxLayout(panel)
        root_layout.setContentsMargins(4, 4, 4, 4)
        layout = self._add_section(root_layout, "animations", "Animations (32 max)").content_layout
        self.animation_selection_buttons: list[QPushButton] = []
        self.animation_list = QListWidget()
        self.animation_list.setAccessibleName("Project animations")
        self.animation_list.currentItemChanged.connect(self._animation_selected)
        self.animation_list.setMinimumHeight(96)
        self.animation_list.setMaximumHeight(180)
        layout.addWidget(self.animation_list)
        row = QGridLayout()
        for index, (label, callback) in enumerate((("+", self.add_animation),
                                                    ("Rename", self.rename_animation),
                                                    ("Copy", self.duplicate_animation),
                                                    ("-", self.delete_animation))):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button, index // 2, index % 2)
            if label != "+":
                self.animation_selection_buttons.append(button)
        layout.addLayout(row)
        order = QHBoxLayout()
        for label, offset in (("Up", -1), ("Down", 1)):
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, step=offset: self.move_animation(step))
            order.addWidget(button)
            self.animation_selection_buttons.append(button)
        layout.addLayout(order)
        layout = self._add_section(root_layout, "animation_stage", "Stage and timing").content_layout
        form = QFormLayout()
        self.animation_fps = QSpinBox()
        self.animation_fps.setRange(1, 120)
        self.animation_fps.valueChanged.connect(self._fps_changed)
        form.addRow("FPS", self.animation_fps)
        self.animation_loop = QSpinBox()
        self.animation_loop.setRange(0, 65535)
        self.animation_loop.setToolTip("0 means loop forever")
        self.animation_loop.valueChanged.connect(self._loop_changed)
        form.addRow("Loops (0 = ∞)", self.animation_loop)
        layout.addLayout(form)
        resize = QPushButton("Resize animation stage")
        resize.clicked.connect(self.resize_animation_stage)
        layout.addWidget(resize)
        layout = self._add_section(root_layout, "sprite_sources", "Sprite sources").content_layout
        self.source_list = QListWidget()
        self.source_list.setAccessibleName("Sprite sources")
        self.source_list.setMinimumHeight(96)
        self.source_list.setMaximumHeight(150)
        layout.addWidget(self.source_list)
        row = QHBoxLayout()
        for label, callback in (("Add image as sprite", self.add_image_sprite),
                                ("Import PNG sprite", self.import_png_sprite)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        row = QHBoxLayout()
        for label, callback in (("Edit source", self.edit_source), ("Edit shot", self.edit_shot),
                                ("Remove source", self.delete_source)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        layout = self._add_section(root_layout, "sprite_instances", "Sprite instances").content_layout
        self.instance_list = QListWidget()
        self.instance_list.setAccessibleName("Sprite instances")
        self.instance_list.currentItemChanged.connect(self._instance_selected)
        self.instance_list.setMinimumHeight(96)
        self.instance_list.setMaximumHeight(150)
        layout.addWidget(self.instance_list)
        row = QHBoxLayout()
        for label, callback in (("Duplicate", self.duplicate_instance), ("Delete", self.delete_instance)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        layout.addWidget(QLabel("Layer stack: shot drawing → sprites"))
        self.stage_mode = QCheckBox("Move selected sprite on stage")
        self.stage_mode.toggled.connect(self._stage_mode_changed)
        layout.addWidget(self.stage_mode)
        instance_form = QFormLayout()
        self.instance_controls = {}
        for name, low, high in (("x", -131072, 131072), ("y", -131072, 131072),
                                ("pivot_x", -131072, 131072), ("pivot_y", -131072, 131072),
                                ("scale", 1, 32), ("rotation", 0, 3),
                                ("opacity", 0, 255), ("layer", -256, 256)):
            control = QSpinBox()
            control.setRange(low, high)
            control.valueChanged.connect(lambda value, property_name=name: self._instance_changed(property_name, value))
            self.instance_controls[name] = control
            instance_form.addRow(name.replace("_", " ").title(), control)
        layout.addLayout(instance_form)
        flag_row = QHBoxLayout()
        self.instance_flags = {}
        for name in ("visible", "flip_x", "flip_y"):
            control = QCheckBox(name.replace("_", " ").title())
            control.toggled.connect(lambda value, property_name=name: self._instance_changed(property_name, value))
            self.instance_flags[name] = control
            flag_row.addWidget(control)
        layout.addLayout(flag_row)
        layout = self._add_section(root_layout, "keyframes", "Keyframes and easing").content_layout
        key_row = QHBoxLayout()
        self.key_property = QComboBox()
        self.key_property.addItems(["x", "y", "opacity", "scale", "pivot_x", "pivot_y", "visible", "layer"])
        self.key_easing = QComboBox()
        self.key_easing.addItems(["hold", "linear", "ease in", "ease out", "ease in/out",
                                  "bounce in", "bounce out", "bounce in/out"])
        key_row.addWidget(self.key_property)
        key_row.addWidget(self.key_easing)
        layout.addLayout(key_row)
        self.easing_preview = EasingPreview()
        self.key_easing.currentTextChanged.connect(self.easing_preview.set_curve)
        layout.addWidget(self.easing_preview)
        row = QGridLayout()
        for index, (label, callback) in enumerate((("Set key", self.set_keyframe),
                                                    ("Remove key", self.remove_keyframe),
                                                    ("Copy key", self.copy_keyframe),
                                                    ("Paste key", self.paste_keyframe))):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button, index // 2, index % 2)
        layout.addLayout(row)
        layout = self._add_section(root_layout, "frame_onion", "Frame onion skins").content_layout
        self.animation_onion = QCheckBox("Frame onion skin")
        self.animation_onion.toggled.connect(self._refresh)
        layout.addWidget(self.animation_onion)
        onion = QHBoxLayout()
        self.animation_previous = QSpinBox()
        self.animation_next = QSpinBox()
        for control in (self.animation_previous, self.animation_next):
            control.setRange(0, 4)
            control.setValue(1)
            control.valueChanged.connect(self._refresh)
        onion.addWidget(QLabel("Past"))
        onion.addWidget(self.animation_previous)
        onion.addWidget(QLabel("Future"))
        onion.addWidget(self.animation_next)
        layout.addLayout(onion)
        row = QHBoxLayout()
        self.animation_past_opacity = QSlider(Qt.Orientation.Horizontal)
        self.animation_future_opacity = QSlider(Qt.Orientation.Horizontal)
        for control in (self.animation_past_opacity, self.animation_future_opacity):
            control.setRange(5, 90)
            control.setValue(30)
            control.valueChanged.connect(self._refresh)
        row.addWidget(self.animation_past_opacity)
        row.addWidget(self.animation_future_opacity)
        layout.addLayout(row)
        tint_row = QHBoxLayout()
        self.animation_past_tint = QComboBox()
        self.animation_future_tint = QComboBox()
        for control in (self.animation_past_tint, self.animation_future_tint):
            control.addItems(["Original", "Blue", "Red", "Green"])
            control.currentTextChanged.connect(self._refresh)
            tint_row.addWidget(control)
        layout.addLayout(tint_row)
        layout = self._add_section(root_layout, "animation_exchange", "Import and export").content_layout
        for label, callback in (("Import APNG", self.import_apng), ("Export shot PNG", self.export_shot_png),
                                ("Export APNG", self.export_apng),
                                ("Import MP4", self.import_mp4), ("Export MP4", self.export_mp4)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            layout.addWidget(button)
        layout = self._add_section(root_layout, "audio", "Audio lane (one clip)").content_layout
        layout.addWidget(QLabel("Up to 64 MiB"))
        audio_row = QHBoxLayout()
        for label, callback in (("Import audio", self.import_audio), ("Remove", self.remove_audio)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            audio_row.addWidget(button)
        layout.addLayout(audio_row)
        self.audio_mute = QCheckBox("Mute clip")
        self.audio_mute.toggled.connect(self._audio_changed)
        layout.addWidget(self.audio_mute)
        audio_form = QFormLayout()
        self.audio_start = QSpinBox()
        self.audio_start.setRange(0, 32767)
        self.audio_start.valueChanged.connect(self._audio_changed)
        audio_form.addRow("Start tick", self.audio_start)
        self.audio_trim = QSpinBox()
        self.audio_trim.setRange(0, 86_400_000)
        self.audio_trim.valueChanged.connect(self._audio_changed)
        audio_form.addRow("Trim ms", self.audio_trim)
        self.audio_volume = QSpinBox()
        self.audio_volume.setRange(0, 200)
        self.audio_volume.valueChanged.connect(self._audio_changed)
        audio_form.addRow("Volume %", self.audio_volume)
        layout.addLayout(audio_form)
        root_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        self.workspace_tabs.addTab(scroll, "Animations")

    def _build_timeline(self, outer: QVBoxLayout) -> None:
        self.timeline_section = self._add_section(outer, "timeline", "Timeline")
        self.timeline_panel = QWidget()
        layout = QVBoxLayout(self.timeline_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.play_button.clicked.connect(self.toggle_play)
        row.addWidget(self.play_button)
        for label, callback in (("Stop", self.stop_playback), ("|<", self.first_shot),
                                ("<", lambda: self.step_shot(-1)),
                                (">", lambda: self.step_shot(1)), (">|", self.last_shot),
                                ("+ Blank", self.add_shot), ("Duplicate", self.duplicate_shot),
                                ("Delete", self.delete_shot), ("←", lambda: self.move_shot(-1)),
                                ("→", lambda: self.move_shot(1))):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        self.hold_control = QSpinBox()
        self.hold_control.setRange(1, 4096)
        self.hold_control.valueChanged.connect(self._hold_changed)
        row.addWidget(QLabel("Hold"))
        row.addWidget(self.hold_control)
        layout.addLayout(row)
        row = QHBoxLayout()
        for label, callback in (("Split hold", self.split_hold),
                                ("Bake sprite", self.bake_selected_sprite),
                                ("Compare", self.compare_frames)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        self.timeline_list = QListWidget()
        self.timeline_list.setFlow(QListWidget.Flow.LeftToRight)
        self.timeline_list.setWrapping(False)
        self.timeline_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.timeline_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.timeline_list.setIconSize(QSize(64, 64))
        self.timeline_list.setMaximumHeight(105)
        self.timeline_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.timeline_list.setMouseTracking(True)
        self.timeline_list.viewport().setMouseTracking(True)
        self.timeline_list.viewport().installEventFilter(self)
        self.timeline_list.itemEntered.connect(self._hover_shot)
        self.timeline_list.currentItemChanged.connect(self._shot_selected)
        layout.addWidget(self.timeline_list)
        self.track_list = QListWidget()
        self.track_list.setMaximumHeight(72)
        self.track_list.setAccessibleName("Sprite keyframe tracks and audio lane")
        layout.addWidget(self.track_list)
        row = QHBoxLayout()
        self.scrubber = QSlider(Qt.Orientation.Horizontal)
        self.scrubber.valueChanged.connect(self._scrubbed)
        row.addWidget(self.scrubber, 1)
        self.time_label = QLabel("0 / 0")
        row.addWidget(self.time_label)
        layout.addLayout(row)
        self.timeline_section.content_layout.addWidget(self.timeline_panel)
        self.timeline_section.hide()

    @property
    def in_animation(self) -> bool:
        return self.workspace_tabs.currentIndex() == 1 and self.project.active_animation is not None

    def _animation_state(self) -> tuple[list[ProjectAnimation], str | None]:
        return deepcopy(self.project.animations), self.project.active_animation_id

    def _animation_edited(self) -> None:
        if sum(animation_artwork_bytes(item) for item in self.project.animations) > MAX_PROJECT_ANIMATION_RGBA_BYTES:
            self.project.animations, self.project.active_animation_id = self._animation_checkpoint
            self._selected_instance_id = None
            self._adopt_workspace_document()
            QMessageBox.warning(self, "Animation limit", "Project animation artwork cannot exceed 1 GiB.")
            return
        self._animation_undo.append(self._animation_checkpoint)
        self._animation_undo = self._animation_undo[-12:]
        self._animation_redo.clear()
        self._animation_checkpoint = self._animation_state()
        self._hover_tick = None
        self._refresh()

    def _canvas_edited(self) -> None:
        if self.in_animation:
            self._animation_edited()
        else:
            self._refresh()

    def _switch_workspace(self, index: int) -> None:
        self.stop_playback()
        self._hover_tick = None
        self.canvas.commit_floating()
        self.timeline_section.setVisible(index == 1)
        self._adopt_workspace_document()

    def _adopt_workspace_document(self) -> None:
        animation_workspace = self.workspace_tabs.currentIndex() == 1
        animation = self.project.active_animation if animation_workspace else None
        source = (next((item for item in animation.sources if item.id == self._editing_source_id), None)
                  if animation else None)
        if source is not None and source.document is None:
            self._editing_source_id = None
            source = None
        if source is not None:
            self.document = source.document
        elif animation is not None:
            self.document = animation.active_shot.drawing
        elif animation_workspace:
            self.document = self._empty_animation_document
        else:
            self.document = self.project.active_document
        self.canvas.set_document(self.document)
        self.canvas_stack.setCurrentIndex(1 if animation_workspace and animation is None else 0)
        self.canvas.set_display_provider(self._stage_display if animation and source is None else None)
        self.canvas.stage_drag_enabled = bool(animation and source is None and self.stage_mode.isChecked()
                                               and self._selected_instance_id)
        self._play_tick = animation.shot_start(animation.active_shot_id) if animation else 0
        self._animation_checkpoint = self._animation_state()
        self._sync_audio()
        self._refresh()

    def _stage_display(self, dx: int, dy: int) -> PixelDocument:
        animation = self.project.active_animation
        assert animation is not None
        tick = self._hover_tick if self._hover_tick is not None else self._play_tick
        if self._holding_previous:
            index = animation.shots.index(animation.active_shot)
            if index > 0:
                tick = animation.shot_start(animation.shots[index - 1].id)
        tick = max(0, min(tick, animation.total_ticks - 1))
        return animation.render(self.project, tick,
                                preview_instance_id=self._selected_instance_id if self.stage_mode.isChecked() else None,
                                preview_offset=(dx, dy))

    def _previous_hold_changed(self, active: bool) -> None:
        self._holding_previous = active and self.in_animation
        self.canvas.update()

    def _hover_shot(self, item: QListWidgetItem) -> None:
        animation = self.project.active_animation
        if animation is None or not self.in_animation:
            return
        self._hover_tick = animation.shot_start(item.data(Qt.ItemDataRole.UserRole))
        self.canvas.update()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt method
        if (hasattr(self, "timeline_list") and watched is self.timeline_list.viewport() and
                event.type() == QEvent.Type.Leave):
            self._hover_tick = None
            self.canvas.update()
        return super().eventFilter(watched, event)

    def _refresh_animation_ui(self) -> None:
        self._refreshing_animations = True
        try:
            animation = self.project.active_animation
            selected_shot_ids = {item.data(Qt.ItemDataRole.UserRole)
                                 for item in self.timeline_list.selectedItems()}
            self.animation_list.blockSignals(True)
            self.animation_list.clear()
            for item in self.project.animations:
                text = (f"{item.name}  [{item.width}×{item.height}]  {item.fps} FPS · "
                        f"{len(item.shots)} shots · {item.duration:.2f}s")
                entry = QListWidgetItem(text)
                entry.setData(Qt.ItemDataRole.UserRole, item.id)
                self.animation_list.addItem(entry)
                if item.id == self.project.active_animation_id:
                    self.animation_list.setCurrentItem(entry)
            self.animation_list.blockSignals(False)
            enabled = animation is not None
            for key in ("animation_stage", "sprite_sources", "sprite_instances", "keyframes",
                        "frame_onion", "animation_exchange", "audio", "timeline"):
                self.sections[key].set_available(enabled)
            for button in self.animation_selection_buttons:
                button.setEnabled(enabled)
            for control in (self.animation_fps, self.animation_loop, self.hold_control):
                control.blockSignals(True)
            self.animation_fps.setEnabled(enabled)
            self.animation_loop.setEnabled(enabled)
            self.hold_control.setEnabled(enabled)
            if animation:
                self.animation_fps.setValue(animation.fps)
                self.animation_loop.setValue(animation.loop)
                self.hold_control.setValue(animation.active_shot.hold_ticks)
            for control in (self.animation_fps, self.animation_loop, self.hold_control):
                control.blockSignals(False)
            self.timeline_list.blockSignals(True)
            self.timeline_list.clear()
            self.track_list.clear()
            self.source_list.clear()
            self.instance_list.blockSignals(True)
            self.instance_list.clear()
            if animation:
                source_revisions = []
                for source in animation.sources:
                    document = (self.project.image_by_id(source.image_id).document
                                if source.image_id is not None else source.document)
                    assert document is not None
                    source_revisions.append((source.id, id(document), document.revision,
                                             document.width, document.height))
                signature = (animation.id, animation.width, animation.height,
                             tuple(source_revisions), tuple(repr(item) for item in animation.instances))
                if signature != self._timeline_thumbnail_signature:
                    self._timeline_thumbnail_signature = signature
                    self._timeline_thumbnails.clear()
                start = 0
                for index, shot in enumerate(animation.shots, 1):
                    entry = QListWidgetItem(f"{index}\n{start / animation.fps:.2f}s")
                    entry.setData(Qt.ItemDataRole.UserRole, shot.id)
                    key = (start, id(shot.drawing), shot.drawing.revision)
                    cached = self._timeline_thumbnails.get(shot.id)
                    if cached is None or cached[0] != key:
                        thumbnail = image_for(animation.render(self.project, start)).scaled(
                            64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.FastTransformation)
                        cached = (key, QIcon(QPixmap.fromImage(thumbnail)))
                        self._timeline_thumbnails[shot.id] = cached
                    entry.setIcon(cached[1])
                    entry.setToolTip(f"Shot {index}, starts at tick {start}, holds {shot.hold_ticks} ticks")
                    self.timeline_list.addItem(entry)
                    if shot.id == animation.active_shot_id:
                        self.timeline_list.setCurrentItem(entry)
                    start += shot.hold_ticks
                shot_ids = {shot.id for shot in animation.shots}
                self._timeline_thumbnails = {key: value for key, value in self._timeline_thumbnails.items()
                                             if key in shot_ids}
                for entry_index in range(self.timeline_list.count()):
                    entry = self.timeline_list.item(entry_index)
                    if entry.data(Qt.ItemDataRole.UserRole) in selected_shot_ids:
                        entry.setSelected(True)
                for source in animation.sources:
                    label = f"{source.name} ({'linked' if source.image_id else 'independent'})"
                    entry = QListWidgetItem(label)
                    entry.setData(Qt.ItemDataRole.UserRole, source.id)
                    self.source_list.addItem(entry)
                for instance in animation.instances:
                    source = next(item for item in animation.sources if item.id == instance.source_id)
                    entry = QListWidgetItem(f"{source.name}  ({instance.x}, {instance.y})")
                    entry.setData(Qt.ItemDataRole.UserRole, instance.id)
                    self.instance_list.addItem(entry)
                    if instance.id == self._selected_instance_id:
                        self.instance_list.setCurrentItem(entry)
                    keys = [f"{name}@{key.tick}" for name, track in instance.tracks.items()
                            for key in track.keyframes]
                    self.track_list.addItem(f"{source.name}: " + (", ".join(keys) if keys else "no keys"))
                self.track_list.addItem("Audio: " +
                                        (f"starts tick {animation.audio.start_tick}" if animation.audio else "empty"))
                self.scrubber.blockSignals(True)
                self.scrubber.setRange(0, animation.total_ticks - 1)
                self.scrubber.setValue(min(self._play_tick, animation.total_ticks - 1))
                self.scrubber.blockSignals(False)
                self._update_time_label()
                audio = animation.audio
                for control in (self.audio_mute, self.audio_start, self.audio_trim, self.audio_volume):
                    control.blockSignals(True)
                    control.setEnabled(audio is not None)
                if audio is not None:
                    self.audio_mute.setChecked(audio.muted)
                    self.audio_start.setValue(audio.start_tick)
                    self.audio_trim.setValue(audio.trim_ms)
                    self.audio_volume.setValue(audio.volume)
                for control in (self.audio_mute, self.audio_start, self.audio_trim, self.audio_volume):
                    control.blockSignals(False)
            else:
                self.time_label.setText("No animation")
                for control in (self.audio_mute, self.audio_start, self.audio_trim, self.audio_volume):
                    control.setEnabled(False)
            self.timeline_list.blockSignals(False)
            self.instance_list.blockSignals(False)
            self._refresh_instance_controls()
        finally:
            self._refreshing_animations = False

    def _update_time_label(self) -> None:
        animation = self.project.active_animation
        if animation:
            index = animation.shots.index(animation.shot_at(self._play_tick)) + 1
            self.time_label.setText(f"Shot {index}/{len(animation.shots)} · tick {self._play_tick} · "
                                    f"{self._play_tick / animation.fps:.2f}/{animation.duration:.2f}s")

    def _animation_selected(self, current: QListWidgetItem | None, _previous) -> None:
        if self._refreshing_animations or current is None:
            return
        self.canvas.commit_floating()
        self.project.active_animation_id = current.data(Qt.ItemDataRole.UserRole)
        self._hover_tick = None
        self._selected_instance_id = None
        self._adopt_workspace_document()

    def _shot_selected(self, current: QListWidgetItem | None, _previous) -> None:
        if self._refreshing_animations or current is None or self.project.active_animation is None:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        self._editing_source_id = None
        self.project.active_animation.active_shot_id = current.data(Qt.ItemDataRole.UserRole)
        self._adopt_workspace_document()

    def _instance_selected(self, current: QListWidgetItem | None, _previous) -> None:
        if self._refreshing_animations:
            return
        self._selected_instance_id = current.data(Qt.ItemDataRole.UserRole) if current else None
        self._refresh_instance_controls()
        self._stage_mode_changed()

    def _selected_instance(self) -> SpriteInstance | None:
        animation = self.project.active_animation
        return next((item for item in animation.instances if item.id == self._selected_instance_id), None) if animation else None

    def _refresh_instance_controls(self) -> None:
        instance = self._selected_instance()
        for name, control in self.instance_controls.items():
            control.blockSignals(True)
            control.setEnabled(instance is not None)
            if instance:
                control.setValue(instance.value(name, self._play_tick) if name != "rotation" else instance.rotation)
            control.blockSignals(False)
        for name, control in self.instance_flags.items():
            control.blockSignals(True)
            control.setEnabled(instance is not None)
            if instance:
                control.setChecked(instance.value(name, self._play_tick) if name == "visible"
                                   else getattr(instance, name))
            control.blockSignals(False)

    def _stage_mode_changed(self, *_args) -> None:
        self.canvas.stage_drag_enabled = bool(self.in_animation and self.stage_mode.isChecked()
                                               and self._selected_instance_id and self._editing_source_id is None)
        self.canvas.update()

    def _stage_moved(self, dx: int, dy: int) -> None:
        instance = self._selected_instance()
        if instance:
            if self._play_tick > 0:
                instance.keyframe("x", self._play_tick, int(instance.value("x", self._play_tick)) + dx,
                                  self.key_easing.currentText())
                instance.keyframe("y", self._play_tick, int(instance.value("y", self._play_tick)) + dy,
                                  self.key_easing.currentText())
            else:
                instance.x += dx
                instance.y += dy
            self._animation_edited()

    def _instance_changed(self, name: str, value: int | bool) -> None:
        instance = self._selected_instance()
        if instance is None:
            return
        keyframeable = name in ("x", "y", "pivot_x", "pivot_y", "scale", "opacity", "visible", "layer")
        current = instance.value(name, self._play_tick) if keyframeable else getattr(instance, name)
        if current == value:
            return
        self.stop_playback()
        if keyframeable and self._play_tick > 0:
            instance.keyframe(name, self._play_tick, value, self.key_easing.currentText())
        else:
            setattr(instance, name, value)
            if name in instance.tracks and any(key.tick == 0 for key in instance.tracks[name].keyframes):
                instance.keyframe(name, 0, value, self.key_easing.currentText())
        self._animation_edited()

    def add_animation(self) -> None:
        if len(self.project.animations) >= MAX_ANIMATIONS:
            QMessageBox.information(self, "Animation limit", "A project can contain at most 32 animations.")
            return
        dialog = CanvasSizeDialog("New animation stage", self.project.width, self.project.height, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        fps, accepted = QInputDialog.getInt(self, "Animation FPS", "Frames per second (1–120)", 12, 1, 120)
        if not accepted:
            return
        try:
            self.project.add_animation(width=dialog.width_input.value(), height=dialog.height_input.value(), fps=fps)
        except ValueError as error:
            QMessageBox.warning(self, "Cannot create animation", str(error))
            return
        self._animation_edited()
        self.workspace_tabs.setCurrentIndex(1)
        self._adopt_workspace_document()

    def rename_animation(self) -> None:
        animation = self.project.active_animation
        if animation:
            name, accepted = QInputDialog.getText(self, "Rename animation", "Name", text=animation.name)
            if accepted and name.strip() and name.strip() != animation.name:
                animation.name = name.strip()[:255]
                self._animation_edited()

    def duplicate_animation(self) -> None:
        animation = self.project.active_animation
        if animation:
            try:
                self.project.duplicate_animation(animation.id)
            except ValueError as error:
                QMessageBox.warning(self, "Cannot duplicate animation", str(error))
                return
            self._selected_instance_id = None
            self._animation_edited()
            self._adopt_workspace_document()

    def delete_animation(self) -> None:
        animation = self.project.active_animation
        if animation and QMessageBox.question(self, "Delete animation?", f"Delete {animation.name}?",
                                               QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                               QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.project.delete_animation(animation.id)
            self._selected_instance_id = None
            self._animation_edited()
            self._adopt_workspace_document()

    def move_animation(self, offset: int) -> None:
        animation = self.project.active_animation
        if animation and self.project.move_animation(animation.id, offset):
            self._animation_edited()

    def _fps_changed(self, value: int) -> None:
        animation = self.project.active_animation
        if animation and animation.fps != value:
            self.stop_playback()
            animation.fps = value
            self._animation_edited()

    def _loop_changed(self, value: int) -> None:
        animation = self.project.active_animation
        if animation and animation.loop != value:
            animation.loop = value
            self._animation_edited()

    def resize_animation_stage(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        dialog = CanvasResizeDialog(animation.width, animation.height, self)
        dialog.setWindowTitle("Resize animation stage")
        preview = QLabel()
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setAccessibleName("Stage resize crop and padding preview")
        dialog.layout().insertWidget(dialog.layout().count() - 1, preview)
        current_image = image_for(animation.render(self.project,
                                                    animation.shot_start(animation.active_shot_id)))

        def update_preview() -> None:
            new_width, new_height = dialog.width_input.value(), dialog.height_input.value()
            scale = min(220 / max(new_width, animation.width),
                        155 / max(new_height, animation.height))
            target_width = max(1, round(new_width * scale))
            target_height = max(1, round(new_height * scale))
            pixmap = QPixmap(240, 175)
            pixmap.fill(QColor("#777777"))
            painter = QPainter(pixmap)
            painter.fillRect(QRect(10, 10, target_width, target_height), QColor("#D0D0D0"))
            painter.setClipRect(QRect(10, 10, target_width, target_height))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.drawImage(QRect(10, 10, max(1, round(animation.width * scale)),
                                    max(1, round(animation.height * scale))), current_image)
            painter.setClipping(False)
            painter.setPen(QPen(QColor("#EE7777" if new_width < animation.width or
                                    new_height < animation.height else "#77DDAA"), 2))
            painter.drawRect(QRect(10, 10, target_width, target_height))
            painter.end()
            preview.setPixmap(pixmap)

        dialog.width_input.valueChanged.connect(update_preview)
        dialog.height_input.valueChanged.connect(update_preview)
        update_preview()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.canvas.commit_floating()
            try:
                changed = animation.resize_stage(dialog.width_input.value(), dialog.height_input.value())
            except ValueError as error:
                QMessageBox.warning(self, "Stage could not be resized", str(error))
                return
            if changed:
                self._animation_edited()
                self.canvas.document_resized()

    def _shot_action(self, action: str, offset: int = 0) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            if action == "blank":
                animation.add_shot()
            elif action == "duplicate":
                animation.add_shot(duplicate=True)
            elif action == "delete":
                animation.delete_shot(animation.active_shot_id)
            elif action == "move":
                if not animation.move_shot(animation.active_shot_id, offset):
                    return
        except ValueError as error:
            QMessageBox.information(self, "Shot action unavailable", str(error))
            return
        self._animation_edited()
        self._adopt_workspace_document()

    def split_hold(self) -> None:
        animation = self.project.active_animation
        if animation is None or animation.active_shot.hold_ticks == 1:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            animation.split_hold_into_shots(animation.active_shot_id)
        except ValueError as error:
            QMessageBox.information(self, "Cannot split hold", str(error))
            return
        self._animation_edited()
        self._adopt_workspace_document()

    def bake_selected_sprite(self) -> None:
        animation = self.project.active_animation
        instance = self._selected_instance()
        if animation is None or instance is None:
            return
        self.stop_playback()
        self.canvas.commit_floating()
        try:
            changed = animation.bake_instance_on_shot(self.project, instance.id,
                                                       animation.active_shot_id)
        except ValueError as error:
            QMessageBox.information(self, "Cannot bake sprite", str(error))
            return
        if changed:
            self._animation_edited()

    def compare_frames(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        index = animation.shots.index(animation.active_shot)
        if index == 0:
            QMessageBox.information(self, "No previous shot", "Select a later shot to compare frames.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Previous and current shots")
        layout = QHBoxLayout(dialog)
        for label, shot in (("Previous", animation.shots[index - 1]),
                            ("Current", animation.active_shot)):
            column = QVBoxLayout()
            column.addWidget(QLabel(label))
            picture = QLabel()
            picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
            image = image_for(animation.render(self.project, animation.shot_start(shot.id)))
            picture.setPixmap(QPixmap.fromImage(image.scaled(
                400, 400, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation)))
            column.addWidget(picture)
            layout.addLayout(column)
        dialog.exec()

    def copy_keyframe(self) -> None:
        instance = self._selected_instance()
        if instance is None:
            return
        name = self.key_property.currentText()
        track = instance.tracks.get(name)
        key = next((key for key in track.keyframes if key.tick == self._play_tick), None) if track else None
        if key:
            self._copied_keyframe = (name, key.value, key.easing)

    def paste_keyframe(self) -> None:
        instance = self._selected_instance()
        if instance is None or self._copied_keyframe is None:
            return
        name, value, curve = self._copied_keyframe
        instance.keyframe(name, self._play_tick, value, curve)
        self.key_property.setCurrentText(name)
        self._animation_edited()

    def add_shot(self) -> None:
        self._shot_action("blank")

    def duplicate_shot(self) -> None:
        self._shot_action("duplicate")

    def delete_shot(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        selected = {item.data(Qt.ItemDataRole.UserRole) for item in self.timeline_list.selectedItems()}
        if len(selected) <= 1:
            self._shot_action("delete")
            return
        if len(selected) >= len(animation.shots):
            QMessageBox.information(self, "Cannot delete shots", "An animation needs at least one shot.")
            return
        self.stop_playback()
        self.canvas.commit_floating()
        for shot in list(reversed(animation.shots)):
            if shot.id in selected:
                animation.delete_shot(shot.id)
        self._animation_edited()
        self._adopt_workspace_document()

    def move_shot(self, offset: int) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        selected = {item.data(Qt.ItemDataRole.UserRole) for item in self.timeline_list.selectedItems()}
        if len(selected) <= 1:
            self._shot_action("move", offset)
            return
        self.stop_playback()
        order = list(animation.shots) if offset < 0 else list(reversed(animation.shots))
        changed = False
        for shot in order:
            if shot.id in selected:
                changed = animation.move_shot(shot.id, offset) or changed
        if changed:
            self._animation_edited()
            self._adopt_workspace_document()

    def _hold_changed(self, ticks: int) -> None:
        animation = self.project.active_animation
        if animation and animation.active_shot.hold_ticks != ticks:
            try:
                animation.set_hold(animation.active_shot_id, ticks)
            except ValueError as error:
                QMessageBox.warning(self, "Cannot change hold", str(error))
                self._refresh()
                return
            self._animation_edited()

    def _select_shot_index(self, index: int) -> None:
        animation = self.project.active_animation
        if animation:
            self.stop_playback()
            index = max(0, min(len(animation.shots) - 1, index))
            self._editing_source_id = None
            animation.active_shot_id = animation.shots[index].id
            self._adopt_workspace_document()

    def first_shot(self) -> None:
        self._select_shot_index(0)

    def last_shot(self) -> None:
        animation = self.project.active_animation
        if animation:
            self._select_shot_index(len(animation.shots) - 1)

    def step_shot(self, offset: int) -> None:
        animation = self.project.active_animation
        if animation:
            self._select_shot_index(animation.shots.index(animation.active_shot) + offset)

    def _scrubbed(self, tick: int) -> None:
        animation = self.project.active_animation
        if animation:
            self.stop_playback()
            if self._editing_source_id is not None:
                self.edit_shot()
            animation.active_shot_id = animation.shot_at(tick).id
            self._play_tick = tick
            if self.document is not animation.active_shot.drawing:
                self.canvas.commit_floating()
                self.document = animation.active_shot.drawing
                self.canvas.set_document(self.document)
            self._update_time_label()
            self._seek_audio()
            self.canvas.update()

    def toggle_play(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        if self._play_timer.isActive():
            self.stop_playback()
        else:
            if self._editing_source_id is not None:
                self.edit_shot()
            self.canvas.commit_floating()
            self._play_base_tick = self._play_tick
            self._loops_done = 0
            self._play_clock.start()
            self._seek_audio(play=True)
            self._play_timer.start(max(1, round(1000 / animation.fps)))
            self.play_button.setText("Pause")

    def stop_playback(self) -> None:
        self._play_timer.stop()
        self._audio_player.pause()
        if hasattr(self, "play_button"):
            self.play_button.setText("Play")

    def _play_step(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            self.stop_playback()
            return
        next_tick = self._play_base_tick + (self._play_clock.elapsed() * animation.fps // 1000)
        if next_tick <= self._play_tick:
            return
        wrapped = False
        if next_tick >= animation.total_ticks:
            completed = next_tick // animation.total_ticks
            if animation.loop == 0 or self._loops_done + completed < animation.loop:
                next_tick %= animation.total_ticks
                self._loops_done += completed
                self._play_base_tick = next_tick
                self._play_clock.restart()
                wrapped = True
            else:
                self.stop_playback()
                return
        self._play_tick = next_tick
        if wrapped:
            self._seek_audio(play=True)
        self.scrubber.blockSignals(True)
        self.scrubber.setValue(next_tick)
        self.scrubber.blockSignals(False)
        shot = animation.shot_at(next_tick)
        if shot.id != animation.active_shot_id:
            animation.active_shot_id = shot.id
            self.document = shot.drawing
            self.canvas.document = self.document
            self.timeline_list.blockSignals(True)
            self.timeline_list.setCurrentRow(animation.shots.index(shot))
            self.timeline_list.blockSignals(False)
        self._update_time_label()
        self.setWindowTitle(f"{'*' if self.project.dirty else ''}{self.project.name} · "
                            f"{animation.name} / shot {animation.shots.index(shot) + 1} - 5graft")
        if animation.audio is not None and next_tick >= animation.audio.start_tick:
            expected = (round((next_tick - animation.audio.start_tick) * 1000 / animation.fps)
                        + animation.audio.trim_ms)
            if self._audio_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self._seek_audio(play=True)
            elif abs(self._audio_player.position() - expected) > 150:
                self._audio_player.setPosition(expected)
        self.canvas.update()

    def _sync_audio(self) -> None:
        animation = self.project.active_animation if self.in_animation else None
        clip = animation.audio if animation else None
        signature = (clip.id, len(clip.data), hash(clip.data)) if clip else None
        if signature == self._loaded_audio_signature:
            return
        self._audio_player.stop()
        self._audio_player.setSource(QUrl())
        if self._audio_temp_path is not None:
            try:
                self._audio_temp_path.unlink()
            except OSError:
                pass
            self._audio_temp_path = None
        self._loaded_audio_signature = signature
        if clip is not None:
            extension = {"audio/wav": ".wav", "audio/mpeg": ".mp3",
                         "audio/mp4": ".m4a", "audio/aac": ".aac"}[clip.media_type]
            descriptor, path = tempfile.mkstemp(prefix="5graft-audio-", suffix=extension)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(clip.data)
            self._audio_temp_path = Path(path)
            self._audio_player.setSource(QUrl.fromLocalFile(path))
            self._audio_output.setVolume(0 if clip.muted else clip.volume / 100)

    def _seek_audio(self, *, play: bool = False) -> None:
        animation = self.project.active_animation
        if animation is None or animation.audio is None or not self.in_animation:
            return
        clip = animation.audio
        elapsed_ms = round(self._play_tick * 1000 / animation.fps)
        start_ms = round(clip.start_tick * 1000 / animation.fps)
        if elapsed_ms < start_ms:
            self._audio_player.pause()
            return
        self._audio_player.setPosition(max(0, elapsed_ms - start_ms + clip.trim_ms))
        if play:
            self._audio_player.play()

    def _audio_changed(self, *_args) -> None:
        animation = self.project.active_animation
        if animation is None or animation.audio is None or self._refreshing_animations:
            return
        audio = animation.audio
        values = (self.audio_mute.isChecked(), self.audio_start.value(),
                  self.audio_trim.value(), self.audio_volume.value())
        if values == (audio.muted, audio.start_tick, audio.trim_ms, audio.volume):
            return
        audio.muted, audio.start_tick, audio.trim_ms, audio.volume = values
        self._audio_output.setVolume(0 if audio.muted else audio.volume / 100)
        self._animation_edited()

    def import_audio(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import audio", self.last_folder,
                                              "Audio (*.wav *.mp3 *.m4a *.aac)")
        if not path:
            return
        source = Path(path)
        media_type = {".wav": "audio/wav", ".mp3": "audio/mpeg",
                      ".m4a": "audio/mp4", ".aac": "audio/aac"}.get(source.suffix.lower())
        try:
            if media_type is None or source.stat().st_size > 64 * 1024 * 1024:
                raise ValueError("Choose a supported audio file of at most 64 MiB")
            verify_audio(source)
            clip = AudioClip(new_id(), media_type, source.read_bytes())
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Audio could not be imported", str(error))
            return
        animation.audio = clip
        self.last_folder = str(source.parent)
        self._sync_audio()
        self._animation_edited()

    def remove_audio(self) -> None:
        animation = self.project.active_animation
        if animation and animation.audio is not None:
            animation.audio = None
            self._sync_audio()
            self._animation_edited()

    def _progress_callback(self, title: str, maximum: int):
        dialog = QProgressDialog(title, "Cancel", 0, maximum, self)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.show()

        def update(value: int, total: int) -> bool:
            dialog.setMaximum(maximum if maximum >= total else total)
            dialog.setValue(value)
            QApplication.processEvents()
            return not dialog.wasCanceled()

        return dialog, update

    def import_mp4(self) -> None:
        if len(self.project.animations) >= MAX_ANIMATIONS:
            QMessageBox.information(self, "Animation limit", "A project can contain at most 32 animations.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import MP4", self.last_folder, "MP4 video (*.mp4)")
        if not path:
            return
        try:
            info = probe_mp4(path)
        except MediaError as error:
            QMessageBox.warning(self, "MP4 could not be imported", str(error))
            return
        proposed_fps = max(1, min(120, round(info["fps"])))
        fps, accepted = QInputDialog.getInt(self, "MP4 sampling", "Output FPS (1–120)", proposed_fps, 1, 120)
        if not accepted:
            return
        dialog = CanvasSizeDialog("MP4 stage size", info["width"], info["height"], self,
                                  "Decoded video is sampled at the chosen FPS and resized with nearest neighbors.")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        include_audio = bool(info["has_audio"]) and QMessageBox.question(
            self, "Import audio?", "Embed the first audio track in this project?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes) == QMessageBox.StandardButton.Yes
        progress, update = self._progress_callback("Decoding MP4", min(256, round(info["duration"] * fps)))
        try:
            animation = load_mp4(path, fps=fps, width=dialog.width_input.value(),
                                 height=dialog.height_input.value(), include_audio=include_audio,
                                 progress=update)
        except MediaError as error:
            QMessageBox.warning(self, "MP4 could not be imported", str(error))
            return
        finally:
            progress.close()
        try:
            self.project.attach_animation(animation)
        except ValueError as error:
            QMessageBox.warning(self, "MP4 could not be imported", str(error))
            return
        self._selected_instance_id = None
        self.last_folder = str(Path(path).parent)
        self._animation_edited()
        self.workspace_tabs.setCurrentIndex(1)
        self._adopt_workspace_document()

    def export_mp4(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        enlarge, accepted = QInputDialog.getInt(self, "MP4 enlargement", "Nearest-neighbor scale (1–8)", 1, 1, 8)
        if not accepted:
            return
        color = QColorDialog.getColor(QColor("#FFFFFF"), self, "Opaque video background")
        if not color.isValid():
            return
        include_audio = animation.audio is not None and QMessageBox.question(
            self, "Export audio?", "Include the project's audio clip in this MP4?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes) == QMessageBox.StandardButton.Yes
        width, height = animation.width * enlarge, animation.height * enlarge
        width += width % 2
        height += height % 2
        if QMessageBox.question(self, "Export MP4", f"{width}×{height}, {animation.fps} FPS, H.264/AAC, "
                                f"{animation.duration:.2f}s, audio {'yes' if include_audio else 'no'}. "
                                "Odd dimensions are padded on the right or bottom. Export is lossy. Continue?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
            return
        destination = self._choose_animation_export("Export MP4", ".mp4")
        if destination is None:
            return
        self.canvas.commit_floating()
        progress, update = self._progress_callback("Encoding MP4", animation.total_ticks)
        try:
            save_mp4(destination, animation, self.project,
                     background=(color.red(), color.green(), color.blue()),
                     enlarge=enlarge, include_audio=include_audio, progress=update)
        except MediaError as error:
            QMessageBox.warning(self, "MP4 could not be exported", str(error))
            return
        finally:
            progress.close()
        self.last_folder = str(destination.parent)

    def add_image_sprite(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        choices = [f"{image.name} [{image.document.width}×{image.document.height}]" for image in self.project.images]
        selected, accepted = QInputDialog.getItem(self, "Add as sprite", "Project image", choices, 0, False)
        if not accepted:
            return
        image = self.project.images[choices.index(selected)]
        mode, accepted = QInputDialog.getItem(self, "Sprite source", "Source behavior",
                                              ["Linked to image", "Independent copy"], 0, False)
        if not accepted:
            return
        try:
            source = (animation.add_source(image.name, image_id=image.id) if mode == "Linked to image"
                      else animation.add_source(image.name, document=PixelDocument(
                          image.document.width, image.document.height, bytes(image.document.pixels))))
            instance = animation.add_instance(source.id)
        except ValueError as error:
            QMessageBox.warning(self, "Cannot add sprite", str(error))
            return
        self._selected_instance_id = instance.id
        self._animation_edited()

    def import_png_sprite(self) -> None:
        animation = self.project.active_animation
        if animation is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import PNG as sprite", self.last_folder, "PNG images (*.png)")
        if not path:
            return
        try:
            document = load_png(path)
        except PngError as error:
            QMessageBox.warning(self, "Cannot import sprite", str(error))
            return
        placement, accepted = QInputDialog.getItem(self, "Place PNG sprite", "Place in",
                                                    ["Current shot", "New blank shot"], 0, False)
        if not accepted:
            return
        previous_shot_id = animation.active_shot_id
        new_shot = None
        source = None
        try:
            if placement == "New blank shot":
                new_shot = animation.add_shot()
            source = animation.add_source(Path(path).stem, document=document)
            instance = animation.add_instance(source.id, current_shot_only=True)
        except ValueError as error:
            if source is not None:
                animation.sources.remove(source)
            if new_shot is not None:
                animation.delete_shot(new_shot.id)
                animation.active_shot_id = previous_shot_id
            QMessageBox.warning(self, "Cannot import sprite", str(error))
            return
        self._selected_instance_id = instance.id
        self.last_folder = str(Path(path).parent)
        self._animation_edited()
        if new_shot is not None:
            self._adopt_workspace_document()

    def edit_source(self) -> None:
        animation = self.project.active_animation
        current = self.source_list.currentItem()
        if animation is None or current is None:
            return
        source_id = current.data(Qt.ItemDataRole.UserRole)
        source = next(item for item in animation.sources if item.id == source_id)
        if source.document is None:
            QMessageBox.information(self, "Linked source", "Edit this sprite in the Images workspace.")
            self.workspace_tabs.setCurrentIndex(0)
            self.project.set_active(source.image_id)
            self._adopt_workspace_document()
            return
        self.canvas.commit_floating()
        self._editing_source_id = source_id
        self._adopt_workspace_document()

    def edit_shot(self) -> None:
        if self._editing_source_id is not None:
            self.canvas.commit_floating()
            self._editing_source_id = None
            self._adopt_workspace_document()

    def delete_source(self) -> None:
        animation = self.project.active_animation
        current = self.source_list.currentItem()
        if animation is None or current is None:
            return
        source_id = current.data(Qt.ItemDataRole.UserRole)
        source = next(item for item in animation.sources if item.id == source_id)
        references = [item for item in animation.instances if item.source_id == source_id]
        if references:
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Source is in use")
            dialog.setText(f"{len(references)} sprite instance(s) use {source.name}.")
            dialog.addButton("Keep source", QMessageBox.ButtonRole.RejectRole)
            replace = dialog.addButton("Replace with independent copy", QMessageBox.ButtonRole.AcceptRole)
            dialog.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            if dialog.clickedButton() is not replace:
                return
            original = (self.project.image_by_id(source.image_id).document
                        if source.image_id is not None else source.document)
            assert original is not None
            copy = PixelDocument(original.width, original.height, bytes(original.pixels))
            old_id, old_image_id, old_document = source.id, source.image_id, source.document
            source.id = new_id()
            source.image_id = None
            source.document = copy
            for instance in references:
                instance.source_id = source.id
            try:
                animation.validate({image.id for image in self.project.images})
            except ValueError as error:
                source.id, source.image_id, source.document = old_id, old_image_id, old_document
                for instance in references:
                    instance.source_id = old_id
                QMessageBox.warning(self, "Cannot replace source", str(error))
                return
            if self._editing_source_id == old_id:
                self._editing_source_id = source.id
            self._animation_edited()
            if self._editing_source_id == source.id:
                self._adopt_workspace_document()
            return
        animation.sources = [item for item in animation.sources if item.id != source_id]
        if self._editing_source_id == source_id:
            self._editing_source_id = None
            self._adopt_workspace_document()
        self._animation_edited()

    def duplicate_instance(self) -> None:
        animation = self.project.active_animation
        instance = self._selected_instance()
        if animation is None or instance is None:
            return
        if len(animation.instances) >= 256:
            QMessageBox.information(self, "Instance limit", "An animation can have at most 256 instances.")
            return
        duplicate = deepcopy(instance)
        duplicate.id = new_id()
        duplicate.x += 1
        duplicate.y += 1
        animation.instances.append(duplicate)
        self._selected_instance_id = duplicate.id
        self._animation_edited()

    def delete_instance(self) -> None:
        animation = self.project.active_animation
        instance = self._selected_instance()
        if animation and instance:
            animation.instances.remove(instance)
            self._selected_instance_id = None
            self._animation_edited()

    def set_keyframe(self) -> None:
        instance = self._selected_instance()
        if instance is None:
            return
        name = self.key_property.currentText()
        tick = self._play_tick
        instance.keyframe(name, tick, instance.value(name, tick), self.key_easing.currentText())
        self._animation_edited()

    def remove_keyframe(self) -> None:
        instance = self._selected_instance()
        if instance:
            track = instance.tracks.get(self.key_property.currentText())
            if track and track.remove(self._play_tick):
                self._animation_edited()

    def import_apng(self) -> None:
        if len(self.project.animations) >= MAX_ANIMATIONS:
            QMessageBox.information(self, "Animation limit", "A project can contain at most 32 animations.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import APNG", self.last_folder, "Animated PNG (*.png)")
        if not path:
            return
        try:
            animation, error_ms = load_apng(path)
        except AnimationIoError as error:
            QMessageBox.warning(self, "APNG could not be imported", str(error))
            return
        try:
            self.project.attach_animation(animation)
        except ValueError as error:
            QMessageBox.warning(self, "APNG could not be imported", str(error))
            return
        self._selected_instance_id = None
        self.last_folder = str(Path(path).parent)
        self._animation_edited()
        self.workspace_tabs.setCurrentIndex(1)
        self._adopt_workspace_document()
        QMessageBox.information(self, "APNG timing", f"Imported at {animation.fps} FPS. "
                                f"Maximum per-frame delay error: {error_ms:.2f} ms.")

    def _choose_animation_export(self, title: str, suffix: str) -> Path | None:
        animation = self.project.active_animation
        if animation is None:
            return None
        path, _ = QFileDialog.getSaveFileName(self, title,
                                              str(Path(self.last_folder) / f"{animation.name}{suffix}"),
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

    def export_shot_png(self) -> None:
        animation = self.project.active_animation
        destination = self._choose_animation_export("Export composited shot as PNG", ".png")
        if animation is None or destination is None:
            return
        self.canvas.commit_floating()
        try:
            save_png(destination, animation.render(self.project, animation.shot_start(animation.active_shot_id)))
        except (PngError, OSError) as error:
            QMessageBox.warning(self, "Shot could not be exported", str(error))
            return
        self.last_folder = str(destination.parent)

    def export_apng(self) -> None:
        animation = self.project.active_animation
        destination = self._choose_animation_export("Export APNG", ".png")
        if animation is None or destination is None:
            return
        self.canvas.commit_floating()
        if animation.audio:
            QMessageBox.information(self, "APNG has no audio", "The APNG will have no sound. Project audio is kept.")
        try:
            save_apng(destination, animation, self.project)
        except AnimationIoError as error:
            QMessageBox.warning(self, "APNG could not be exported", str(error))
            return
        self.last_folder = str(destination.parent)

    def _refresh_image_list(self) -> None:
        self._refreshing_images = True
        self.image_list.blockSignals(True)
        try:
            self.image_list.clear()
            active_row = 0
            size_column_width = 0
            for index, image in enumerate(self.project.images):
                size = f"[{image.document.width} × {image.document.height}]"
                size_column_width = max(size_column_width,
                                        self.image_list.fontMetrics().horizontalAdvance(size))
                item = QListWidgetItem(f"{image.name} {size}")
                item.setData(Qt.ItemDataRole.UserRole, image.id)
                item.setData(IMAGE_NAME_ROLE, image.name)
                item.setData(IMAGE_SIZE_ROLE, size)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if image.visible else Qt.CheckState.Unchecked)
                item.setToolTip(f"{image.name} — {image.document.width} × {image.document.height} pixels. "
                                "Checked images can appear as onion-skin references")
                self.image_list.addItem(item)
                if image.id == self.project.active_image_id:
                    active_row = index
            self.image_list_delegate.size_column_width = size_column_width
            self.image_list.setCurrentRow(active_row)
            row = self.image_list.currentRow()
            self.image_up_button.setEnabled(row > 0)
            self.image_down_button.setEnabled(0 <= row < self.image_list.count() - 1)
        finally:
            self.image_list.blockSignals(False)
            self._refreshing_images = False

    def _active_image_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if self._refreshing_images or current is None:
            return
        image_id = current.data(Qt.ItemDataRole.UserRole)
        if image_id == self.project.active_image_id:
            return
        self.canvas.commit_floating()
        self.project.set_active(image_id)
        self.image_name = f"{self.project.active_image.name}.png"
        if self.workspace_tabs.currentIndex() == 0:
            self.document = self.project.active_document
            self.canvas.set_document(self.document)
        self._refresh()

    def _image_item_changed(self, item: QListWidgetItem) -> None:
        if self._refreshing_images:
            return
        self.project.set_image_visible(
            item.data(Qt.ItemDataRole.UserRole), item.checkState() == Qt.CheckState.Checked)
        self._refresh()

    def _update_onion_documents(self) -> None:
        documents: list[PixelDocument] = []
        front_documents: list[PixelDocument] = []
        if self.workspace_tabs.currentIndex() == 1 and not self.in_animation:
            self.canvas.set_onion_documents([], 0)
            return
        if self.in_animation:
            animation = self.project.active_animation
            assert animation is not None
            if self.animation_onion.isChecked() and self._editing_source_id is None:
                index = animation.shots.index(animation.active_shot)
                for distance in range(1, self.animation_previous.value() + 1):
                    if index - distance >= 0:
                        shot = animation.shots[index - distance]
                        documents.append(animation.render(self.project, animation.shot_start(shot.id)))
                for distance in range(1, self.animation_next.value() + 1):
                    if index + distance < len(animation.shots):
                        shot = animation.shots[index + distance]
                        front_documents.append(animation.render(self.project, animation.shot_start(shot.id)))
            self.canvas.set_onion_documents(documents, self.animation_past_opacity.value() / 100,
                                            front_documents, "top left",
                                            self.animation_future_opacity.value() / 100,
                                            self._onion_tint(self.animation_past_tint.currentText()),
                                            self._onion_tint(self.animation_future_tint.currentText()))
            return
        if self.onion_enabled.isChecked():
            index = self.project.images.index(self.project.active_image)
            if self.onion_previous.isChecked() and index > 0:
                previous = self.project.images[index - 1]
                if previous.visible:
                    documents.append(previous.document)
            if self.onion_next.isChecked() and index + 1 < len(self.project.images):
                next_image = self.project.images[index + 1]
                if next_image.visible:
                    front_documents.append(next_image.document)
        self.canvas.set_onion_documents(documents, self.onion_opacity.value() / 100,
                                        front_documents, self.onion_alignment.currentText().lower())

    @staticmethod
    def _onion_tint(name: str) -> QColor | None:
        return {"Blue": QColor("#5799FF"), "Red": QColor("#FF6868"),
                "Green": QColor("#66D9A3")}.get(name)

    def _onion_settings_changed(self, *_args) -> None:
        self.settings.onion_enabled = self.onion_enabled.isChecked()
        self.settings.onion_previous = self.onion_previous.isChecked()
        self.settings.onion_next = self.onion_next.isChecked()
        self.settings.onion_opacity = self.onion_opacity.value()
        self.settings.onion_alignment = self.onion_alignment.currentText().lower()
        self._update_onion_documents()
        try:
            save_settings(self.settings)
        except OSError as error:
            self.statusBar().showMessage(f"Onion-skin settings could not be saved: {error}", 5000)

    def add_image(self) -> None:
        image = self.project.add_image()
        self.project.set_active(image.id)
        self._adopt_active_image()

    def rename_image(self) -> None:
        image = self.project.active_image
        name, accepted = QInputDialog.getText(self, "Rename image", "Image name", text=image.name)
        if accepted and name.strip():
            try:
                self.project.rename_image(image.id, name)
            except ValueError as error:
                QMessageBox.warning(self, "Image could not be renamed", str(error))
                return
            self.image_name = f"{self.project.active_image.name}.png"
            self._refresh()

    def duplicate_image(self) -> None:
        self.canvas.commit_floating()
        self.project.duplicate_image()
        self._adopt_active_image()

    def delete_image(self) -> None:
        self.canvas.commit_floating()
        image = self.project.active_image
        links = [source for animation in self.project.animations for source in animation.sources
                 if source.image_id == image.id]
        if links:
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Image is used by sprites")
            dialog.setText(f"{image.name} is linked by {len(links)} sprite source(s).")
            keep = dialog.addButton("Keep image", QMessageBox.ButtonRole.RejectRole)
            copy = dialog.addButton("Make independent copies and delete", QMessageBox.ButtonRole.AcceptRole)
            dialog.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            if dialog.clickedButton() is not copy:
                return
            projected = (sum(animation_artwork_bytes(item) for item in self.project.animations) +
                         len(links) * len(image.document.pixels))
            if projected > MAX_PROJECT_ANIMATION_RGBA_BYTES:
                QMessageBox.warning(self, "Image not deleted",
                                    "Converting these links would exceed the 1 GiB animation artwork limit.")
                return
            for source in links:
                source.document = PixelDocument(image.document.width, image.document.height,
                                                bytes(image.document.pixels))
                source.image_id = None
        try:
            self.project.delete_image()
        except ValueError as error:
            QMessageBox.information(self, "Image not deleted", str(error))
            return
        self._adopt_active_image()
        if links:
            self._animation_edited()

    def move_image(self, offset: int) -> None:
        if self.project.move_image(self.project.active_image_id, offset):
            self._refresh()

    def center_image(self) -> None:
        self.align_image("center", "center")

    def align_image(self, horizontal: str, vertical: str) -> None:
        self.canvas.clear_selection()
        if self.document.align_image(horizontal, vertical):
            self._refresh()
            message = ("Active image centered" if (horizontal, vertical) == ("center", "center")
                       else f"Active image aligned {vertical} {horizontal}")
            self.statusBar().showMessage(message, 2500)
        else:
            position = "centered" if (horizontal, vertical) == ("center", "center") else f"aligned {vertical} {horizontal}"
            self.statusBar().showMessage(f"Active image is empty or already {position}", 2500)

    def _adopt_active_image(self) -> None:
        self.image_name = f"{self.project.active_image.name}.png"
        if self.workspace_tabs.currentIndex() == 0:
            self.document = self.project.active_document
            self.canvas.set_document(self.document)
        self._refresh()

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
        self.project_open_button.setToolTip("Open Project " + self._shortcut_text("open"))
        self.project_save_button.setToolTip("Save Project " + self._shortcut_text("save"))
        self.open_button.setToolTip("Import PNG images as new project images")
        self.save_button.setToolTip("Export the active image as PNG")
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
        self._style_tool_buttons()
        self.statusBar().showMessage(f"{TOOL_INFO[tool].label} selected", 2500)
        self.canvas.setFocus()

    def _set_stroke_size(self, size: int) -> None:
        self.canvas.stroke_size = size
        self.canvas.update()

    def _style_tool_buttons(self) -> None:
        accent = self.settings.accent
        for tool, button in self.tool_buttons.items():
            button.setStyleSheet(
                f"QToolButton {{ border: 2px solid {accent}; border-radius: 4px; font-weight: bold; }}"
                if button.isChecked() else ""
            )

    def _style_zoom_controls(self, dark: bool) -> None:
        border = "#55555F" if dark else "#BFC0C9"
        background = "#35353C" if dark else "#E8E8EE"
        hover = "#464650" if dark else "#F5F5F8"
        pressed = "#25252B" if dark else "#D5D5DE"
        text = "#F5F5F7" if dark else "#202026"
        self.zoom_controls.setStyleSheet(
            f"QToolButton {{ border: 1px solid {border}; border-radius: 0; "
            f"background: {background}; color: {text}; }}"
            f"QToolButton:hover {{ background: {hover}; }}"
            f"QToolButton:pressed {{ background: {pressed}; }}"
            "QToolButton#zoomOut { border-top-left-radius: 5px; border-bottom-left-radius: 5px; }"
            "QToolButton#zoomFit, QToolButton#zoomIn { border-left: 0; }"
            "QToolButton#zoomIn { border-top-right-radius: 5px; border-bottom-right-radius: 5px; }"
        )

    def _apply_appearance(self) -> None:
        dark = apply_palette(self.settings)
        for section in self.sections.values():
            section.set_accent(self.settings.accent, dark)
        disabled_background = "#303035" if dark else "#E5E5E9"
        disabled_border = "#45454B" if dark else "#D0D0D5"
        disabled_text = "#777780" if dark else "#8A8A91"
        for button in self.animation_selection_buttons:
            button.setStyleSheet(
                f"QPushButton:disabled {{ background-color: {disabled_background}; "
                f"border: 1px solid {disabled_border}; color: {disabled_text}; }}"
            )
        self._style_zoom_controls(dark)
        self._refresh_asset_icons(dark)
        self._style_tool_buttons()
        self._refresh_color_button()
        self.canvas.update()

    def _refresh_asset_icons(self, dark: bool) -> None:
        accent = QColor(self.settings.accent)
        for tool, button in self.tool_buttons.items():
            self._set_accent_button_icon(button, TOOL_INFO[tool].icon, accent, 22)
        for name, button in (
            ("zoom_out", self.zoom_out_button), ("fit", self.fit_button),
            ("zoom_in", self.zoom_in_button),
        ):
            self._set_accent_button_icon(button, CONTROL_ICONS[name], accent, 16)
        self._set_accent_button_icon(self.settings_button, CONTROL_ICONS["settings"], accent, 24)
        apply_window_icon(self, self.settings, dark)

    @staticmethod
    def _set_accent_button_icon(button: QToolButton, filename: str, accent: QColor, size: int) -> None:
        icon_path = asset_path(filename)
        pixmap = recolor_accent_pixels(QPixmap(str(icon_path)), accent) if icon_path.is_file() else QPixmap()
        if pixmap.isNull():
            button.setIcon(QIcon())
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            return
        scaled = pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.FastTransformation)
        button.setIcon(QIcon(scaled))
        button.setIconSize(QSize(size, size))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

    def _system_appearance_changed(self, *_args) -> None:
        if self.settings.appearance == "System":
            self._apply_appearance()

    def _refresh_color_button(self) -> None:
        color = self.active_color
        self.color_button.setText(color_to_hex(color))
        self.color_button.setStyleSheet(f"background-color: rgb({color[0]}, {color[1]}, {color[2]}); color: #111; font-weight: bold;")
        self.color_button.setToolTip("Current drawing color " + color_to_hex(color))

    def _refresh(self) -> None:
        animation = self.project.active_animation if self.in_animation else None
        if animation is not None:
            self._play_tick = max(0, min(self._play_tick, animation.total_ticks - 1))
            if self._hover_tick is not None and not 0 <= self._hover_tick < animation.total_ticks:
                self._hover_tick = None
        empty_animation = self.workspace_tabs.currentIndex() == 1 and animation is None
        context = (f" · {animation.name} / " +
                   (f"source {self._editing_source_id[:8]}" if self._editing_source_id else
                    f"shot {animation.shots.index(animation.active_shot) + 1}") if animation else "")
        self.setWindowTitle(f"{'*' if self.project.dirty else ''}{self.project.name}{context} - 5graft")
        self.dimensions.setText("No animation selected" if empty_animation else
                                f"{self.document.width} x {self.document.height}")
        resize_label = "Resize Animation" if self.workspace_tabs.currentIndex() == 1 else "Resize Image"
        self.resize_button.setText(resize_label)
        self.resize_button.setAccessibleName(resize_label)
        self.resize_button.setEnabled(not empty_animation)
        self.undo_button.setEnabled(bool(self._animation_undo) if animation else self.document.can_undo)
        self.redo_button.setEnabled(bool(self._animation_redo) if animation else self.document.can_redo)
        self._update_zoom_label(self.canvas.zoom)
        self._refresh_color_button()
        preview = QPixmap(96, 96)
        preview.fill(QColor("#DBDBDF"))
        painter = QPainter(preview)
        image = image_for(animation.render(self.project, self._play_tick)
                          if animation and self._editing_source_id is None else self.document)
        scaled = image.scaled(92, 92, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
        painter.drawImage((96 - scaled.width()) // 2, (96 - scaled.height()) // 2, scaled)
        painter.end()
        if empty_animation:
            self.preview.clear()
        else:
            self.preview.setPixmap(preview)
        self._refresh_image_list()
        self._refresh_animation_ui()
        self._update_onion_documents()
        self.canvas.update()
        self._refresh_selection_actions()

    def _refresh_selection_actions(self) -> None:
        selected = self.canvas.selection is not None
        self.copy_selection_button.setEnabled(selected)
        self.paste_selection_button.setEnabled(self.canvas._clipboard is not None and
                                               self.canvas_stack.currentWidget() is self.canvas)
        self.delete_selection_button.setEnabled(selected)
        self.flip_horizontal_button.setEnabled(selected)
        self.flip_vertical_button.setEnabled(selected)

    def delete_selection(self) -> None:
        self.canvas.delete_selection()

    def flip_selection_horizontal(self) -> None:
        self.canvas.flip_selection(horizontal=True)

    def flip_selection_vertical(self) -> None:
        self.canvas.flip_selection(horizontal=False)

    def copy_selection(self) -> None:
        if self.canvas.copy_selection():
            self._refresh_selection_actions()
            self.statusBar().showMessage("Selection copied", 2500)

    def paste_selection(self) -> None:
        if self.canvas._clipboard is not None and self.canvas.tool != "select":
            self.select_tool("select")
        if self.canvas.paste_selection():
            self.statusBar().showMessage("Drag to place; Enter confirms, Escape cancels", 4500)
        else:
            self.statusBar().showMessage("Copied selection does not fit on this canvas", 3500)

    def _zoom_in(self) -> None:
        self.canvas.zoom_in()

    def _zoom_out(self) -> None:
        self.canvas.zoom_out()

    def _fit(self) -> None:
        self.canvas.fit_to_window()

    def _update_zoom_label(self, zoom: float) -> None:
        self.zoom_label.setText(f"{round(zoom * 100)}%")

    def undo(self) -> None:
        if self.canvas.has_floating_selection:
            self.canvas.clear_selection(commit_floating=False)
            return
        if self.in_animation:
            self._restore_animation_history(self._animation_undo, self._animation_redo)
        else:
            self._restore_history(self.document.undo)

    def redo(self) -> None:
        if self.canvas.has_floating_selection:
            return
        if self.in_animation:
            self._restore_animation_history(self._animation_redo, self._animation_undo)
        else:
            self._restore_history(self.document.redo)

    def _restore_animation_history(self, source: list, destination: list) -> None:
        if not source:
            return
        self.stop_playback()
        destination.append(self._animation_state())
        self.project.animations, self.project.active_animation_id = source.pop()
        self._selected_instance_id = None
        self._adopt_workspace_document()

    def _restore_history(self, operation: Callable[[], bool]) -> None:
        old_size = self.document.width, self.document.height
        if operation():
            self.canvas.clear_selection()
            if (self.document.width, self.document.height) != old_size:
                self.canvas.document_resized()
            self._refresh()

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
        save_button = box.addButton("Save Project", QMessageBox.ButtonRole.AcceptRole)
        discard_button = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(save_button)
        box.exec()
        if box.clickedButton() is save_button:
            return self.save_project()
        return box.clickedButton() is discard_button

    def new_canvas(self) -> None:
        """Compatibility alias for the former single-canvas action."""
        self.new_project()

    def new_project(self) -> None:
        if not self._confirm_unsaved():
            return
        name, accepted = QInputDialog.getText(self, "New project", "Project name", text="Untitled")
        if not accepted or not name.strip():
            return
        dialog = CanvasSizeDialog("New project size", DEFAULT_SIZE, DEFAULT_SIZE, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        project = Project.create(name.strip(), dialog.width_input.value(), dialog.height_input.value())
        suggested = Path(self.settings.project_folder) / f"{name.strip()}.5graft"
        path = self._choose_project_save_path(suggested, allow_current=False)
        if path is None:
            return
        try:
            save_project(path, project)
        except ProjectError as error:
            QMessageBox.warning(self, "Project could not be created", str(error))
            return
        self._replace_project(project, path)

    def open_project_dialog(self) -> None:
        if not self._confirm_unsaved():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Project", self.settings.project_folder, "5graft projects (*.5graft)")
        if not path:
            return
        try:
            project = load_project(path)
        except ProjectError as error:
            QMessageBox.warning(self, "Project could not be opened", str(error))
            return
        self._replace_project(project, Path(path))

    def _replace_project(self, project: Project, path: Path | None) -> None:
        self.project = project
        self.project_path = path
        self.document = project.active_document
        self._animation_undo.clear()
        self._animation_redo.clear()
        self._animation_checkpoint = self._animation_state()
        self._editing_source_id = None
        self._selected_instance_id = None
        self.image_name = f"{project.active_image.name}.png"
        if path is not None:
            self.last_folder = str(path.parent)
            self.settings.project_folder = str(path.parent)
            self._save_settings_quietly()
        self.workspace_tabs.setCurrentIndex(1 if project.active_animation_id else 0)
        self._adopt_workspace_document()

    def _choose_project_save_path(self, suggestion: Path | None = None,
                                  *, allow_current: bool = True) -> Path | None:
        suggested = suggestion or Path(self.settings.project_folder) / f"{self.project.name}.5graft"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Project", str(suggested), "5graft projects (*.5graft)")
        if not path:
            return None
        destination = Path(path)
        if destination.suffix.lower() != ".5graft":
            destination = destination.with_name(destination.name + ".5graft")
        if destination.exists() and (not allow_current or destination != self.project_path):
            choice = QMessageBox.question(
                self, "Replace project?", f"Replace {destination.name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if choice != QMessageBox.StandardButton.Yes:
                return None
        return destination

    def save_project(self) -> bool:
        self.canvas.commit_floating()
        if self.project_path is None:
            return self.save_project_as()
        try:
            save_project(self.project_path, self.project)
        except ProjectError as error:
            QMessageBox.warning(self, "Project could not be saved", str(error))
            return False
        self._animation_checkpoint = self._animation_state()
        self._refresh()
        return True

    def save_project_as(self) -> bool:
        self.canvas.commit_floating()
        destination = self._choose_project_save_path()
        if destination is None:
            return False
        try:
            save_project(destination, self.project)
        except ProjectError as error:
            QMessageBox.warning(self, "Project could not be saved", str(error))
            return False
        self.project_path = destination
        self.settings.project_folder = str(destination.parent)
        self.last_folder = str(destination.parent)
        self._save_settings_quietly()
        self._animation_checkpoint = self._animation_state()
        self._refresh()
        return True

    def resize_canvas(self) -> None:
        if self.workspace_tabs.currentIndex() == 1:
            self.resize_animation_stage()
            return
        dialog = CanvasResizeDialog(self.project.width, self.project.height, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.canvas.commit_floating()
        if self.project.resize_canvas(dialog.width_input.value(), dialog.height_input.value()):
            self.canvas.document_resized()
            self._refresh()

    def open_png(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import PNG Images", self.last_folder, "PNG images (*.png)"
        )
        if not paths:
            return
        available_slots = MAX_IMAGES - len(self.project.images)
        if len(paths) > available_slots:
            QMessageBox.warning(
                self, "Too many images selected",
                f"This project can add {available_slots} more image(s). "
                f"Select no more than {available_slots} PNG files.",
            )
            return

        imported: list[tuple[Path, PixelDocument]] = []
        for selected_path in paths:
            path = Path(selected_path)
            try:
                document = load_png(path)
            except PngError as error:
                QMessageBox.warning(
                    self, "PNG images could not be imported", f"{path.name}: {error}"
                )
                return
            imported.append((path, document))

        self.canvas.commit_floating()
        for path, document in imported:
            self.project.add_image(path.stem, document, make_active=False)
        self.project.set_active(self.project.images[-1].id)
        self.last_folder = str(imported[0][0].parent)
        self._adopt_active_image()

    def save_png_dialog(self) -> bool:
        suggestion = str(Path(self.last_folder) / self.image_name)
        path, _ = QFileDialog.getSaveFileName(self, "Save PNG", suggestion, "PNG images (*.png)")
        if not path:
            return False
        if Path(path).suffix.lower() != ".png":
            path += ".png"
        if Path(path).exists():
            choice = QMessageBox.question(self, "Replace PNG?", f"Replace {Path(path).name}?",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if choice != QMessageBox.StandardButton.Yes:
                return False
        self.canvas.commit_floating()
        try:
            save_png(path, self.project.active_document)
        except (PngError, OSError) as error:
            QMessageBox.warning(self, "PNG could not be saved", str(error))
            return False
        self.image_name = Path(path).name
        self.last_folder = str(Path(path).parent)
        self._refresh()
        return True

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.settings = dialog.draft
            for key, section in self.sections.items():
                section.set_expanded(self.settings.section_expanded[key])
            if self.project_browser is not None:
                self.project_browser.settings = self.settings
            self.canvas.grid_enabled = self.settings.grid_enabled
            self.canvas.rotation_snap_enabled = self.settings.rotation_snap_enabled
            self.canvas.rotation_snap_range = self.settings.rotation_snap_range
            self.canvas.rotation_handle_placement = self.settings.rotation_handle_placement
            controls = (self.onion_enabled, self.onion_previous, self.onion_next,
                        self.onion_opacity, self.onion_alignment)
            for control in controls:
                control.blockSignals(True)
            self.onion_enabled.setChecked(self.settings.onion_enabled)
            self.onion_previous.setChecked(self.settings.onion_previous)
            self.onion_next.setChecked(self.settings.onion_next)
            self.onion_opacity.setValue(self.settings.onion_opacity)
            self.onion_alignment.setCurrentText(self.settings.onion_alignment.title())
            for control in controls:
                control.blockSignals(False)
            self._bind_shortcuts()
            self._apply_appearance()
            self._refresh()

    def return_to_browser(self) -> None:
        if self.project_browser is None:
            self.statusBar().showMessage("The project browser is available when 5graft starts normally.", 4000)
            return
        if not self._confirm_unsaved():
            return
        self._closing_to_browser = True
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt method
        if self._closing_to_browser or self._confirm_unsaved():
            event.accept()
            self.stop_playback()
            self._audio_player.setSource(QUrl())
            if self._audio_temp_path is not None:
                try:
                    self._audio_temp_path.unlink()
                except OSError:
                    pass
                self._audio_temp_path = None
            if self.project_browser is not None:
                self.project_browser.editor_closed()
        else:
            event.ignore()
