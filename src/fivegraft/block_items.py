"""Painted simple blocks, reporter results, and palette previews."""

from __future__ import annotations


from PySide6.QtCore import QMimeData, QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QDrag, QFontMetricsF, QPixmap, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QGraphicsItem, QGraphicsPathItem, QGraphicsProxyWidget,
    QWidget,
)

from .code import MOTION_KINDS, Block, block_input_specs, node_inputs, selector_spec
from .block_registry import (
    BLOCKS, OPERATOR_CHOICES, OPERATOR_LABELS, CONDITIONALS, CHAIN_KINDS, C_BLOCK_KINDS,
    palette_label, BLOCK_LAYOUTS, DROPDOWN_TYPES, INPUT_LABELS, TWEEN_INPUTS, TWEEN_KINDS,
    input_label, input_suffix,
)
from .block_style import (
    BLOCK_HEIGHT, BLOCK_PADDING, CONTENT_GAP, CONTROL_FOOTER_HEIGHT, HAT_HEIGHT,
    HAT_RISE, INPUT_HEIGHT, LABELS, MIME_BLOCK, block_font, block_icon_space, block_path,
    block_width, category, category_color, paint_block_icon, socket_path, text_width,
    tooltip,
)
from .appearance import color_from_hex
from .block_inputs import CostumeInput, EventModeInput, OperandInput, ReferenceInput, WaitModeInput


class BlockItem(QGraphicsPathItem):
    def __init__(self, editor, stack, block, kind, index):
        self.editor, self.stack_id, self.block_id = editor, stack.id, block.id
        self.kind, self.index = kind, index
        self.hat = kind == "event"
        self.event_mode = block.mode if self.hat else None
        self.height = HAT_HEIGHT if self.hat else BLOCK_HEIGHT
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip(tooltip(kind))
        display = Block(block.id, kind, node_inputs(block)) if self.hat else block
        self.input = self.mode_input = None
        for part, content in block_header_parts(display):
            if part == "title":
                self.label = content
            elif part == "input":
                spec = content
                if spec.type in ("event_mode", "wait_mode"):
                    self.mode_input = EventModeInput(editor, block) if self.hat else WaitModeInput(editor, block)
                elif spec.type == "broadcast":
                    self.input = ReferenceInput(editor, display, spec, display.inputs[spec.name])
                elif spec.type == "costume":
                    self.input = CostumeInput(editor, block.id, display.inputs[spec.name])
                else:
                    self.input = OperandInput(editor, block.id, kind, display.inputs[spec.name])
        for widget in (self.input, self.mode_input):
            if widget is not None:
                QGraphicsProxyWidget(self).setWidget(widget)
                changed = (widget.currentTextChanged if isinstance(widget, CostumeInput)
                           else widget.lineEdit().textChanged)
                changed.connect(self.layout_contents)
        self.layout_contents()
        self.refresh_pen()

    def layout_contents(self):
        kind = self.kind
        text_y = HAT_RISE if self.hat else 0
        self.has_animation_icon = self.editor.window.settings.block_icons and category(kind) == "Animation"
        self.icon_space = block_icon_space("animation" if self.has_animation_icon else None)
        self.label_rect = QRectF(BLOCK_PADDING + self.icon_space, text_y,
                                 text_width(self.label, block_font()), BLOCK_HEIGHT)
        right = self.label_rect.right()
        if self.mode_input is not None:
            self.mode_input.fit_width()
            proxy = self.mode_input.graphicsProxyWidget()
            proxy.setPos(right + CONTENT_GAP, text_y + (BLOCK_HEIGHT - INPUT_HEIGHT) / 2)
            right = proxy.pos().x() + self.mode_input.width()
        if self.input is not None:
            self.input.fit_width()
            proxy = self.input.graphicsProxyWidget()
            proxy.setPos(right + CONTENT_GAP, text_y + (BLOCK_HEIGHT - INPUT_HEIGHT) / 2)
            right = proxy.pos().x() + self.input.width()
        self.width = block_width(right - BLOCK_PADDING, self.hat)
        self.setPath(block_path(self.width, self.hat))

    def refresh_pen(self):
        color = category_color(category(self.kind), self.editor.window.theme)
        self.setBrush(color)
        self.setPen(QPen(self.editor.window.theme.block_text if self.isSelected() else color.darker(140),
                         3 if self.isSelected() else 1))

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.refresh_pen()
        painter.setPen(self.pen())
        painter.setBrush(self.brush())
        painter.drawPath(self.path())
        painter.setFont(block_font())
        painter.setPen(self.editor.window.theme.block_text)
        if self.has_animation_icon:
            paint_block_icon(painter, "animation", BLOCK_PADDING, BLOCK_HEIGHT, painter.pen().color())
        painter.drawText(self.label_rect, Qt.AlignmentFlag.AlignVCenter, self.label)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.select(self.block_id)
            self.editor.view.setFocus()
            self.editor.begin_move(self.block_id, event.scenePos(),
                                   single=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self.editor.preview_move(event.scenePos(), event.screenPos())
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.finish_move(event.scenePos(), event.screenPos())
            event.accept()

    def contextMenuEvent(self, event):
        self.editor.show_block_menu(self.block_id, event.screenPos(), event.scenePos(), hat=self.hat)
        event.accept()


class ResultBubble(QGraphicsItem):
    """Display-only speech bubble with a clicked reporter's value, pointing up at the block."""

    POINTER, PADDING_X, PADDING_Y, RADIUS = 8, 12, 6, 8
    MAX_WIDTH, MAX_LINES, MAX_CHARACTERS = 320, 8, 2000
    FLAGS = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWrapAnywhere)

    def __init__(self, editor, text, *, failed=False):
        super().__init__()
        self.editor, self.text, self.failed = editor, text, failed
        self.setZValue(900)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setToolTip(text[:self.MAX_CHARACTERS])
        self.refresh_geometry()

    def refresh_geometry(self):
        """Measure with the current interface font; call after the font setting changes."""
        self.prepareGeometryChange()
        self.text_font = QApplication.font()
        metrics = QFontMetricsF(self.text_font)
        shown = self.text[:self.MAX_CHARACTERS] + ("…" if len(self.text) > self.MAX_CHARACTERS else "")
        self.shown = shown or " "
        measured = metrics.boundingRect(QRectF(0, 0, self.MAX_WIDTH, 1e6), self.FLAGS, self.shown)
        width = min(self.MAX_WIDTH, max(measured.width(), metrics.horizontalAdvance("0")))
        height = min(measured.height(), metrics.lineSpacing() * self.MAX_LINES)
        body = QRectF(-width / 2 - self.PADDING_X, self.POINTER,
                      width + 2 * self.PADDING_X, height + 2 * self.PADDING_Y)
        self.text_rect = body.adjusted(self.PADDING_X, self.PADDING_Y, -self.PADDING_X, -self.PADDING_Y)
        path = QPainterPath()
        path.addRoundedRect(body, self.RADIUS, self.RADIUS)
        pointer = QPainterPath()
        pointer.moveTo(-self.POINTER, self.POINTER + 1)
        pointer.lineTo(0, 0)
        pointer.lineTo(self.POINTER, self.POINTER + 1)
        pointer.closeSubpath()
        self.path = path.united(pointer).simplified()

    def boundingRect(self):
        return self.path.boundingRect().adjusted(-2, -2, 2, 2)

    def shape(self):
        return self.path

    def paint(self, painter, option, widget=None):
        theme = self.editor.window.theme
        text_color = color_from_hex(theme.colors["text"])
        border = color_from_hex("#E04B4B") if self.failed else QColor(text_color)
        if not self.failed:
            border.setAlpha(150)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(border, 1.5))
        painter.setBrush(color_from_hex(theme.colors["background"]))
        painter.drawPath(self.path)
        painter.setFont(self.text_font)
        painter.setPen(text_color)
        painter.setClipRect(self.text_rect)
        painter.drawText(self.text_rect, self.FLAGS, self.shown)


def block_header_parts(node, specs=None, *, preview=False):
    """Describe the ordered labels and sockets before a widget draws the header."""
    kind, inputs = node.kind, node.inputs
    main_header = specs is None
    specs = block_input_specs(node) if main_header else specs
    title = ("title", OPERATOR_LABELS.get(kind, BLOCKS[kind].label))
    if kind in BLOCK_LAYOUTS:
        by_name = {spec.name: spec for spec in specs}
        layout = BLOCK_LAYOUTS[kind]
        if kind == "join":
            layout += tuple(by_name)
        for token in layout:
            if token == "@label":
                yield title
            elif token in by_name:
                yield "input", by_name[token]
            else:
                yield "label", token
        return

    if main_header and kind in C_BLOCK_KINDS:
        yield "input", selector_spec(node)
    else:
        yield title
    if main_header and kind in ("wait", "wait_until"):
        yield "input", selector_spec(node)

    mode = inputs.get("mode")
    if main_header and kind in CONDITIONALS and "_selector" not in inputs:
        specs = specs[:1]
    for spec in specs:
        name = spec.name
        if name == "_selector" or main_header and name.startswith("condition_") or preview and spec.optional:
            continue
        if kind == "event" and (name == "tick" and mode == "receive" or name == "broadcast" and mode == "tick"):
            continue
        if kind == "graphics" and mode in ("reset", "show", "hide") and name != "mode":
            continue
        if kind in TWEEN_KINDS and name in TWEEN_INPUTS and not isinstance(mode, Block) and mode != "tween":
            continue
        if kind == "sound" and name == "start_time" and mode in ("stop", "reset"):
            continue
        if kind in OPERATOR_CHOICES and name == "b":
            yield "input", selector_spec(node)
        elif (len(specs) > 1 and kind not in (*CHAIN_KINDS, "event", "math", *INPUT_LABELS) and name != "mode"):
            yield "label", "costume" if spec.type == "costume" else name.replace("_id", "")
        if word := input_label(kind, name, mode):
            yield "label", word
        yield "input", spec
        if unit := input_suffix(kind, name, inputs):
            yield "label", unit


def full_preview_parts(kind):
    """Show the default header with empty, display-only sockets."""
    node = Block("", kind, {spec.name: spec.default for spec in BLOCKS[kind].inputs})
    return [("input", content.type) if part == "input" else ("label", content)
            for part, content in block_header_parts(node, preview=True)]


class PaletteBlock(QWidget):
    def __init__(self, editor, kind):
        super().__init__()
        self.editor, self.kind, self.press = editor, kind, None
        self.drag_kind = kind
        definition = BLOCKS[kind]
        self.hat = False
        self.label_padding = 18 if definition.result else BLOCK_PADDING
        if kind not in MOTION_KINDS:
            self.label = palette_label(kind)
        else:
            default = definition.inputs[0].default
            self.label = f"{LABELS[kind]} [{default}]"
        self.block_height = HAT_HEIGHT if self.hat else BLOCK_HEIGHT
        self.refresh_font()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(palette_label(kind) + " palette block")
        self.setToolTip(tooltip(kind) + " Drag into the workspace, or press Enter to add.")
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def refresh_font(self):
        self.setFont(block_font())
        definition = BLOCKS[self.kind]
        full = self.editor.window.settings.block_tray == "Full"
        show_icons = self.editor.window.settings.block_icons
        self.has_sound_icon = show_icons and definition.category == "Sound"
        self.has_animation_icon = show_icons and definition.category == "Animation"
        self.has_variable_icon = show_icons and definition.category in ("Variables", "Temporary")
        self.icon = ("sound" if self.has_sound_icon else "animation" if self.has_animation_icon else
                     ("temporary" if definition.category == "Temporary" else "variable")
                     if self.has_variable_icon else None)
        self.icon_space = block_icon_space(self.icon)
        self.hat = self.editor.window.settings.block_tray != "Compact" and self.kind == "event"
        self.preview_parts = (full_preview_parts(self.kind) if full and definition.category != "Custom" else [])
        self.preview_widths = [text_width(value, self.font()) if part == "label" else
                               44 if value in DROPDOWN_TYPES else 30 for part, value in self.preview_parts]
        c_block = self.editor.window.settings.block_tray != "Compact" and self.kind == "if"
        self.block_height = (BLOCK_HEIGHT * 2 + CONTROL_FOOTER_HEIGHT if c_block else
                             HAT_HEIGHT if self.hat else BLOCK_HEIGHT)
        content_width = (sum(self.preview_widths) + 8 * (len(self.preview_parts) - 1)
                         if self.preview_parts else text_width(self.label, self.font()))
        self.block_width = max(48 if definition.result else 0,
                               block_width(content_width + self.icon_space, self.hat)
                               + 2 * (self.label_padding - BLOCK_PADDING))
        self.outline = QPainterPath()
        if definition.result == "boolean":
            self.outline.moveTo(16, 0)
            for x, y in ((self.block_width - 16, 0), (self.block_width, BLOCK_HEIGHT / 2),
                         (self.block_width - 16, BLOCK_HEIGHT), (16, BLOCK_HEIGHT), (0, BLOCK_HEIGHT / 2)):
                self.outline.lineTo(x, y)
            self.outline.closeSubpath()
        elif definition.result:
            self.outline.addRoundedRect(0, 0, self.block_width, BLOCK_HEIGHT, BLOCK_HEIGHT / 2, BLOCK_HEIGHT / 2)
        elif c_block:
            outer = QPainterPath()
            outer.addRect(0, 0, self.block_width, self.block_height)
            opening = QPainterPath()
            opening.addRect(18, BLOCK_HEIGHT, self.block_width, BLOCK_HEIGHT)
            self.outline = outer.subtracted(opening)
        else:
            self.outline = block_path(self.block_width, self.hat)
        self.setFixedSize(self.block_width + 6, self.block_height + 6)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(3, 3)
        color = category_color(category(self.kind), self.editor.window.theme)
        painter.setPen(QPen(self.palette().text().color() if self.hasFocus() else color.darker(140), 2))
        painter.setBrush(color)
        painter.drawPath(self.outline)
        painter.setPen(self.editor.window.theme.block_text)
        if self.icon:
            paint_block_icon(painter, self.icon, self.label_padding, BLOCK_HEIGHT, painter.pen().color())
        if self.preview_parts:
            x, y = self.label_padding + self.icon_space, HAT_RISE if self.hat else 0
            for (part, value), width in zip(self.preview_parts, self.preview_widths):
                if part == "label":
                    painter.setPen(self.editor.window.theme.block_text)
                    painter.drawText(QRectF(x, y, width, BLOCK_HEIGHT), Qt.AlignmentFlag.AlignVCenter, value)
                else:
                    rect = QRectF(x, y + 4, width, BLOCK_HEIGHT - 8)
                    painter.setPen(QPen(color.darker(140), 1))
                    painter.setBrush(color.lighter(165))
                    if value in DROPDOWN_TYPES:
                        painter.drawRoundedRect(rect, 3, 3)
                        arrow = QPainterPath()
                        arrow.moveTo(rect.right() - 12, rect.center().y() - 2)
                        arrow.lineTo(rect.right() - 4, rect.center().y() - 2)
                        arrow.lineTo(rect.right() - 8, rect.center().y() + 3)
                        arrow.closeSubpath()
                        painter.fillPath(arrow, color.darker(180))
                    else:
                        painter.drawPath(socket_path(rect, value == "boolean"))
                x += width + 8
        else:
            painter.drawText(QRectF(self.label_padding + self.icon_space, HAT_RISE if self.hat else 0,
                                   self.block_width - 2 * self.label_padding - self.icon_space, BLOCK_HEIGHT),
                             Qt.AlignmentFlag.AlignVCenter, "if" if self.kind == "if_else" else self.label)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press = event.position().toPoint()
            self.setFocus()

    def mouseMoveEvent(self, event):
        if (self.press is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self.press).manhattanLength() >= QApplication.startDragDistance()):
            self.press = None
            mime = QMimeData()
            mime.setData(MIME_BLOCK, self.drag_kind.encode())
            drag = QDrag(self)
            drag.setMimeData(mime)
            # The scene draws the full block at workspace scale. A native
            # palette screenshot would show a second, differently sized copy.
            transparent = QPixmap(1, 1)
            transparent.fill(Qt.GlobalColor.transparent)
            drag.setPixmap(transparent)
            drag.setHotSpot(QPoint(0, 0))
            try:
                drag.exec(Qt.DropAction.CopyAction)
            finally:
                self.editor.clear_palette_preview()
                self.editor.hide_insertion()

    def mouseReleaseEvent(self, event):
        self.press = None

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.editor.create_block(self.drag_kind, self.editor.view.mapToScene(30, 30))
            event.accept()
        else:
            super().keyPressEvent(event)

