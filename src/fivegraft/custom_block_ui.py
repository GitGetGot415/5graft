"""Native custom block signature editor, definition hats, and call previews."""

from copy import deepcopy

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLineEdit, QMessageBox, QPushButton, QScrollArea,
                               QToolButton, QVBoxLayout, QWidget, QGraphicsPathItem, QGraphicsProxyWidget)

from .custom_blocks import definitions

from .appearance import contrast_text, css_color, resolve_theme, system_is_dark
from .code import Block, CustomHat, new_id
from .block_style import (
    BLOCK_HEIGHT, HAT_RISE, block_font, block_path, category_color,
    CLOUD_ICON_WIDTH, CLOUD_ICON_HEIGHT, CLOUD_ICON_GAP, paint_cloud_icon,
)
from .block_items import BlockItem, PaletteBlock
from .block_rows import StatementLabel



def input_shape(rect, boolean=False):
    path = QPainterPath()
    if boolean:
        inset = min(12, rect.width() / 4)
        path.moveTo(rect.left() + inset, rect.top())
        for point in (QPointF(rect.right() - inset, rect.top()), QPointF(rect.right(), rect.center().y()),
                      QPointF(rect.right() - inset, rect.bottom()), QPointF(rect.left() + inset, rect.bottom()),
                      QPointF(rect.left(), rect.center().y())):
            path.lineTo(point)
        path.closeSubpath()
    else:
        path.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
    return path


class SignaturePartButton(QPushButton):
    def __init__(self, text, kind, settings):
        super().__init__(text)
        self.part_kind, self.settings = kind, settings
        self.setCheckable(True)

    def sizeHint(self):
        return QSize(max(45, int(QFontMetricsF(block_font()).horizontalAdvance(self.text())) + 30), 36)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        theme = resolve_theme(self.settings, system_dark=system_is_dark())
        accent = category_color("Custom", theme)
        color = accent if self.part_kind == "label" else accent.lighter(140)
        painter.setPen(QPen(self.palette().text().color() if self.isChecked() else accent.darker(130), 2))
        painter.setBrush(color)
        if self.part_kind == "label":
            painter.drawRect(rect)
        else:
            painter.drawPath(input_shape(rect, self.part_kind == "boolean"))
        painter.setFont(block_font())
        painter.setPen(theme.block_text if self.part_kind == "label" else contrast_text(color))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


class CustomBlockDialog(QDialog):
    """Edit ordered text labels and typed inputs without changing the project."""

    def __init__(self, settings, hat=None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.draft = deepcopy(hat) if hat else CustomHat(new_id(), [
            {"id": new_id(), "kind": "label", "text": "custom block"}])
        self.selected_part = self.draft.parts[0]["id"]
        self.setWindowTitle("Make a Block" if hat is None else "Edit custom block")
        self.resize(660, 350)
        layout = QVBoxLayout(self)
        self.preview_scroll = QScrollArea()
        self.preview_scroll.setWidgetResizable(True)
        self.preview_scroll.setMinimumHeight(105)
        self.preview = QWidget()
        self.preview_layout = QHBoxLayout(self.preview)
        self.preview_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_scroll.setWidget(self.preview)
        layout.addWidget(self.preview_scroll)
        edit_row = QHBoxLayout()
        self.part_text = QLineEdit()
        self.part_text.setMaxLength(255)
        self.part_text.setAccessibleName("Selected label or input name")
        self.part_text.textEdited.connect(self.rename_part)
        edit_row.addWidget(self.part_text, 1)
        self.move_left = QPushButton("Move left")
        self.remove_part = QPushButton("Delete part")
        self.move_right = QPushButton("Move right")
        for button, callback in ((self.move_left, lambda: self.move_part(-1)),
                                 (self.remove_part, self.delete_part), (self.move_right, lambda: self.move_part(1))):
            button.clicked.connect(callback)
            edit_row.addWidget(button)
        layout.addLayout(edit_row)
        add_row = QHBoxLayout()
        for kind, text in (("value", "Add reporter input\nnumber or text"),
                           ("boolean", "Add Boolean input"), ("label", "Add text label")):
            button = QPushButton(text)
            button.setMinimumHeight(65)
            button.setAccessibleName(text.replace("\n", ": "))
            button.clicked.connect(lambda checked=False, value=kind: self.add_part(value))
            add_row.addWidget(button)
        layout.addLayout(add_row)
        layout.addStretch()
        bottom = QHBoxLayout()
        self.global_scope = QCheckBox("Global scope (available to every sprite)")
        self.global_scope.setToolTip("Other sprites can call this block. Its code runs on the sprite that owns the definition.")
        self.global_scope.setChecked(self.draft.global_scope)
        bottom.addWidget(self.global_scope)
        bottom.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)
        self.refresh_preview()

    def refresh_preview(self):
        while self.preview_layout.count():
            widget = self.preview_layout.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        self.part_buttons = {}
        for part in self.draft.parts:
            button = SignaturePartButton(part["text"], part["kind"], self.settings)
            button.setChecked(part["id"] == self.selected_part)
            button.setAccessibleName(f"{part['kind']} part: {part['text']}")
            button.clicked.connect(lambda checked=False, ref=part["id"]: self.select_part(ref))
            self.preview_layout.addWidget(button)
            self.part_buttons[part["id"]] = button
        self.preview_layout.invalidate()
        selected = next(p for p in self.draft.parts if p["id"] == self.selected_part)
        self.part_text.setText(selected["text"])
        index = self.draft.parts.index(selected)
        self.move_left.setEnabled(index > 0)
        self.move_right.setEnabled(index < len(self.draft.parts) - 1)
        self.remove_part.setEnabled(len(self.draft.parts) > 1)

    def select_part(self, ref):
        self.selected_part = ref
        self.refresh_preview()

    def rename_part(self, text):
        part = next(p for p in self.draft.parts if p["id"] == self.selected_part)
        part["text"] = text
        self.part_buttons[self.selected_part].setText(text)

    def add_part(self, kind):
        if len(self.draft.parts) >= 64:
            return
        part = {"id": new_id(), "kind": kind,
                "text": "text" if kind == "label" else "condition" if kind == "boolean" else "input"}
        self.draft.parts.append(part)
        self.selected_part = part["id"]
        self.refresh_preview()
        self.part_text.setFocus()
        self.part_text.selectAll()

    def move_part(self, offset):
        index = next(i for i, p in enumerate(self.draft.parts) if p["id"] == self.selected_part)
        target = index + offset
        if 0 <= target < len(self.draft.parts):
            self.draft.parts[index], self.draft.parts[target] = self.draft.parts[target], self.draft.parts[index]
            self.refresh_preview()

    def delete_part(self):
        if len(self.draft.parts) > 1:
            self.draft.parts = [p for p in self.draft.parts if p["id"] != self.selected_part]
            self.selected_part = self.draft.parts[0]["id"]
            self.refresh_preview()

    def accept(self):
        self.draft.global_scope = self.global_scope.isChecked()
        try:
            self.draft.validate()
        except ValueError as error:
            QMessageBox.warning(self, "Invalid custom block", str(error))
            return
        super().accept()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.PaletteChange) and hasattr(self, "part_buttons"):
            QTimer.singleShot(0, self.refresh_preview)


class CustomPaletteBlock(PaletteBlock):
    def __init__(self, editor, token, node, label, parts=None):
        self.signature_parts = parts
        self.result = editor.block_result(node)
        self.global_scope = False
        if node.kind in ("custom_call", "custom_reporter"):
            self.global_scope = definitions(editor.window.project)[node.inputs["definition"]][1].event.global_scope
        super().__init__(editor, node.kind)
        self.label = label
        self.drag_kind = token
        self.refresh_font()
        self.setAccessibleName(("Global " if self.global_scope else "") + label + " custom block")
        self.setToolTip("Drag into the workspace, or press Enter to add.")

    def refresh_font(self):
        super().refresh_font()
        self.has_cloud_icon = self.global_scope and self.editor.window.settings.block_icons
        if self.signature_parts is None:
            return
        padding = 16 if self.result == "boolean" else 10
        self.icon_space = CLOUD_ICON_WIDTH + CLOUD_ICON_GAP if self.has_cloud_icon else 0
        metrics = QFontMetricsF(self.font())
        self.block_width = int(sum(metrics.horizontalAdvance(p["text"]) if p["kind"] == "label" else 30
                                   for p in self.signature_parts) + 10 * (len(self.signature_parts) - 1)
                               + 2 * padding + self.icon_space)
        self.outline = QPainterPath()
        rect = QRectF(0, 0, self.block_width, BLOCK_HEIGHT)
        if self.kind == "custom_reporter":
            self.outline = input_shape(rect, self.result == "boolean")
        else:
            self.outline.addRect(rect)
        self.setFixedSize(self.block_width + 6, self.block_height + 6)

    def paintEvent(self, event):
        if self.signature_parts is None:
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.translate(3, 3)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = category_color("Custom", self.editor.window.theme)
        painter.setPen(QPen(color.darker(130), 1))
        painter.setBrush(color)
        painter.drawPath(self.outline)
        painter.setFont(self.font())
        metrics = QFontMetricsF(self.font())
        x = 16 if self.result == "boolean" else 10
        if self.has_cloud_icon:
            paint_cloud_icon(painter, QRectF(x, (BLOCK_HEIGHT - CLOUD_ICON_HEIGHT) // 2,
                                            CLOUD_ICON_WIDTH, CLOUD_ICON_HEIGHT),
                             self.editor.window.theme.block_text)
            x += self.icon_space
        for part in self.signature_parts:
            if part["kind"] == "label":
                width = metrics.horizontalAdvance(part["text"])
                painter.setPen(self.editor.window.theme.block_text)
                painter.drawText(QRectF(x, 0, width, BLOCK_HEIGHT), Qt.AlignmentFlag.AlignVCenter, part["text"])
            else:
                width = 30
                painter.setPen(QPen(color.darker(130), 1))
                painter.setBrush(color.lighter(165))
                painter.drawPath(input_shape(QRectF(x, 4, width, BLOCK_HEIGHT - 8), part["kind"] == "boolean"))
            x += width + 10


class DefinitionHeader(QWidget):
    def __init__(self, editor, hat):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.editor = editor
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 1, 8, 1)
        row.setSpacing(5)
        define_label = StatementLabel(editor, Block(hat.id, "custom_define"))
        if hat.global_scope:
            define_label.set_global_icon()
        row.addWidget(define_label)
        for part in hat.parts:
            if part["kind"] == "label":
                label = StatementLabel(editor, Block(hat.id, "custom_define"))
                label.setText(part["text"])
                row.addWidget(label)
            else:
                node = Block(new_id(), "custom_boolean" if part["kind"] == "boolean" else "custom_argument",
                             {"definition": hat.id, "parameter": part["id"]})
                row.addWidget(CustomPaletteBlock(editor, f"arg:{hat.id}:{part['id']}", node, part["text"]))
        self.edit_button = QToolButton()
        self.edit_button.setText("Edit")
        self.edit_button.setAccessibleName("Edit custom block definition")
        self.edit_button.clicked.connect(lambda: editor.open_custom_editor(hat.id))
        row.addWidget(self.edit_button)
        self.refresh_colors()

    def refresh_colors(self):
        self.setFont(block_font())
        self.setStyleSheet("DefinitionHeader { background: transparent; border: none; } "
                          f"QLabel {{ background: transparent; color: {css_color(self.editor.window.theme.block_text)}; }}")
        for block in self.findChildren(CustomPaletteBlock):
            block.update()


class CustomDefinitionItem(BlockItem):
    def __init__(self, editor, stack):
        QGraphicsPathItem.__init__(self)
        self.editor, self.stack_id, self.block_id = editor, stack.id, stack.event.id
        self.kind, self.index, self.hat = "custom_define", -1, True
        self.input = self.mode_input = None
        self.header = DefinitionHeader(editor, stack.event)
        self.headers = [self.header]
        self.setFlag(QGraphicsPathItem.GraphicsItemFlag.ItemIsSelectable)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Custom block definition. Edit its labels, inputs, and scope.")
        QGraphicsProxyWidget(self).setWidget(self.header)
        self.layout_contents()
        self.refresh_pen()

    def layout_contents(self):
        self.header.adjustSize()
        self.width = max(120, self.header.sizeHint().width())
        self.height = HAT_RISE + max(BLOCK_HEIGHT, self.header.sizeHint().height())
        self.header.graphicsProxyWidget().setPos(0, HAT_RISE)
        self.setPath(block_path(self.width, True, self.height))

    def paint(self, painter, option, widget=None):
        self.refresh_pen()
        QGraphicsPathItem.paint(self, painter, option, widget)
