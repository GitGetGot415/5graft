"""Painted simple blocks and palette previews."""

from __future__ import annotations


from PySide6.QtCore import QMimeData, QPoint, QRectF, Qt
from PySide6.QtGui import QDrag, QPixmap, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QGraphicsItem, QGraphicsPathItem, QGraphicsProxyWidget,
    QMenu, QWidget,
)

from .code import operand, MOTION_KINDS, Block
from .block_registry import (
    BLOCKS, OPERATOR_CHOICES, OPERATOR_LABELS, Input,
    palette_label, BLOCK_LAYOUTS, DROPDOWN_TYPES,
)
from .block_style import (
    ANIMATION_ICON_GAP, ANIMATION_ICON_HEIGHT, ANIMATION_ICON_WIDTH, BLOCK_HEIGHT,
    BLOCK_PADDING, CONTENT_GAP, CONTROL_FOOTER_HEIGHT, HAT_HEIGHT,
    HAT_RISE, INPUT_HEIGHT, LABELS, MIME_BLOCK,
    SOUND_ICON_GAP, SOUND_ICON_HEIGHT, SOUND_ICON_WIDTH, VARIABLE_ICON_GAP,
    VARIABLE_ICON_HEIGHT, VARIABLE_ICON_WIDTH, block_font, block_path,
    block_width, category, category_color, paint_animation_icon,
    paint_sound_icon, paint_variable_icon, socket_path, text_width,
    tooltip,
)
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
        self.input = None
        if self.hat and block.mode == "receive":
            self.input = ReferenceInput(editor, Block(block.id, "event", {}),
                                        Input("broadcast", "broadcast", ""), block.broadcast)
        elif kind == "event":
            self.input = OperandInput(editor, block.id, kind, block.tick)
        elif kind == "switch_costume":
            self.input = CostumeInput(editor, block.id, block.inputs["costume_id"])
        else:
            self.input = OperandInput(editor, block.id, kind, block.tick if self.hat else operand(block))
        if self.input is not None:
            proxy = QGraphicsProxyWidget(self)
            proxy.setWidget(self.input)
            changed = (self.input.currentTextChanged if isinstance(self.input, CostumeInput)
                       else self.input.lineEdit().textChanged)
            changed.connect(self.layout_contents)
        self.mode_input = None
        if self.hat or kind == "wait":
            self.mode_input = EventModeInput(editor, block) if self.hat else WaitModeInput(editor, block)
            QGraphicsProxyWidget(self).setWidget(self.mode_input)
            self.mode_input.currentTextChanged.connect(self.layout_contents)
        self.layout_contents()
        self.refresh_pen()

    def layout_contents(self):
        kind = self.kind
        text_y = HAT_RISE if self.hat else 0
        self.has_animation_icon = self.editor.window.settings.block_icons and category(kind) == "Animation"
        self.icon_space = ANIMATION_ICON_WIDTH + ANIMATION_ICON_GAP if self.has_animation_icon else 0
        self.label_rect = QRectF(BLOCK_PADDING + self.icon_space, text_y,
                                 text_width(LABELS[kind], block_font()), BLOCK_HEIGHT)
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
            paint_animation_icon(painter, QRectF(BLOCK_PADDING, (BLOCK_HEIGHT - ANIMATION_ICON_HEIGHT) // 2,
                                                ANIMATION_ICON_WIDTH, ANIMATION_ICON_HEIGHT), painter.pen().color())
        painter.drawText(self.label_rect, Qt.AlignmentFlag.AlignVCenter, LABELS[self.kind])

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
        self.editor.select(self.block_id)
        menu = QMenu()
        if self.kind in (*MOTION_KINDS, "wait"):
            self.editor.add_input_menu(menu, self.block_id)
        menu.addAction("Duplicate", self.editor.duplicate_selected)
        menu.addAction("Copy", self.editor.copy_selected)
        self.editor.add_paste_action(menu, event.scenePos())
        menu.addSeparator()
        menu.addAction("Delete stack" if self.hat else "Delete block (reconnect neighbors)",
                       lambda: self.editor.delete_selected())
        if not self.hat:
            menu.addAction("Delete entire stack", lambda: self.editor.delete_selected(whole_stack=True))
        menu.exec(event.screenPos())
        event.accept()


def full_preview_parts(kind):
    """The default workspace header, with empty display-only input sockets."""
    definition = BLOCKS[kind]
    inputs = {spec.name: spec for spec in definition.inputs}
    label = OPERATOR_LABELS.get(kind, definition.label)
    if kind in BLOCK_LAYOUTS:
        layout = BLOCK_LAYOUTS[kind]
        if kind == "join":
            layout += tuple(inputs)
    else:
        layouts = {
            "event": ("@label", "mode", "tick"),
            "wait": ("@label", Input("mode", "wait_mode"), "ticks"),
            "if": (Input("mode", "c_block_mode"), "condition"),
            "go_to": ("@label", "mode", "x", "y"),
            "rotation": ("@label", "mode", "to", "value"),
            "layering": ("@label", "mode", "to", "value"),
            "graphics": ("@label", "mode", "effect", "effect to", "value"),
            "sound": ("@label", "mode", "from", "start_time", "sound_id"),
            "sound_effect": ("@label", "mode", "effect", "of sound", "sound_id", "to", "value", "%"),
            "sound_filter": ("@label", "mode", "filter", "of sound", "sound_id",
                             "to frequency", "frequency", "Hz peak (Q)", "peak"),
            "var": ("@label", "mode", "variable", "to", "value"),
            "temp_var": ("@label", "mode", "variable", "to", "value"),
            "get": ("@label", "property", "of", "sprite_id"),
        }
        layout = layouts.get(kind, ("@label", *(spec for spec in definition.inputs if not spec.optional)))
        if kind in OPERATOR_CHOICES:
            layout = ("@label", "a", Input("operator", "calculate_operator"), "b")
    parts = []
    for token in layout:
        if isinstance(token, Input):
            parts.append(("input", token.type))
        elif token == "@label":
            parts.append(("label", label))
        elif token in inputs:
            if kind == "go_to" and token in ("x", "y"):
                parts.append(("label", token))
            parts.append(("input", inputs[token].type))
        else:
            parts.append(("label", token))
    return parts


class PaletteBlock(QWidget):
    def __init__(self, editor, kind):
        super().__init__()
        self.editor, self.kind, self.press = editor, kind, None
        self.drag_kind = kind
        definition = BLOCKS[kind]
        self.hat = False
        self.label_padding = 18 if definition.result else BLOCK_PADDING
        if kind == "event":
            self.label = palette_label(kind)
        elif kind not in MOTION_KINDS:
            self.label = palette_label(kind)
        else:
            default = 10 if kind.startswith("change") else 0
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
        self.icon_space = (SOUND_ICON_WIDTH + SOUND_ICON_GAP if self.has_sound_icon else
                           ANIMATION_ICON_WIDTH + ANIMATION_ICON_GAP if self.has_animation_icon else
                           VARIABLE_ICON_WIDTH + VARIABLE_ICON_GAP if self.has_variable_icon else 0)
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
        if self.has_sound_icon:
            paint_sound_icon(painter, QRectF(self.label_padding, (BLOCK_HEIGHT - SOUND_ICON_HEIGHT) / 2,
                                            SOUND_ICON_WIDTH, SOUND_ICON_HEIGHT), painter.pen().color())
        elif self.has_animation_icon:
            paint_animation_icon(painter, QRectF(self.label_padding, (BLOCK_HEIGHT - ANIMATION_ICON_HEIGHT) // 2,
                                                ANIMATION_ICON_WIDTH, ANIMATION_ICON_HEIGHT), painter.pen().color())
        elif self.has_variable_icon:
            paint_variable_icon(painter, QRectF(self.label_padding, (BLOCK_HEIGHT - VARIABLE_ICON_HEIGHT) // 2,
                                               VARIABLE_ICON_WIDTH, VARIABLE_ICON_HEIGHT), painter.pen().color(),
                                temporary=category(self.kind) == "Temporary")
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

