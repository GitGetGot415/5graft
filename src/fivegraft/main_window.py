"""Editor window, native dialogs, appearance, and settings UI."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSignalBlocker, QRect, QSize, Qt, QTimer, QElapsedTimer
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QKeySequence, QPixmap, QPainter, QPalette, QShortcut, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QMainWindow,
    QMessageBox, QPushButton, QDoubleSpinBox, QSpinBox, QToolButton, QVBoxLayout, QWidget,
    QInputDialog, QLineEdit, QSlider, QStyleFactory,
    QMenu, QScrollArea, QSplitter, QTabWidget,
    QColorDialog, QSizePolicy, QRadioButton,
)

from .canvas import CanvasWidget, StagePreviewWidget, GRID_ZOOM_THRESHOLD, image_for
from .frame_browser import CostumeBrowser
from .sprite_browser import SpriteBrowser
from .appearance import (appearance_colors, appearance_options, apply_palette, apply_window_icon,
                         color_from_hex, css_color, contrast_text, surface_colors)
from .color_picker import ColorPicker, color_to_hex, parse_hex
from .block_registry import CATEGORIES
from .model import DEFAULT_SIZE, DEFAULT_STAGE_SIZE, MAX_SIZE, PixelDocument, RGBA
from .menu_button import MenuButton
from .loading_ui import LoadingDialog, loading_screen, run_loading
from .png_io import PngError, save_png
from .project import Project
from .timeline_ui import TimelineMixin
from .project_io import ProjectError, load_project, save_project
from .resources import accent_asset_pixmap, asset_path, recolor_accent_pixels
from .settings import (ACTION_LABELS, BLOCK_TRAY_MODES, DEFAULT_TOOL_SHORTCUTS, MAX_ROTATION_SNAP_RANGE, RECENT_COLOR_LIMIT,
                       AppSettings, default_block_colors, default_shortcuts, load_settings, save_settings,
                       shortcut_conflict, validated_block_colors)
from .tools import TOOL_INFO, TOOLS
from .text_ui import TextDialog

CONTROL_ICONS = {
    "zoom_out": "-.png",
    "fit": "Fit.png",
    "zoom_in": "+.png",
    "settings": "Settings.png",
}


ZOOM_BUTTON_SIZE = 30


def _fit_costume(document: PixelDocument, width: int, height: int) -> PixelDocument:
    """Copy a PNG into a costume, aligned at the top left."""
    pixels = bytearray(width * height * 4)
    row_width = min(width, document.width) * 4
    for y in range(min(height, document.height)):
        source = y * document.width * 4
        target = y * width * 4
        pixels[target:target + row_width] = document.pixels[source:source + row_width]
    return PixelDocument(width, height, pixels)


def _canvas_resize_preview(image: QImage, width: int, height: int,
                           crop_bounds: tuple[int, int, int, int] | None = None) -> QPixmap:
    """Show the proposed canvas and the pixels it will contain."""
    source = image
    if crop_bounds is not None:
        left, top, right, bottom = crop_bounds
        source = image.copy(QRect(left, top, right - left + 1, bottom - top + 1))
        scale = min(220 / width, 155 / height)
    else:
        scale = min(220 / max(width, image.width()), 155 / max(height, image.height()))
    target_width = max(1, round(width * scale))
    target_height = max(1, round(height * scale))
    pixmap = QPixmap(240, 175)
    pixmap.fill(QColor("#777777"))
    painter = QPainter(pixmap)
    target = QRect(10, 10, target_width, target_height)
    painter.fillRect(target, QColor("#D0D0D0"))
    painter.setClipRect(target)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    painter.drawImage(QRect(10, 10, max(1, round(source.width() * scale)),
                            max(1, round(source.height() * scale))), source)
    painter.setClipping(False)
    shrinking = crop_bounds is not None or width < image.width() or height < image.height()
    painter.setPen(QPen(QColor("#EE7777" if shrinking else "#77DDAA"), 2))
    painter.drawRect(target)
    painter.end()
    return pixmap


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
    def __init__(self, width: int, height: int, parent: QWidget | None = None,
                 *, crop_document: PixelDocument | None = None,
                 crop_bounds: tuple[int, int, int, int] | None = None,
                 explanation: str | None = None,
                 canvas_document: PixelDocument | None = None,
                 preview_document: Callable[[int, int], PixelDocument] | None = None):
        super().__init__(
            "Resize canvas", width, height, parent,
            explanation or ("Manual resizing keeps pixels anchored at the top-left without scaling. "
                            "Growing adds transparency; shrinking crops the right or bottom edge."),
        )
        self.crop_to_content_checkbox: QCheckBox | None = None
        if crop_document is not None:
            checkbox = QCheckBox("Crop to visible pixels (minimum size)")
            checkbox.setAccessibleName("Crop sprite costumes to visible pixels")
            checkbox.setToolTip("Crop all costumes to their shared visible bounds. "
                               "A fully transparent image becomes 1 x 1.")
            self.layout().insertWidget(self.layout().count() - 1, checkbox)
            self.crop_to_content_checkbox = checkbox
            self.preview_label = QLabel()
            self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.preview_label.setAccessibleName("Sprite canvas resize crop and padding preview")
            self.preview_label.setToolTip("Selected costume preview; all costumes use the same crop")
            self.layout().insertWidget(self.layout().count() - 1, self.preview_label)
            current_image = image_for(crop_document)
            effective_bounds = crop_bounds if crop_bounds is not None else crop_document.visible_bounds()
            manual_size = (width, height)

            def toggle_crop(checked: bool) -> None:
                nonlocal manual_size
                if checked:
                    manual_size = (self.width_input.value(), self.height_input.value())
                    bounds = effective_bounds
                    crop_width, crop_height = ((1, 1) if bounds is None else
                                               (bounds[2] - bounds[0] + 1, bounds[3] - bounds[1] + 1))
                    self.width_input.setValue(crop_width)
                    self.height_input.setValue(crop_height)
                else:
                    self.width_input.setValue(manual_size[0])
                    self.height_input.setValue(manual_size[1])
                self.width_input.setEnabled(not checked)
                self.height_input.setEnabled(not checked)

            checkbox.toggled.connect(toggle_crop)

            def update_preview() -> None:
                bounds = effective_bounds if checkbox.isChecked() else None
                if checkbox.isChecked() and bounds is None:
                    bounds = (0, 0, 0, 0)
                image = current_image
                if not checkbox.isChecked() and preview_document is not None:
                    image = image_for(preview_document(self.width_input.value(), self.height_input.value()))
                self.preview_label.setPixmap(_canvas_resize_preview(
                    image, self.width_input.value(), self.height_input.value(), bounds))

            self.width_input.valueChanged.connect(update_preview)
            self.height_input.valueChanged.connect(update_preview)
            checkbox.toggled.connect(update_preview)
            update_preview()
        elif canvas_document is not None:
            self.preview_label = QLabel()
            self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.preview_label.setAccessibleName("Stage resize and padding preview" if preview_document is not None
                                                 else "Canvas resize crop and padding preview")
            if preview_document is None:
                self.preview_label.setToolTip("Selected costume after resizing; all costumes will be resized on OK")
            self.layout().insertWidget(self.layout().count() - 1, self.preview_label)
            current_image = image_for(canvas_document)

            def update_canvas_preview() -> None:
                image = (image_for(preview_document(self.width_input.value(), self.height_input.value()))
                         if preview_document is not None else current_image)
                self.preview_label.setPixmap(_canvas_resize_preview(
                    image, self.width_input.value(), self.height_input.value()))

            self.width_input.valueChanged.connect(update_canvas_preview)
            self.height_input.valueChanged.connect(update_canvas_preview)
            update_canvas_preview()


class CustomAppearanceDialog(QDialog):
    """Edit a draft of the Custom interface and block category colors."""

    COLOR_LABELS = (("background", "Background color"), ("primary", "Primary color"),
                    ("secondary", "Secondary color"), ("text", "Text color"),
                    ("block_text", "Block text color"))

    def __init__(self, settings: AppSettings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Custom appearance")
        self.draft = deepcopy(settings)
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        self.color_scroll = scroll
        scroll.setWidgetResizable(True)
        content = QWidget()
        form = QFormLayout(content)
        self.color_form = form
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.color_buttons: dict[str, QPushButton] = {}
        for name, label in self.COLOR_LABELS:
            button = QPushButton()
            button.setAccessibleName(f"Choose {label.lower()}")
            button.clicked.connect(lambda checked=False, key=name: self._choose_interface_color(key))
            self.color_buttons[name] = button
            form.addRow(label, button)
        self.category_groups: dict[str, QButtonGroup] = {}
        self.category_color_buttons: dict[str, QPushButton] = {}
        for name in CATEGORIES:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            group = QButtonGroup(row)
            self.category_groups[name] = group
            for source, label in (("primary", "Primary color"), ("secondary", "Secondary color"),
                                  ("custom", "Custom")):
                option = QRadioButton(label)
                option.setAccessibleName(f"{name} blocks: {label.lower()}")
                option.setProperty("color_source", source)
                group.addButton(option)
                row_layout.addWidget(option)
                option.toggled.connect(lambda checked, key=name, value=source:
                                       self._category_source_changed(key, value) if checked else None)
            button = QPushButton()
            button.setAccessibleName(f"Choose {name.lower()} block color")
            button.clicked.connect(lambda checked=False, key=name: self._choose_category_color(key))
            self.category_color_buttons[name] = button
            button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            row_layout.addWidget(button)
            row_layout.addStretch()
            form.addRow(f"{name} blocks", row)
        transfer = QHBoxLayout()
        self.import_colors = QPushButton("Import custom colors")
        self.export_colors = QPushButton("Export custom colors")
        self.import_colors.clicked.connect(self._import_custom_colors)
        self.export_colors.clicked.connect(self._export_custom_colors)
        transfer.addWidget(self.import_colors)
        transfer.addWidget(self.export_colors)
        layout.addLayout(transfer)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._refresh_colors()
        self.resize(self.minimumWidth(), 620)

    def _fit_editor_width(self):
        # Reserve the swatch even while hidden, so choosing Custom stays on one row.
        form = self.color_form
        label_width = max(form.itemAt(i, QFormLayout.ItemRole.LabelRole).widget().sizeHint().width()
                          for i in range(form.rowCount()))
        field_width = max(button.sizeHint().width() for button in self.color_buttons.values())
        for name, group in self.category_groups.items():
            row = self.category_color_buttons[name].parentWidget().layout()
            widgets = [*group.buttons(), self.category_color_buttons[name]]
            field_width = max(field_width, sum(w.sizeHint().width() for w in widgets)
                              + row.spacing() * (len(widgets) - 1))
        margins = form.contentsMargins()
        outer = self.layout().contentsMargins()
        width = (label_width + form.horizontalSpacing() + field_width + margins.left() + margins.right()
                 + outer.left() + outer.right() + 2 * self.color_scroll.frameWidth()
                 + self.color_scroll.verticalScrollBar().sizeHint().width())
        self.setMinimumWidth(max(width, self.layout().minimumSize().width()))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange, QEvent.Type.StyleChange):
            if hasattr(self, "category_color_buttons"):
                QTimer.singleShot(0, self._fit_editor_width)

    def _refresh_colors(self) -> None:
        swatches = [(button, getattr(self.draft, f"custom_{name}"))
                    for name, button in self.color_buttons.items()]
        for name, group in self.category_groups.items():
            entry = self.draft.custom_block_colors[name]
            for option in group.buttons():
                with QSignalBlocker(option):
                    option.setChecked(option.property("color_source") == entry["source"])
            button = self.category_color_buttons[name]
            button.setVisible(entry["source"] == "custom")
            swatches.append((button, entry["color"]))
        for button, value in swatches:
            color = color_from_hex(value)
            button.setText(value)
            button.setStyleSheet(f"background-color: {css_color(color)}; "
                                 f"color: {contrast_text(color, self.palette().color(QPalette.ColorRole.Window)).name()}; "
                                 "font-weight: bold;")
        self._fit_editor_width()

    def _category_source_changed(self, name: str, source: str) -> None:
        self.draft.custom_block_colors[name]["source"] = source
        self.category_color_buttons[name].setVisible(source == "custom")

    def _choose_category_color(self, name: str) -> None:
        chosen = parse_hex(self.draft.custom_block_colors[name]["color"], 255)
        assert chosen is not None
        picker = ColorPicker(chosen, self.draft.recent_colors, self)
        result = picker.exec()
        self.draft.recent_colors = picker.recent_colors
        if result == QDialog.DialogCode.Accepted:
            self.draft.custom_block_colors[name]["color"] = color_to_hex(picker.current)
            self._refresh_colors()

    def _choose_interface_color(self, name: str) -> None:
        chosen = parse_hex(getattr(self.draft, f"custom_{name}"), 255)
        assert chosen is not None
        picker = ColorPicker(chosen, self.draft.recent_colors, self)
        result = picker.exec()
        self.draft.recent_colors = picker.recent_colors
        if result == QDialog.DialogCode.Accepted:
            setattr(self.draft, f"custom_{name}", color_to_hex(picker.current))
            self._refresh_colors()

    def _import_custom_colors(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import custom colors", "", "JSON files (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            names = tuple(name for name, _ in self.COLOR_LABELS)
            if not isinstance(data, dict) or set(data) != {*names, "block_colors"} or any(
                    not isinstance(data[name], str) or parse_hex(data[name], 255) is None for name in names):
                raise ValueError("Expected interface hex colors and block_colors category choices.")
            block_colors = validated_block_colors(data["block_colors"])
            if block_colors is None:
                raise ValueError("Expected a primary, secondary, or custom source and hex color for every block category.")
        except (OSError, UnicodeError, ValueError, TypeError) as error:
            QMessageBox.warning(self, "Could not import custom colors", str(error))
            return
        for name in names:
            setattr(self.draft, f"custom_{name}", data[name].upper())
        self.draft.custom_block_colors = block_colors
        self._refresh_colors()

    def _export_custom_colors(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export custom colors", "5graft-colors.json", "JSON files (*.json)")
        if not path:
            return
        colors = {name: getattr(self.draft, f"custom_{name}") for name, _ in self.COLOR_LABELS}
        colors["block_colors"] = self.draft.custom_block_colors
        try:
            Path(path).write_text(json.dumps(colors, indent=2) + "\n", encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Could not export custom colors", str(error))


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(410)
        self.draft = deepcopy(settings)
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.resize(460, 700)
        form = QFormLayout()
        self.appearance = QComboBox()
        self.appearance.addItems(appearance_options())
        self.appearance.setCurrentText(self.draft.appearance)
        self.appearance.currentTextChanged.connect(self._appearance_changed)
        self.appearance.activated.connect(self._appearance_activated)
        appearance_row = QWidget()
        appearance_layout = QHBoxLayout(appearance_row)
        appearance_layout.setContentsMargins(0, 0, 0, 0)
        self.edit_custom_button = QPushButton("Edit colors…")
        self.edit_custom_button.setAccessibleName("Edit custom appearance colors")
        self.edit_custom_button.clicked.connect(self._edit_custom_colors)
        appearance_layout.addWidget(self.appearance, 1)
        appearance_layout.addWidget(self.edit_custom_button)
        self.edit_custom_button.setVisible(self.draft.appearance == "Custom")
        form.addRow("Appearance", appearance_row)
        self.block_tray = QComboBox()
        self.block_tray.addItems(BLOCK_TRAY_MODES)
        self.block_tray.setCurrentText(self.draft.block_tray)
        self.block_tray.setAccessibleName("Block Tray display")
        form.addRow("Block Tray", self.block_tray)
        self.block_icons = QComboBox()
        self.block_icons.addItems(("Show", "Hide"))
        self.block_icons.setCurrentIndex(0 if self.draft.block_icons else 1)
        self.block_icons.setAccessibleName("Block Icons")
        form.addRow("Block Icons", self.block_icons)
        from .app import available_fonts
        self.font = QComboBox()
        for label, filename in available_fonts():
            self.font.addItem(label, filename)
        self.font.setCurrentIndex(max(0, self.font.findData(self.draft.font)))
        self.font.setAccessibleName("Font")
        form.addRow("Font", self.font)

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
        content_layout.addLayout(form)
        self.shortcuts_heading = QLabel("Keyboard shortcuts")
        content_layout.addWidget(self.shortcuts_heading)

        shortcut_form = QFormLayout()
        self.edits: dict[str, QKeySequenceEdit] = {}
        for action, label in ACTION_LABELS.items():
            edit = QKeySequenceEdit(QKeySequence(self.draft.shortcuts.get(action, "")))
            edit.setAccessibleName(f"{label} shortcut")
            shortcut_form.addRow(label, edit)
            self.edits[action] = edit
        content_layout.addLayout(shortcut_form)
        content_layout.addStretch()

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

    def _appearance_changed(self, appearance: str) -> None:
        if appearance == "Custom" and self.draft.appearance != "Custom":
            colors, _ = appearance_colors(self.draft)
            for name, _ in CustomAppearanceDialog.COLOR_LABELS:
                setattr(self.draft, f"custom_{name}", colors[name])
            self.draft.custom_block_colors = default_block_colors(colors)
        self.draft.appearance = appearance
        self.edit_custom_button.setVisible(appearance == "Custom")

    def _appearance_activated(self, index: int) -> None:
        if self.appearance.itemText(index) == "Custom":
            self._edit_custom_colors()

    def _edit_custom_colors(self) -> None:
        editor = CustomAppearanceDialog(self.draft, self)
        if editor.exec() == QDialog.DialogCode.Accepted:
            for name, _ in CustomAppearanceDialog.COLOR_LABELS:
                setattr(self.draft, f"custom_{name}", getattr(editor.draft, f"custom_{name}"))
            self.draft.custom_block_colors = deepcopy(editor.draft.custom_block_colors)
            self.draft.recent_colors = editor.draft.recent_colors

    def _restore_defaults(self) -> None:
        self.draft = AppSettings(section_expanded=dict(self.draft.section_expanded))
        with QSignalBlocker(self.appearance):
            self.appearance.setCurrentText(self.draft.appearance)
        self.block_tray.setCurrentText(self.draft.block_tray)
        self.block_icons.setCurrentIndex(0 if self.draft.block_icons else 1)
        self.font.setCurrentIndex(max(0, self.font.findData(self.draft.font)))
        self.grid.setChecked(self.draft.grid_enabled)
        self.rotation_snap_enabled.setChecked(self.draft.rotation_snap_enabled)
        self.rotation_snap_range.setValue(self.draft.rotation_snap_range)
        self.rotation_handle_placement.setCurrentIndex(
            self.rotation_handle_placement.findData(self.draft.rotation_handle_placement))
        self.edit_custom_button.setVisible(False)
        for action, edit in self.edits.items():
            edit.setKeySequence(QKeySequence(self.draft.shortcuts[action]))

    def _save(self) -> None:
        self.draft.appearance = self.appearance.currentText()
        self.draft.block_tray = self.block_tray.currentText()
        self.draft.block_icons = self.block_icons.currentText() == "Show"
        self.draft.font = self.font.currentData() or "W95F.otf"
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


class _BaseMainWindow(QMainWindow):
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
        self.active_color: RGBA = color_from_hex(appearance_colors(self.settings)[0]["primary"]).getRgb()
        self.last_folder = str(self.project_path.parent if self.project_path else Path(self.settings.project_folder))
        self._shortcuts: list[QShortcut] = []
        self.sections: dict[str, CollapsibleSection] = {}
        self._refreshing_sprites = False
        self._sprite_undo: list[tuple] = []
        self._sprite_redo: list[tuple] = []
        self._sprite_checkpoint = self.project.snapshot()
        self._play_tick = self.project.playhead_tick
        self._showing_previous_costume = False
        self._hover_tick: int | None = None
        self._timeline_thumbnails: dict[str, tuple[PixelDocument, int, QIcon]] = {}
        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_step)
        self._play_clock = QElapsedTimer()
        self._play_base_tick = 0
        self._audio_players = {}
        self._audio_pending = {}
        self._processed_audio = {}
        self._audio_failed = set()
        self._build_ui()
        self._bind_shortcuts()
        self._apply_appearance()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._system_appearance_changed)
        self._adopt_workspace_document()
        self.resize(1260, 830)
        if self.timeline_section.is_expanded():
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
            height = self.timeline_section.header.sizeHint().expandedTo(
                self.timeline_section.header.minimumSize()).height()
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
        for label, method in (
            ("New Project", self.new_project),
            ("Open Project", self.open_project_dialog),
            ("Save Project", self.save_project),
            ("Save As", self.save_project_as),
        ):
            action = projects_menu.addAction(label)
            action.triggered.connect(method)
            if label == "Open Project":
                self.project_open_action = action
            elif label == "Save Project":
                self.project_save_action = action
        projects_menu.addSeparator()
        projects_menu.addAction("Open error logs", self.open_error_logs)
        self.projects_button.setMenu(projects_menu)
        top.addWidget(self.projects_button)
        self.export_button = MenuButton("Export")
        self.export_button.setAccessibleName("Export menu")
        export_menu = QMenu(self.export_button)
        export_menu.addAction("MP4").triggered.connect(self.export_timeline_mp4)
        export_menu.addAction("APNG").triggered.connect(self.export_timeline_apng)
        export_menu.addAction("GIF").triggered.connect(self.export_timeline_gif)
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
        self._build_stage_timeline(stage_layout)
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
            ("stage_zoom_out_button", "zoomOut", "-", "Zoom out stage", self.preview.zoom_out),
            ("stage_fit_button", "zoomFit", "Fit", "Fit stage to window", self.preview.fit_to_window),
            ("stage_zoom_in_button", "zoomIn", "+", "Zoom in stage", self.preview.zoom_in),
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
        self.sprite_search.setPlaceholderText("Search sprites...")
        self.sprite_search.setAccessibleName("Search sprites")
        self.sprite_search.setClearButtonEnabled(True)
        sprite_commands = QHBoxLayout()
        sprite_commands.addWidget(self.sprite_search, 1)
        self.add_row_button = MenuButton("Add row")
        self.add_row_button.setAccessibleName("Add row")
        self.add_row_button.setFixedWidth(100)
        add_menu = QMenu(self.add_row_button)
        for label, callback in (("Sprite", self.add_sprite_track),
                                ("MP4", self.import_mp4),
                                ("APNG", self.import_apng),
                                ("GIF", self.import_gif)):
            add_menu.addAction(label).triggered.connect(callback)
        self.add_row_button.setMenu(add_menu)
        sprite_commands.addWidget(self.add_row_button)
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
        self.add_preview_costume_button = QPushButton("New Costume")
        self.add_preview_costume_button.setAccessibleName("Append costume to selected sprite")
        self.add_preview_costume_button.setToolTip("Append a blank costume to the selected sprite")
        self.add_preview_costume_button.clicked.connect(lambda: self.add_costume(at_end=True))
        costume_browser_layout.addWidget(self.add_preview_costume_button)
        self.import_costume_button = QPushButton("Import Costume")
        self.import_costume_button.setAccessibleName("Import images as costumes into selected sprite")
        self.import_costume_button.setToolTip("Import images as costumes after the selected costume; SVGs become pixels")
        self.import_costume_button.clicked.connect(self.import_costumes)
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
        from .code_ui import CodeEditor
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
        self._build_timeline(timeline_layout)
        self.workspace_splitter.addWidget(timeline_widget)
        self.workspace_splitter.setStretchFactor(0, 1)
        self.workspace_splitter.setStretchFactor(1, 0)
        self.workspace_splitter.handle(1).setToolTip("Drag to resize the multitrack timeline")
        self._expanded_timeline_height = None
        if not self.timeline_section.is_expanded():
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
        color = (contrast_text(color_from_hex(self.settings.secondary)) if button.isChecked()
                 else color_from_hex(self.settings.accent))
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
        self.onion_reset_button = QPushButton("Reset to defaults")
        self.onion_reset_button.setAccessibleName("Reset onion skins to defaults")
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
            QMessageBox.information(self, "Cannot delete costume", str(error))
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


    def _choose_sprite_export(self, title: str, suffix: str, *, name: str | None = None) -> Path | None:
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
        destination = self._choose_sprite_export("Export costume as PNG", ".png", name=costume.name)
        if destination is None:
            return False
        if costume.drawing is self.document:
            self.canvas.commit_floating()
        try:
            run_loading(self, "Exporting costume…", lambda: save_png(destination, costume.drawing))
        except (PngError, OSError) as error:
            QMessageBox.warning(self, "Costume could not be exported", str(error))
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
        self.project_open_action.setToolTip("Open Project " + self._shortcut_text("open"))
        self.project_save_action.setToolTip("Save Project " + self._shortcut_text("save"))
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
        accent = css_color(self.settings.accent)
        for tool, button in self.tool_buttons.items():
            button.setStyleSheet(
                f"QToolButton {{ border: 2px solid {accent}; border-radius: 4px; font-weight: bold; }}"
                if button.isChecked() else ""
            )

    def _style_zoom_controls(self, surfaces: dict[str, QColor]) -> None:
        border, background, hover, pressed = (css_color(surfaces[name]) for name in
                                              ("border", "button", "hover", "pressed"))
        text = css_color(appearance_colors(self.settings)[0]["text"])
        self.zoom_controls.setStyleSheet(
            f"QToolButton {{ border: 1px solid {border}; border-radius: 0; "
            f"background: {background}; color: {text}; }}"
            f"QToolButton:hover {{ background: {hover}; }}"
            f"QToolButton:pressed {{ background: {pressed}; }}"
            "QToolButton#zoomOut { border-top-left-radius: 5px; border-bottom-left-radius: 5px; }"
            "QToolButton#zoomFit, QToolButton#zoomIn { border-left: 0; }"
            "QToolButton#zoomIn { border-top-right-radius: 5px; border-bottom-right-radius: 5px; }"
            "QToolButton#checkerToggle { border-radius: 5px; }"
            f"QToolButton#checkerToggle:checked {{ background: {css_color(self.settings.secondary)}; "
            f"color: {contrast_text(color_from_hex(self.settings.secondary)).name()}; }}"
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
        dark = apply_palette(self.settings)
        save_font = QApplication.font()
        save_font.setBold(True)
        self.save_reminder_button.setFont(save_font)
        surfaces = surface_colors(self.settings)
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
            section.set_accent(self.settings.accent, dark, surfaces,
                               custom=self.settings.appearance == "Custom")
        self._style_zoom_controls(surfaces)
        self._refresh_sprite_ui()
        self._refresh_asset_icons(dark)
        self._refresh_play_icons()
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
        accent = color_from_hex(self.settings.accent)
        for button, label in ((self.undo_button, "Undo"), (self.redo_button, "Redo")):
            button.setIcon(QIcon())
            button.setText(label)
        for tool, button in self.tool_buttons.items():
            self._set_accent_button_icon(button, TOOL_INFO[tool].icon, accent, 16 if tool == "eyedropper" else 22)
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
        if self.canvas.copy_selection():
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
        if self.canvas.paste_selection():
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
        save_button = box.addButton("Save Project", QMessageBox.ButtonRole.AcceptRole)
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
        self.active_color = color_from_hex(appearance_colors(self.settings)[0]["primary"]).getRgb()
        self.canvas.set_color(self.active_color)
        with loading_screen(self, "Preparing project…"):
            self._replace_project(project, None)

    def open_project_dialog(self) -> None:
        if not self._confirm_unsaved():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Project", self.settings.project_folder, "5graft projects (*.5graft)")
        if not path:
            return
        self.stop_playback()
        self.sounds_panel.stop_preview()
        try:
            project = run_loading(self, "Opening project…", lambda: load_project(path))
        except ProjectError as error:
            QMessageBox.warning(self, "Project could not be opened", str(error))
            return
        with loading_screen(self, "Preparing project…"):
            self._replace_project(project, Path(path))


    def _choose_project_save_path(self) -> Path | None:
        suggested = Path(self.settings.project_folder) / f"{self.project.name}.5graft"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Project", str(suggested), "5graft projects (*.5graft)")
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
            QMessageBox.warning(self, "Project could not be saved", str(error))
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
            QMessageBox.warning(self, "Project could not be saved", str(error))
            return False
        self.project_path = destination
        self.settings.project_folder = str(destination.parent)
        self.last_folder = str(destination.parent)
        self._save_settings_quietly()
        self._sprite_checkpoint = self._sprite_state()
        self._refresh()
        return True

    def open_error_logs(self) -> None:
        from .diagnostics import open_error_logs
        open_error_logs(self)

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            font_changed = (self.settings.font != dialog.draft.font or
                            self.settings.block_icons != dialog.draft.block_icons)
            self.settings = dialog.draft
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


class MainWindow(TimelineMixin, _BaseMainWindow):
    """The editor with the multitrack timeline."""
