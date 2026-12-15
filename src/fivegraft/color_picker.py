"""Small HSVA/hex color picker shared by drawing and accent settings."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from .messages import show_error
from .appearance import contrast_text, css_color
from .model import RGBA
from .settings import RECENT_COLOR_LIMIT


def color_to_hex(color: RGBA, always_alpha: bool = False) -> str:
    rgb = "#{:02X}{:02X}{:02X}".format(*color[:3])
    return rgb + f"{color[3]:02X}" if always_alpha or color[3] != 255 else rgb


def parse_hex(value: str, current_alpha: int) -> RGBA | None:
    value = value.strip()
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?", value):
        return None
    channels = tuple(int(value[i:i + 2], 16) for i in range(1, len(value), 2))
    if len(channels) == 3:
        return (*channels, current_alpha)
    return channels  # type: ignore[return-value]


class ColorPicker(QDialog):
    def __init__(self, color: RGBA, recent: list[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Choose color")
        self.setMinimumWidth(310)
        self.current = color
        self.recent_colors = [value for value in recent[:RECENT_COLOR_LIMIT] if parse_hex(value, 255) is not None]
        self.recent_delete_buttons: list[QToolButton] = []
        self._updating = False
        layout = QVBoxLayout(self)

        self.preview = QLabel()
        self.preview.setAccessibleName("Selected color preview")
        self.preview.setMinimumHeight(36)
        layout.addWidget(self.preview)

        self.controls: dict[str, tuple[QSlider, QSpinBox]] = {}
        initial = QColor(*color)
        for name, value, maximum in (
            ("Hue", max(0, initial.hsvHue()), 359),
            ("Saturation", initial.hsvSaturation(), 255),
            ("Brightness", initial.value(), 255),
            ("Opacity", color[3], 255),
        ):
            row = QHBoxLayout()
            label = QLabel(name)
            label.setMinimumWidth(77)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, maximum)
            slider.setValue(value)
            slider.setAccessibleName(name)
            number = QSpinBox()
            number.setRange(0, maximum)
            number.setValue(value)
            number.setAccessibleName(f"{name} value")
            slider.valueChanged.connect(number.setValue)
            number.valueChanged.connect(slider.setValue)
            slider.valueChanged.connect(self._from_sliders)
            row.addWidget(label)
            row.addWidget(slider, 1)
            row.addWidget(number)
            layout.addLayout(row)
            self.controls[name] = (slider, number)

        hex_row = QHBoxLayout()
        hex_row.addWidget(QLabel("Hex"))
        self.hex_edit = QLineEdit(color_to_hex(color))
        self.hex_edit.setAccessibleName("Hex color, with optional opacity")
        self.hex_edit.textChanged.connect(self._validate_hex)
        self.hex_edit.editingFinished.connect(self._from_hex)
        hex_row.addWidget(self.hex_edit)
        layout.addLayout(hex_row)

        if self.recent_colors:
            self.recent_label = QLabel("Recent colors")
            layout.addWidget(self.recent_label)
            self.swatches_widget = QWidget()
            swatches = QHBoxLayout(self.swatches_widget)
            swatches.setContentsMargins(0, 0, 0, 0)
            for value in self.recent_colors:
                parsed = parse_hex(value, 255)
                assert parsed is not None
                entry = QWidget()
                entry_layout = QVBoxLayout(entry)
                entry_layout.setContentsMargins(0, 0, 0, 0)
                entry_layout.setSpacing(1)
                button = QPushButton(" ")
                button.setFixedSize(29, 29)
                button.setAccessibleName(f"Recent color {value}")
                button.setToolTip(value)
                button.setStyleSheet(f"background-color: {css_color(QColor(*parsed))}; border: 1px solid gray;")
                button.clicked.connect(lambda checked=False, chosen=parsed: self._set_color(chosen))
                entry_layout.addWidget(button)
                remove = QToolButton()
                remove.setText("×")
                remove.setFixedSize(29, 18)
                remove.setAccessibleName(f"Delete recent color {value}")
                remove.setToolTip(f"Delete {value} from recent colors")
                remove.clicked.connect(
                    lambda checked=False, chosen=value, container=entry, control=remove:
                    self._remove_recent(chosen, container, control)
                )
                self.recent_delete_buttons.append(remove)
                entry_layout.addWidget(remove)
                swatches.addWidget(entry)
            swatches.addStretch()
            layout.addWidget(self.swatches_widget)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_color)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._refresh_preview()

    def _remove_recent(self, value: str, entry: QWidget, button: QToolButton) -> None:
        if value not in self.recent_colors:
            return
        self.recent_colors.remove(value)
        self.recent_delete_buttons.remove(button)
        entry.hide()
        entry.deleteLater()
        if not self.recent_colors:
            self.recent_label.hide()
            self.swatches_widget.hide()

    def _refresh_preview(self) -> None:
        r, g, b, a = self.current
        foreground = contrast_text(QColor(r, g, b, a), self.palette().color(QPalette.ColorRole.Window))
        self.preview.setText(color_to_hex(self.current))
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet(
            f"background-color: rgba({r}, {g}, {b}, {a}); "
            f"color: {foreground.name()}; border: 1px solid gray;"
        )

    def _set_color(self, color: RGBA) -> None:
        self.current = color
        qcolor = QColor(*color)
        values = (max(0, qcolor.hsvHue()), qcolor.hsvSaturation(), qcolor.value(), color[3])
        self._updating = True
        for name, value in zip(self.controls, values):
            self.controls[name][0].setValue(value)
        self._updating = False
        self.hex_edit.setText(color_to_hex(color))
        self._refresh_preview()

    def _from_sliders(self) -> None:
        if self._updating:
            return
        values = [self.controls[name][0].value() for name in self.controls]
        color = QColor.fromHsv(*values)
        self.current = color.getRgb()
        self.hex_edit.setText(color_to_hex(self.current))
        self._refresh_preview()

    def _validate_hex(self, value: str) -> None:
        valid = parse_hex(value, self.current[3]) is not None
        self.hex_edit.setStyleSheet("" if valid else "border: 2px solid #D44;")

    def _from_hex(self) -> None:
        parsed = parse_hex(self.hex_edit.text(), self.current[3])
        if parsed is not None:
            self._set_color(parsed)

    def _accept_color(self) -> None:
        parsed = parse_hex(self.hex_edit.text(), self.current[3])
        if parsed is None:
            show_error(self, "Color", "used", "Enter #RRGGBB or #RRGGBBAA")
            return
        self._set_color(parsed)
        self.accept()
