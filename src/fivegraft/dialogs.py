"""Settings, custom appearance, and canvas size dialogs."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSignalBlocker, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QKeySequence, QPixmap, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QKeySequenceEdit, QLabel, QPushButton, QDoubleSpinBox, QSpinBox, QVBoxLayout,
    QWidget, QScrollArea, QSizePolicy, QRadioButton,
)

from .messages import show_error
from .canvas import GRID_ZOOM_THRESHOLD, image_for
from .appearance import (
    appearance_options, color_from_hex, contrast_text, css_color, resolve_theme,
    system_is_dark,
)
from .color_picker import ColorPicker, color_to_hex, parse_hex
from .block_registry import CATEGORIES
from .install import DesktopIntegration
from .model import MAX_SIZE, PixelDocument
from .settings import (
    ACTION_LABELS, BLOCK_TRAY_MODES, MAX_ROTATION_SNAP_RANGE, AppSettings, save_settings,
    shortcut_conflict, validated_block_colors,
)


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
                raise ValueError("Expected interface hex colors and block_colors category choices")
            block_colors = validated_block_colors(data["block_colors"])
            if block_colors is None:
                raise ValueError("Expected a primary, secondary, or custom source and hex color for every block category")
        except (OSError, UnicodeError, ValueError, TypeError) as error:
            show_error(self, "Custom colors", "imported", error)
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
            show_error(self, "Custom colors", "exported", error)


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent: QWidget | None = None, *,
                 integration: DesktopIntegration | None = None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(410)
        self.draft = deepcopy(settings)
        self.integration = integration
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

        self.check_updates_on_startup = QCheckBox("Check for updates at startup")
        self.check_updates_on_startup.setChecked(self.draft.check_updates_on_startup)
        self.check_updates_on_startup.setAccessibleName("Check for updates at startup")
        self.check_updates_on_startup.setToolTip("Only release information is requested; projects are never uploaded.")
        form.addRow("Updates", self.check_updates_on_startup)

        # Installed Windows copies only. These reflect the system, not saved preferences.
        self.desktop_shortcut = self.file_association = None
        if integration is not None:
            self.desktop_shortcut = QCheckBox("Desktop shortcut")
            self.desktop_shortcut.setAccessibleName("Desktop shortcut")
            self.desktop_shortcut.setChecked(integration.has_shortcut())
            form.addRow("Windows", self.desktop_shortcut)
            self.file_association = QCheckBox("Open .5graft projects with 5graft")
            self.file_association.setAccessibleName("Open .5graft projects with 5graft")
            self.file_association.setToolTip("Double-click a project file to open it in 5graft.")
            self.file_association.setChecked(integration.has_file_association())
            form.addRow("", self.file_association)
            self._integration_state = (self.desktop_shortcut.isChecked(), self.file_association.isChecked())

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
        restore = QPushButton("Restore defaults")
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
            theme = resolve_theme(self.draft, system_dark=system_is_dark())
            colors = theme.colors
            for name, _ in CustomAppearanceDialog.COLOR_LABELS:
                setattr(self.draft, f"custom_{name}", colors[name])
            self.draft.custom_block_colors = {name: {"source": theme.block_sources[name], "color": color}
                                             for name, color in theme.block_colors.items()}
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
        self.check_updates_on_startup.setChecked(self.draft.check_updates_on_startup)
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
        self.draft.check_updates_on_startup = self.check_updates_on_startup.isChecked()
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
            show_error(self, "Settings", "saved", f"{first} and {second} use the same shortcut. Change one before saving")
            return
        try:
            save_settings(self.draft)
        except OSError as error:
            show_error(self, "Settings", "saved", error)
            return
        if self.integration is not None:
            self._apply_integration()
        self.accept()

    def _apply_integration(self) -> None:
        for checkbox, previous, change, subject, on, off in (
            (self.desktop_shortcut, self._integration_state[0], self.integration.set_shortcut,
             "Desktop shortcut", "created", "removed"),
            (self.file_association, self._integration_state[1], self.integration.set_file_association,
             "Opening .5graft files with 5graft", "set up", "turned off"),
        ):
            enabled = checkbox.isChecked()
            if enabled == previous:
                continue
            try:
                change(enabled)
            except OSError as error:
                show_error(self, subject, on if enabled else off, error)
