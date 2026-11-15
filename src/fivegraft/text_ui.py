"""Unsmoothed text rasterization and insertion dialog."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QPlainTextEdit, QSpinBox, QStyle, QStyleOptionViewItem,
                               QStyledItemDelegate, QVBoxLayout)

from .app import _font_family, available_fonts
from .appearance import contrast_text
from .model import MAX_SIZE, PixelBlock, RGBA
from .resources import resource_path


def text_font_family(font_name: str = "W95F.otf") -> str:
    for _, filename in available_fonts():
        if filename == font_name:
            path = resource_path("fonts") / filename
            loaded_family = _font_family(str(path), path.stat().st_mtime_ns)
            if loaded_family:
                return loaded_family
    if QFontDatabase.hasFamily(font_name):
        return font_name
    raise ValueError(f"The font {font_name} is unavailable.")


def render_text(text: str, size: int, color: RGBA, font_name: str = "W95F.otf") -> PixelBlock:
    if not text.strip():
        raise ValueError("Enter some text.")
    if len(text) > 4096 or text.count("\n") >= 128:
        raise ValueError("Text is limited to 4096 characters and 128 lines.")
    if not 1 <= size <= 256:
        raise ValueError("Text size must be 1 to 256 pixels.")
    font = QFont(text_font_family(font_name))
    font.setPixelSize(size)
    font.setStyleStrategy(QFont.StyleStrategy.NoAntialias | QFont.StyleStrategy.NoFontMerging)
    metrics = QFontMetrics(font)
    text = text.replace("\t", "    ")
    if any(not metrics.inFontUcs4(ord(char)) for char in text if char != "\n"):
        raise ValueError("Some characters are not available in the selected font.")
    lines = text.split("\n")
    bounds = [metrics.boundingRect(line) for line in lines]
    left = min(0, *(bound.left() for bound in bounds))
    top = min(-metrics.ascent(), *(bound.top() for bound in bounds))
    width = max(max(bound.right() + 1, metrics.horizontalAdvance(line))
                for bound, line in zip(bounds, lines)) - left
    height = (len(lines) - 1) * metrics.lineSpacing() + max(metrics.descent(), bounds[-1].bottom() + 1) - top
    if not 1 <= width <= MAX_SIZE or not 1 <= height <= MAX_SIZE:
        raise ValueError(f"Rendered text exceeds the {MAX_SIZE}-pixel limit; reduce the size or shorten the text.")
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, False)
    painter.setFont(font)
    painter.setPen(QColor("#FFFFFF"))
    for index, line in enumerate(lines):
        painter.drawText(-left, -top + index * metrics.lineSpacing(), line)
    painter.end()
    mask = bytes(image.constBits())
    pixels = bytearray(width * height * 4)
    rgba = bytes(color)
    for offset in range(0, len(pixels), 4):
        if mask[offset + 3]:
            pixels[offset:offset + 4] = rgba
    return PixelBlock(width, height, bytes(pixels)).trim_transparent_edges()[0]


class FontMenuDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        if index.row() == self.parent().separator_row:
            option = QStyleOptionViewItem(option)
            option.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver
                              | QStyle.StateFlag.State_HasFocus)
        super().paint(painter, option, index)


class FontComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.separator_row = -1
        self.setItemDelegate(FontMenuDelegate(self))
        self.view().viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if (watched is self.view().viewport()
                and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                                     QEvent.Type.MouseButtonDblClick)
                and self.view().indexAt(event.position().toPoint()).row() == self.separator_row):
            return True
        return super().eventFilter(watched, event)


class TextDialog(QDialog):
    def __init__(self, width: int, height: int, color: RGBA, size: int = 16, parent=None,
                 *, font_name: str = "W95F.otf"):
        super().__init__(parent)
        self.setWindowTitle("Add pixel text")
        self.block = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Current drawing color | no smoothing"))
        self.text_input = QPlainTextEdit()
        self.text_input.setAccessibleName("Text to add")
        self.text_input.setPlaceholderText("Type text here (multiple lines supported)")
        layout.addWidget(self.text_input)
        form = QFormLayout()
        self.font_input = FontComboBox()
        bundled = available_fonts()
        for label, filename in bundled:
            self.font_input.addItem(label, filename)
        bundled_families = {text_font_family(filename) for _, filename in bundled}
        system_families = [family for family in QFontDatabase.families() if family not in bundled_families]
        if bundled and system_families:
            self.font_input.addItem("-----")
            self.font_input.separator_row = self.font_input.count() - 1
            separator = self.font_input.model().item(self.font_input.separator_row)
            separator.setFlags(separator.flags() & ~Qt.ItemFlag.ItemIsEnabled & ~Qt.ItemFlag.ItemIsSelectable)
        for family in system_families:
            self.font_input.addItem(family, family)
        self.font_input.setCurrentIndex(max(0, self.font_input.findData(font_name)))
        self.font_input.setAccessibleName("Text font")
        form.addRow("Font", self.font_input)
        self.size_input = QSpinBox()
        self.size_input.setRange(1, 256)
        self.size_input.setValue(size)
        self.size_input.setAccessibleName("Text size in pixels")
        form.addRow("Text size (pixels)", self.size_input)
        layout.addLayout(form)
        self.preview = QLabel()
        self.preview.setFixedSize(320, 150)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        background = contrast_text(QColor(*color[:3])).name().upper()
        self.preview.setStyleSheet(f"background: {background};")
        layout.addWidget(self.preview)
        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        def refresh():
            self.block = None
            self.preview.clear()
            try:
                block = render_text(self.text_input.toPlainText(), self.size_input.value(), color,
                                    self.font_input.currentData() or "W95F.otf")
                if block.width > width or block.height > height:
                    raise ValueError("Text does not fit this sprite. Reduce its size or use shorter lines.")
                self.block = block
                image = QImage(block.pixels, block.width, block.height, block.width * 4,
                               QImage.Format.Format_RGBA8888).copy()
                self.preview.setPixmap(QPixmap.fromImage(image.scaled(
                    min(320, block.width * 3), min(150, block.height * 3), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.FastTransformation)))
                self.message.setText(f"{block.width} x {block.height} pixels. Drag to position after adding.")
            except ValueError as error:
                self.message.setText(str(error))
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self.block is not None)

        self.text_input.textChanged.connect(refresh)
        self.font_input.currentIndexChanged.connect(refresh)
        self.size_input.valueChanged.connect(refresh)
        refresh()
