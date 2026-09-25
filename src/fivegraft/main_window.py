"""Editor window, native dialogs, appearance, and settings UI."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QKeySequence, QPalette, QPixmap, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QMainWindow,
    QMessageBox, QPushButton, QDoubleSpinBox, QSpinBox, QToolButton, QVBoxLayout, QWidget,
    QInputDialog, QListWidget, QListWidgetItem, QSlider, QGroupBox, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem,
)

from .canvas import CanvasWidget, DEFAULT_DRAW_COLOR, GRID_ZOOM_THRESHOLD, image_for
from .appearance import apply_palette, apply_window_icon
from .color_picker import ColorPicker, color_to_hex, parse_hex
from .model import DEFAULT_SIZE, MAX_SIZE, PixelDocument, RGBA
from .png_io import PngError, load_png, save_png
from .project import MAX_IMAGES, Project
from .project_io import ProjectError, load_project, save_project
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
        color_role = (QPalette.ColorRole.HighlightedText if
                      display.state & QStyle.StateFlag.State_Selected else QPalette.ColorRole.Text)
        painter.setPen(display.palette.color(color_role))
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         display.fontMetrics.elidedText(name, Qt.TextElideMode.ElideRight,
                                                        name_rect.width()))
        painter.drawText(size_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         size)
        painter.restore()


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
        self.active_color: RGBA = DEFAULT_DRAW_COLOR
        self.image_name = f"{self.project.active_image.name}.png"
        self.last_folder = str(self.project_path.parent if self.project_path else Path(self.settings.project_folder))
        self._shortcuts: list[QShortcut] = []
        self._closing_to_browser = False
        self._refreshing_images = False
        self._build_ui()
        self._bind_shortcuts()
        self._apply_appearance()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._system_appearance_changed)
        self._refresh()
        self.resize(1260, 730)
        self.setMinimumSize(720, 480)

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
            ("Save As", self.save_project_as), ("Resize Canvas", self.resize_canvas),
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
        rail = QVBoxLayout()
        rail.setSpacing(6)
        body.addLayout(rail)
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
        rail.addSpacing(40)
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
        rail.addLayout(selection_controls)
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
        rail.addLayout(selection_edits)
        rail.addStretch()
        self.canvas = CanvasWidget(self.document)
        self.stroke_size_spin.valueChanged.connect(self._set_stroke_size)
        self.canvas.grid_enabled = self.settings.grid_enabled
        self.canvas.rotation_snap_enabled = self.settings.rotation_snap_enabled
        self.canvas.rotation_snap_range = self.settings.rotation_snap_range
        self.canvas.rotation_handle_placement = self.settings.rotation_handle_placement
        self.canvas.edited.connect(self._refresh)
        self.canvas.color_picked.connect(self._picked_color)
        self.canvas.zoom_changed.connect(self._update_zoom_label)
        self.canvas.selection_changed.connect(self._refresh_selection_actions)
        self.canvas.operation_rejected.connect(lambda message: self.statusBar().showMessage(message, 3500))
        body.addWidget(self.canvas, 1)
        self._build_image_panel(body)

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

        alignment_group = QGroupBox("Align image")
        self.image_alignment_layout = QGridLayout(alignment_group)
        self.image_alignment_layout.setSpacing(3)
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
        layout.addWidget(alignment_group)

        onion_group = QGroupBox("Onion skin")
        onion_layout = QVBoxLayout(onion_group)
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
        layout.addWidget(onion_group)
        body.addWidget(panel)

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
        self.document = self.project.active_document
        self.image_name = f"{self.project.active_image.name}.png"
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
        try:
            self.project.delete_image()
        except ValueError as error:
            QMessageBox.information(self, "Image not deleted", str(error))
            return
        self._adopt_active_image()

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
        self.document = self.project.active_document
        self.image_name = f"{self.project.active_image.name}.png"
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
        self.setWindowTitle(f"{'*' if self.project.dirty else ''}{self.project.name} - 5graft")
        self.dimensions.setText(f"{self.project.width} x {self.project.height}")
        self.undo_button.setEnabled(self.document.can_undo)
        self.redo_button.setEnabled(self.document.can_redo)
        self._update_zoom_label(self.canvas.zoom)
        self._refresh_color_button()
        preview = QPixmap(96, 96)
        preview.fill(QColor("#DBDBDF"))
        painter = QPainter(preview)
        image = image_for(self.document)
        scaled = image.scaled(92, 92, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
        painter.drawImage((96 - scaled.width()) // 2, (96 - scaled.height()) // 2, scaled)
        painter.end()
        self.preview.setPixmap(preview)
        self._refresh_image_list()
        self._update_onion_documents()
        self.canvas.update()
        self._refresh_selection_actions()

    def _refresh_selection_actions(self) -> None:
        selected = self.canvas.selection is not None
        self.copy_selection_button.setEnabled(selected)
        self.paste_selection_button.setEnabled(self.canvas._clipboard is not None)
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
        self._restore_history(self.document.undo)

    def redo(self) -> None:
        if self.canvas.has_floating_selection:
            return
        self._restore_history(self.document.redo)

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
        self.image_name = f"{project.active_image.name}.png"
        if path is not None:
            self.last_folder = str(path.parent)
            self.settings.project_folder = str(path.parent)
            self._save_settings_quietly()
        self.canvas.set_document(self.document)
        self._refresh()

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
        self._refresh()
        return True

    def resize_canvas(self) -> None:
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
            save_png(path, self.document)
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
            if self.project_browser is not None:
                self.project_browser.editor_closed()
        else:
            event.ignore()
