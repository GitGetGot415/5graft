"""Native, painted block workspace for per-sprite timeline motion."""

from __future__ import annotations

from copy import deepcopy
import math

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QDrag, QFontMetricsF, QIcon, QPixmap, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import (
    QApplication, QGraphicsItem, QGraphicsPathItem, QGraphicsProxyWidget,
    QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QListWidget, QMenu,
    QMessageBox, QScrollArea, QSpinBox, QComboBox, QStyle, QStyleOptionComboBox, QVBoxLayout, QWidget,
)

from .canvas import image_for
from .code import (CodeStack, EventHat, MotionCommand, WaitCommand, CostumeCommand, VisibilityCommand,
                   operand, COMMAND_KINDS, MOTION_KINDS, MAX_POSITION,
                   MIN_POSITION, MAX_PROJECT_TICK, MAX_WORKSPACE_COORDINATE, new_id)

MIME_BLOCK = "application/x-fivegraft-block"
BLOCK_HEIGHT = 32
HAT_RISE = 16
HAT_HEIGHT = BLOCK_HEIGHT + HAT_RISE
INPUT_HEIGHT = 24
BLOCK_PADDING = 10
CONTENT_GAP = 8
LABELS = {"set_x": "set x to", "set_y": "set y to",
          "change_x": "change x by", "change_y": "change y by",
          "event": "when timeline tick", "wait": "wait",
          "switch_costume": "switch costume to", "hide": "hide", "show": "show"}
COLORS = {"Motion": QColor("#4C69D1"), "Events": QColor("#BA781C"), "Looks": QColor("#9956CA")}
TICK_HELP = ("Absolute, zero-based timeline tick: 120 ticks per second. "
             "Attached code extends the project range. Waits delay only their own stack.")


def category(kind):
    return "Events" if kind in ("event", "wait") else "Motion" if kind in MOTION_KINDS else "Looks"


def text_width(text, font):
    metrics = QFontMetricsF(font)
    return math.ceil(max(max(metrics.horizontalAdvance(line), metrics.boundingRect(line).width())
                         for line in text.split("\n")))


def block_width(content_width, hat=False):
    # Only hats need extra width for their raised arch (ending at x=78).
    return max(88 if hat else 0, content_width + 2 * BLOCK_PADDING)


def apply_input_palette(control):
    palette = QApplication.palette()
    proxy = control.graphicsProxyWidget()
    if proxy is not None:
        proxy.setPalette(palette)
    control.setPalette(palette)
    selector = "QSpinBox" if isinstance(control, QSpinBox) else "QComboBox"
    padding = "2px 5px" if isinstance(control, QSpinBox) else "1px 4px"
    # Resolve colors from the application, not the embedded widget's cached
    # stylesheet palette, so existing controls follow every theme change.
    control.setStyleSheet(
        f"{selector} {{ background: {palette.base().color().name()}; "
        f"color: {palette.text().color().name()}; "
        f"border: 1px solid {palette.mid().color().name()}; "
        f"border-radius: 0px; padding: {padding}; }}"
        "QSpinBox QLineEdit { border: none; border-radius: 0px; background: transparent; }")
    control.setPalette(palette)
    if isinstance(control, CostumeInput) and control._popup is not None:
        control._popup.setPalette(palette)
        control.view().setPalette(palette)


class CostumeInput(QComboBox):
    def __init__(self, editor, block_id, value):
        super().__init__()
        self.editor, self.block_id, self.saved_value = editor, block_id, value
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName("Switch costume target")
        for costume in editor.window.project.active_track.sprite.costumes:
            thumbnail = image_for(costume.drawing).scaled(24, 24, Qt.AspectRatioMode.KeepAspectRatio,
                                                         Qt.TransformationMode.FastTransformation)
            self.addItem(QIcon(QPixmap.fromImage(thumbnail)), costume.name, costume.id)
        self.setValue(value)
        self.activated.connect(self.commit)
        self._popup_z = None
        self._popup = None
        self._pressed = False
        apply_input_palette(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.editor.select(self.block_id)
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            # Open after the initiating release has reached the embedded
            # control, so it cannot also select or dismiss the popup.
            if self.rect().contains(event.position().toPoint()):
                self.showPopup()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def fit_width(self):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        width = text_width(self.currentText(), self.font())
        if not self.itemIcon(self.currentIndex()).isNull():
            width += self.iconSize().width() + 4
        size = self.style().sizeFromContents(QStyle.ContentsType.CT_ComboBox, option,
                                            QSize(width, INPUT_HEIGHT), self)
        self.setFixedWidth(max(40, size.width()))

    def showPopup(self):
        self._popup = self.view().window()
        self._popup.setPalette(QApplication.palette())
        self.view().setPalette(QApplication.palette())
        self._popup.installEventFilter(self)
        super().showPopup()
        popup_proxy = self._popup.graphicsProxyWidget()
        if popup_proxy is not None:
            # Windows 11 can install a widget shadow before Qt embeds this
            # popup. That effect makes the proxy render an invisible menu.
            self._popup.setGraphicsEffect(None)
            # Qt places embedded combo popups using the screen bounds, but
            # the workspace clips them to its viewport. Keep every menu row
            # reachable even when the field is next to a workspace edge.
            view = self.editor.view
            bounds = view.mapToScene(view.viewport().rect()).boundingRect().adjusted(1, 1, -1, -1)
            rect = popup_proxy.sceneBoundingRect()
            popup_proxy.resize(min(rect.width(), bounds.width()), min(rect.height(), bounds.height()))
            rect = popup_proxy.sceneBoundingRect()
            position = QPointF(max(bounds.left(), min(rect.left(), bounds.right() - rect.width())),
                               max(bounds.top(), min(rect.top(), bounds.bottom() - rect.height())))
            popup_proxy.setPos(popup_proxy.parentItem().mapFromScene(position))
            self.view().scrollTo(self.view().currentIndex())

    def eventFilter(self, watched, event):
        if watched is self._popup and event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            proxy = self.graphicsProxyWidget()
            if proxy is not None:
                block = proxy.topLevelItem()
                if event.type() == QEvent.Type.Show and self._popup_z is None:
                    # Embedded popups inherit their block's stacking order, so
                    # raising only the popup cannot put it above other blocks.
                    self._popup_z = block.zValue()
                    scene = block.scene()
                    if scene is not None:
                        block.setZValue(max(item.zValue() for item in scene.items()) + 1)
                elif event.type() == QEvent.Type.Hide and self._popup_z is not None:
                    block.setZValue(self._popup_z)
                    self._popup_z = None
        return super().eventFilter(watched, event)

    def setValue(self, value):
        self.setCurrentIndex(self.findData(value))

    def commit(self, _index):
        value = self.currentData()
        if value != self.saved_value:
            self.saved_value = value
            self.editor.edit_value(self.block_id, value)


def block_path(width, hat=False):
    height = HAT_HEIGHT if hat else BLOCK_HEIGHT
    path = QPainterPath()
    path.moveTo(0, HAT_RISE if hat else 0)
    if hat:
        path.cubicTo(12, -3, 62, -3, 78, HAT_RISE)
        path.lineTo(width, HAT_RISE)
    else:
        path.lineTo(width, 0)
    path.lineTo(width, height)
    path.lineTo(0, height)
    path.closeSubpath()
    return path


def tooltip(kind):
    if kind == "event":
        return TICK_HELP
    if kind == "wait":
        return "Wait this many ticks before continuing this stack. A final wait counts toward project length."
    if kind == "switch_costume":
        return "Select a costume by its stable ID. Switching does not show a hidden sprite."
    if kind in ("hide", "show"):
        return "Change visibility without resetting the costume or motion."
    direction = "rightward" if kind.endswith("x") else "downward"
    action = ("Assign an absolute stage coordinate." if kind.startswith("set") else
              "Add this signed amount to the currently evaluated coordinate.")
    return f"{action} Coordinates use the sprite's top-left corner and increase {direction}."


class OperandInput(QSpinBox):
    def __init__(self, editor, block_id, kind, value):
        super().__init__()
        self.editor, self.block_id, self.kind = editor, block_id, kind
        self.saved_value = value
        self.setRange(0 if kind in ("event", "wait") else MIN_POSITION,
                      (MAX_PROJECT_TICK - (kind == "event")) if kind in ("event", "wait") else MAX_POSITION)
        self.setValue(value)
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setFixedHeight(INPUT_HEIGHT)
        self.setAccessibleName("Timeline tick" if kind == "event" else LABELS[kind] + " operand")
        self.setToolTip(tooltip(kind) + " Enter or leave the field to commit; Escape cancels.")
        apply_input_palette(self)
        self.editingFinished.connect(self.commit)

    def fit_width(self):
        # Include the frame, stylesheet padding, and room for the text cursor.
        self.setFixedWidth(max(36, text_width(self.lineEdit().text(), self.font()) + 20))

    def setValue(self, value):
        super().setValue(value)
        # QSpinBox suppresses line-edit signals when setting text itself,
        # including restoring an uncommitted edit with Escape.
        proxy = self.graphicsProxyWidget()
        if proxy is not None:
            proxy.parentItem().layout_contents()

    def commit(self):
        if self.editor._rebuilding:
            return
        if self.value() != self.saved_value:
            value = self.value()
            self.saved_value = value
            self.editor.edit_value(self.block_id, value)

    def focusInEvent(self, event):
        self.editor.select(self.block_id)
        super().focusInEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.setValue(self.saved_value)
            self.editor.view.setFocus()
            event.accept()
        else:
            super().keyPressEvent(event)


class BlockItem(QGraphicsPathItem):
    def __init__(self, editor, stack, block, kind, index):
        self.editor, self.stack_id, self.block_id = editor, stack.id, block.id
        self.kind, self.index = kind, index
        self.hat = kind == "event"
        self.height = HAT_HEIGHT if self.hat else BLOCK_HEIGHT
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip(tooltip(kind))
        self.input = None
        if kind == "switch_costume":
            self.input = CostumeInput(editor, block.id, block.costume_id)
        elif kind not in ("hide", "show"):
            self.input = OperandInput(editor, block.id, kind, block.tick if self.hat else operand(block))
        if self.input is not None:
            proxy = QGraphicsProxyWidget(self)
            proxy.setWidget(self.input)
            changed = (self.input.currentTextChanged if isinstance(self.input, CostumeInput)
                       else self.input.lineEdit().textChanged)
            changed.connect(self.layout_contents)
        self.layout_contents()
        self.refresh_pen()

    def layout_contents(self):
        kind = self.kind
        text_y = HAT_RISE if self.hat else 0
        self.label_rect = QRectF(BLOCK_PADDING, text_y, text_width(LABELS[kind], QApplication.font()), BLOCK_HEIGHT)
        right = self.label_rect.right()
        if self.input is not None:
            self.input.fit_width()
            proxy = self.input.graphicsProxyWidget()
            proxy.setPos(right + CONTENT_GAP, text_y + (BLOCK_HEIGHT - INPUT_HEIGHT) / 2)
            right = proxy.pos().x() + self.input.width()
        self.suffix = "occurs" if self.hat else "ticks" if kind == "wait" else ""
        self.suffix_rect = QRectF()
        if self.suffix:
            self.suffix_rect = QRectF(right + CONTENT_GAP, text_y,
                                      text_width(self.suffix, QApplication.font()), BLOCK_HEIGHT)
            right = self.suffix_rect.right()
        self.width = block_width(right - BLOCK_PADDING, self.hat)
        self.setPath(block_path(self.width, self.hat))

    def refresh_pen(self):
        color = COLORS[category(self.kind)]
        self.setBrush(color)
        self.setPen(QPen(QColor("#FFFFFF") if self.isSelected() else color.darker(140),
                         3 if self.isSelected() else 1))

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.refresh_pen()
        painter.setPen(self.pen())
        painter.setBrush(self.brush())
        painter.drawPath(self.path())
        painter.setFont(QApplication.font())
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(self.label_rect, Qt.AlignmentFlag.AlignVCenter, LABELS[self.kind])
        if self.suffix:
            painter.drawText(self.suffix_rect, Qt.AlignmentFlag.AlignVCenter, self.suffix)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.select(self.block_id)
            self.editor.view.setFocus()
            self.editor.begin_move(self.block_id, event.scenePos())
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


class PaletteBlock(QWidget):
    def __init__(self, editor, kind):
        super().__init__()
        self.editor, self.kind, self.press = editor, kind, None
        if kind == "event":
            self.label = "when timeline tick [0]\noccurs"
        else:
            default = ("costume" if kind == "switch_costume" else 30 if kind == "wait"
                       else 10 if kind.startswith("change") else 0)
            self.label = LABELS[kind] if kind in ("hide", "show") else f"{LABELS[kind]} [{default}]"
            if kind == "wait":
                self.label += " ticks"
        self.block_width = block_width(text_width(self.label, self.font()), kind == "event")
        self.setFixedSize(self.block_width + 6, (HAT_HEIGHT if kind == "event" else BLOCK_HEIGHT) + 6)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(LABELS[kind] + " palette block")
        self.setToolTip(tooltip(kind) + " Drag into the workspace, or press Enter to add.")
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(3, 3)
        color = COLORS[category(self.kind)]
        painter.setPen(QPen(self.palette().text().color() if self.hasFocus() else color.darker(140), 2))
        painter.setBrush(color)
        painter.drawPath(block_path(self.block_width, self.kind == "event"))
        painter.setPen(QColor("white"))
        painter.drawText(QRectF(BLOCK_PADDING, HAT_RISE if self.kind == "event" else 0,
                               self.block_width - 2 * BLOCK_PADDING, BLOCK_HEIGHT),
                         Qt.AlignmentFlag.AlignVCenter, self.label)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press = event.position().toPoint()
            self.setFocus()

    def mouseMoveEvent(self, event):
        if (self.press is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self.press).manhattanLength() >= QApplication.startDragDistance()):
            self.press = None
            mime = QMimeData()
            mime.setData(MIME_BLOCK, self.kind.encode())
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.setPixmap(self.grab())
            drag.setHotSpot(QPoint(0, 0))
            drag.exec(Qt.DropAction.CopyAction)

    def mouseReleaseEvent(self, event):
        self.press = None

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.editor.create_block(self.kind, self.editor.view.mapToScene(30, 30))
            event.accept()
        else:
            super().keyPressEvent(event)


class WorkspaceView(QGraphicsView):
    def __init__(self, editor):
        super().__init__(editor)
        self.setScene(QGraphicsScene(self))
        self.editor = editor
        self.setAcceptDrops(True)
        self.setAccessibleName("Sprite scripting workspace")
        self.setToolTip("Drag blocks to connect them. Drag a block to move its suffix. Middle-drag to pan. Delete removes the selected block; Escape cancels a drag.")
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setMinimumWidth(180)
        self.pan = None

    def contextMenuEvent(self, event):
        if self.itemAt(event.pos()) is not None:
            super().contextMenuEvent(event)
            return
        menu = QMenu(self)
        self.editor.add_paste_action(menu, self.mapToScene(event.pos()))
        menu.exec(event.globalPos())
        event.accept()

    def drawBackground(self, painter, rect):
        # The view can retain a palette inherited from the tab stylesheet.
        # Paint the workspace from the current application theme directly.
        palette = QApplication.palette()
        painter.fillRect(rect, palette.base())
        color = palette.text().color()
        color.setAlpha(35)
        painter.setPen(QPen(color, 1.5))
        for x in range(math.floor(rect.left() / 24) * 24, math.ceil(rect.right()), 24):
            for y in range(math.floor(rect.top() / 24) * 24, math.ceil(rect.bottom()), 24):
                painter.drawPoint(QPointF(x, y))

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME_BLOCK):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MIME_BLOCK):
            kind = bytes(event.mimeData().data(MIME_BLOCK)).decode()
            self.editor.show_insertion(self.mapToScene(event.position().toPoint()), kind == "event")
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.editor.hide_insertion()
        event.accept()

    def dropEvent(self, event):
        if event.mimeData().hasFormat(MIME_BLOCK):
            kind = bytes(event.mimeData().data(MIME_BLOCK)).decode()
            self.editor.create_block(kind, self.mapToScene(event.position().toPoint()))
            self.editor.hide_insertion()
            event.acceptProposedAction()

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Escape):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.editor.cancel_move()
            event.accept()
        elif event.key() == Qt.Key.Key_Delete:
            self.editor.delete_selected()
            event.accept()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.pan = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            if event.button() == Qt.MouseButton.LeftButton and self.itemAt(event.position().toPoint()) is None:
                self.editor.select(None)
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.pan is not None:
            delta = event.position() - self.pan
            self.pan = event.position()
            for scroll, amount in ((self.horizontalScrollBar(), delta.x()), (self.verticalScrollBar(), delta.y())):
                scroll.setValue(scroll.value() - round(amount))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.pan = None
            self.unsetCursor()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class BlockDragOverlay(QWidget):
    """Draw the dragged group beyond the graphics view's clipping boundary."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.hide()

    def paintEvent(self, event):
        editor = self.editor
        if editor.drag is None:
            return
        painter = QPainter(self)
        viewport = editor.view.viewport()
        offset = viewport.mapTo(editor, QPoint(0, 0))
        # The scene still paints the portion inside the workspace and keeps
        # its mouse grab. Only extend that same preview over adjacent widgets.
        painter.setClipRegion(QRegion(self.rect()).subtracted(QRegion(viewport.rect().translated(offset))))
        painter.translate(offset)
        painter.setTransform(editor.view.viewportTransform(), True)
        for block_id in editor.drag["positions"]:
            item = editor.items[block_id]
            painter.save()
            painter.translate(item.pos())
            item.paint(painter, None)
            if item.input is not None:
                painter.drawPixmap(item.input.graphicsProxyWidget().pos(), editor.drag["inputs"][block_id])
            painter.restore()


class CodeEditor(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setAccessibleName("Sprite code editor")
        self._track_id = None
        self._project = None
        self._signature = None
        self._layout_signature = None
        self._rebuilding = False
        self._pending = False
        self._states = {}
        self.selected_id = None
        self._block_clipboard = None
        self.items = {}
        self.drag = None
        self.insertion = None
        layout = QVBoxLayout(self)
        self.name_label = QLabel()
        self.name_label.setAccessibleName("Sprite owning this code")
        layout.addWidget(self.name_label)
        columns = QHBoxLayout()
        self.categories = QListWidget()
        self.categories.addItems(["Motion", "Events", "Looks"])
        self.categories.setFixedWidth(88)
        self.categories.setAccessibleName("Block categories")
        for index, name in enumerate(("Motion", "Events", "Looks")):
            self.categories.item(index).setForeground(COLORS[name])
        columns.addWidget(self.categories)
        palette_scroll = QScrollArea()
        self.palette_scroll = palette_scroll
        palette_scroll.setWidgetResizable(True)
        palette_scroll.setFixedWidth(242)
        palette = QWidget()
        palette_layout = QVBoxLayout(palette)
        palette_layout.setContentsMargins(4, 4, 4, 4)
        self.palette_title = QLabel("Motion")
        palette_layout.addWidget(self.palette_title)
        self.palette_blocks = {kind: PaletteBlock(self, kind) for kind in (*COMMAND_KINDS, "event")}
        for block in self.palette_blocks.values():
            palette_layout.addWidget(block)
        palette_layout.addStretch()
        palette_scroll.setWidget(palette)
        columns.addWidget(palette_scroll)
        self.view = WorkspaceView(self)
        columns.addWidget(self.view, 1)
        layout.addLayout(columns, 1)
        help_label = QLabel("120 ticks = 1 second. Same-tick events run in stack creation order.\n"
                            "Drag to connect; drag back to the palette to delete the dragged blocks.\n"
                            "Disconnected blocks do not run. Delete removes one block or a hat's entire stack.")
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        self.categories.currentRowChanged.connect(self.set_category)
        self.categories.setCurrentRow(0)
        self.drag_overlay = BlockDragOverlay(self)
        self.sync()

    def refresh_appearance(self):
        palette = QApplication.palette()
        self.setPalette(palette)
        self.view.setPalette(palette)
        self.view.viewport().setPalette(palette)
        self.view.scene().setPalette(palette)
        for item in self.items.values():
            if item.input is not None:
                apply_input_palette(item.input)
        self.view.resetCachedContent()
        self.view.viewport().update()

    @property
    def program(self):
        return self.window.project.active_track.sprite.program

    def set_category(self, index):
        self.palette_title.setText(("Motion", "Events", "Looks")[index])
        for kind, block in self.palette_blocks.items():
            block.setVisible(category(kind) == self.palette_title.text())

    def sync(self):
        track = self.window.project.active_track
        self.name_label.setText(f"Code: {track.name}")
        signature = (id(self.window.project), track.id, self.program.content(), self.window.project.duration_ticks,
                     tuple((c.id, c.name, (id(c.drawing), c.drawing.revision)) for c in track.sprite.costumes))
        if signature == self._signature:
            return
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self.rebuild)

    def rebuild(self):
        self._pending = False
        track = self.window.project.active_track
        signature = (id(self.window.project), track.id, self.program.content(), self.window.project.duration_ticks,
                     tuple((c.id, c.name, (id(c.drawing), c.drawing.revision)) for c in track.sprite.costumes))
        layout_signature = (id(self.window.project), track.id, tuple(
            (s.id, s.x, s.y, s.event.id if s.event else None, tuple((c.id, c.kind) for c in s.commands))
            for s in self.program.stacks),
            tuple((c.id, c.name, (id(c.drawing), c.drawing.revision)) for c in track.sprite.costumes))
        if self._layout_signature == layout_signature:
            # Operand edits, undo, timing changes, and stage dragging keep the
            # same controls alive so keyboard focus and selection survive.
            for stack in self.program.stacks:
                blocks = ([(stack.event, stack.event.tick)] if stack.event else []) + [
                    (c, operand(c)) for c in stack.commands]
                for block, value in blocks:
                    item = self.items[block.id]
                    if item.input is not None and item.input.saved_value != value:
                        item.input.saved_value = value
                        item.input.setValue(value)
                    item.update()
            self._signature = signature
            return
        if self.drag is not None:
            self.cancel_move()
        switching = self._track_id != track.id or self._project is not self.window.project
        if self._track_id is not None:
            self._states[self._track_id] = (self.selected_id, self.view.horizontalScrollBar().value(),
                                           self.view.verticalScrollBar().value())
        if self._project is not self.window.project:
            self._states.clear()
        state = self._states.get(track.id, (None, 0, 0))
        self._track_id, self._project = track.id, self.window.project
        if switching:
            self.selected_id = state[0]
        self._rebuilding = True
        try:
            self.view.scene().clear()
            self.items.clear()
            self.insertion = None
            for stack in self.program.stacks:
                y = stack.y
                blocks = ([(stack.event, "event", -1)] if stack.event else []) + [
                    (c, c.kind, index) for index, c in enumerate(stack.commands)]
                for block, kind, index in blocks:
                    item = BlockItem(self, stack, block, kind, index)
                    self.view.scene().addItem(item)
                    item.setPos(stack.x, y)
                    item.setSelected(block.id == self.selected_id)
                    self.items[block.id] = item
                    y += item.height
            bounds = self.view.scene().itemsBoundingRect().adjusted(-100, -100, 500, 500)
            self.view.setSceneRect(bounds.united(QRectF(0, 0, 1000, 800)))
            self.view.horizontalScrollBar().setValue(state[1])
            self.view.verticalScrollBar().setValue(state[2])
            self._signature = signature
            self._layout_signature = layout_signature
        finally:
            self._rebuilding = False

    def select(self, block_id):
        self.selected_id = block_id
        for value, item in self.items.items():
            item.setSelected(value == block_id)

    @staticmethod
    def locate(program, block_id):
        for stack in program.stacks:
            if stack.event and stack.event.id == block_id:
                return stack, -1
            for index, command in enumerate(stack.commands):
                if command.id == block_id:
                    return stack, index
        return None, None

    def commit(self, program):
        if program.content() == self.program.content():
            self.sync()
            return
        self.window.stop_playback()
        self.window.canvas.commit_floating()
        sprite = self.window.project.active_track.sprite
        old = sprite.program
        old_tick = self.window.project.playhead_tick
        checkpoint = self.window._sprite_state()
        try:
            sprite.program = program
            self.window.project.playhead_tick = min(old_tick, self.window.project.duration_ticks)
            self.window.project.validate()
        except ValueError as error:
            sprite.program = old
            self.window.project.playhead_tick = old_tick
            QMessageBox.warning(self, "Code could not be changed", str(error))
            self.rebuild()
            return
        self.window._sprite_checkpoint = checkpoint
        self.window._sprite_edited()
        self.sync()

    @staticmethod
    def workspace_position(point):
        return tuple(max(-MAX_WORKSPACE_COORDINATE, min(MAX_WORKSPACE_COORDINATE, round(v)))
                     for v in (point.x(), point.y()))

    def snap_target(self, point, hat=False, excluded=()):
        if hat:
            return None
        candidates = []
        for block_id, item in self.items.items():
            if block_id in excluded:
                continue
            target = item.pos() + QPointF(0, item.height)
            dx, dy = abs(point.x() - target.x()), abs(point.y() - target.y())
            if dx <= 85 and dy <= 24:
                candidates.append((dx + dy * 2, item.stack_id, item.index + 1, target))
        return min(candidates, key=lambda c: c[0])[1:] if candidates else None

    def hide_insertion(self):
        if self.insertion is not None:
            self.view.scene().removeItem(self.insertion)
            self.insertion = None

    def show_insertion(self, point, hat=False, excluded=()):
        self.hide_insertion()
        target = self.snap_target(point, hat, excluded)
        if target:
            stack = next(s for s in self.program.stacks if s.id == target[0])
            previous = stack.event if target[1] == 0 else stack.commands[target[1] - 1]
            path = QPainterPath()
            path.moveTo(0, 0)
            path.lineTo(self.items[previous.id].width, 0)
            self.insertion = self.view.scene().addPath(path, QPen(self.palette().text().color(), 5))
            self.insertion.setPos(target[2])
            self.insertion.setZValue(1000)
        return target

    def create_block(self, kind, point):
        if kind not in (*COMMAND_KINDS, "event"):
            return
        program = deepcopy(self.program)
        x, y = self.workspace_position(point)
        if kind == "event":
            block = EventHat(new_id())
        elif kind == "wait":
            block = WaitCommand(new_id(), 30)
        elif kind == "switch_costume":
            block = CostumeCommand(new_id(), self.window.project.active_track.sprite.active_costume_id)
        elif kind in ("hide", "show"):
            block = VisibilityCommand(new_id(), kind)
        else:
            block = MotionCommand(new_id(), kind, 10 if kind.startswith("change") else 0)
        target = self.snap_target(point, kind == "event")
        if target:
            stack = next(s for s in program.stacks if s.id == target[0])
            stack.commands.insert(target[1], block)
        else:
            stack = CodeStack(new_id(), x, y, block if kind == "event" else None,
                              [] if kind == "event" else [block])
            program.stacks.append(stack)
            program.execution_order.append(stack.id)
        self.selected_id = block.id
        self.commit(program)

    def edit_value(self, block_id, value):
        if self._track_id != self.window.project.active_visual_track_id:
            return
        program = deepcopy(self.program)
        stack, index = self.locate(program, block_id)
        if stack is None:
            return
        if index == -1:
            stack.event.tick = value
        else:
            command = stack.commands[index]
            if isinstance(command, WaitCommand):
                command.ticks = value
            elif isinstance(command, CostumeCommand):
                command.costume_id = value
            elif isinstance(command, MotionCommand):
                command.value = value
        self.commit(program)

    def selected_blocks(self):
        stack, index = self.locate(self.program, self.selected_id)
        if stack is None:
            return None
        copied = deepcopy(stack)
        if index >= 0:
            copied.event = None
            copied.commands = copied.commands[index:]
        costumes = self.window.project.active_track.sprite.costumes
        return copied, {costume.id: costume.name for costume in costumes}

    def copy_selected(self):
        copied = self.selected_blocks()
        if copied is not None:
            self._block_clipboard = copied

    def duplicate_selected(self):
        copied = self.selected_blocks()
        if copied is None:
            return
        item = self.items[self.selected_id]
        self.insert_copy(copied, item.pos() + QPointF(item.width + 24, 24), snap=False)

    def add_paste_action(self, menu, point):
        action = menu.addAction("Paste", lambda: self.paste_blocks(point))
        action.setEnabled(self._block_clipboard is not None)

    def paste_blocks(self, point):
        if self._block_clipboard is not None:
            self.insert_copy(self._block_clipboard, point)

    def insert_copy(self, copied, point, *, snap=True):
        stack, costume_names = copied
        stack = deepcopy(stack)
        stack.id = new_id()
        stack.x, stack.y = self.workspace_position(point)
        if stack.event is not None:
            stack.event.id = new_id()
        sprite = self.window.project.active_track.sprite
        costume_ids = {costume.id for costume in sprite.costumes}
        for command in stack.commands:
            command.id = new_id()
            if isinstance(command, CostumeCommand) and command.costume_id not in costume_ids:
                name = costume_names.get(command.costume_id)
                command.costume_id = next((costume.id for costume in sprite.costumes
                                           if costume.name == name), sprite.active_costume_id)
        program = deepcopy(self.program)
        target = self.snap_target(point, stack.event is not None) if snap else None
        if target:
            destination = next(s for s in program.stacks if s.id == target[0])
            destination.commands[target[1]:target[1]] = stack.commands
        else:
            program.stacks.append(stack)
            program.execution_order.append(stack.id)
        self.selected_id = stack.event.id if stack.event else stack.commands[0].id
        self.commit(program)

    @staticmethod
    def remove_stack(program, stack):
        program.stacks.remove(stack)
        program.execution_order.remove(stack.id)

    def delete_selected(self, *, whole_stack=False):
        if self.drag:
            self.cancel_move()
            return
        program = deepcopy(self.program)
        stack, index = self.locate(program, self.selected_id)
        if stack is None:
            return
        if whole_stack or index == -1:
            self.remove_stack(program, stack)
        else:
            del stack.commands[index]
            if not stack.commands and stack.event is None:
                self.remove_stack(program, stack)
        self.selected_id = None
        self.commit(program)

    def begin_move(self, block_id, point):
        self.window.stop_playback()
        stack, index = self.locate(self.program, block_id)
        ids = ([stack.event.id] if index == -1 else []) + [c.id for c in stack.commands[max(0, index):]]
        self.drag = {"block_id": block_id, "press": point, "index": index,
                     "positions": {value: self.items[value].pos() for value in ids}, "moved": False,
                     "inputs": {value: self.items[value].input.grab() for value in ids
                                if self.items[value].input is not None}}

    def over_palette(self, point, screen_position=None):
        if screen_position is None:
            screen_position = self.view.viewport().mapToGlobal(self.view.mapFromScene(point))
        return (self.palette_scroll.isVisible()
                and self.palette_scroll.rect().contains(self.palette_scroll.mapFromGlobal(screen_position)))

    def show_palette_delete(self, deleting):
        self.palette_title.setText("Release to delete" if deleting else self.categories.currentItem().text())
        if deleting:
            self.drag_overlay.setGeometry(self.rect())
            self.drag_overlay.show()
            self.drag_overlay.raise_()
            self.drag_overlay.update()
        else:
            self.drag_overlay.hide()

    def preview_move(self, point, screen_position=None):
        if self.drag is None:
            return
        delta = point - self.drag["press"]
        if not self.drag["moved"] and delta.manhattanLength() < QApplication.startDragDistance():
            return
        self.drag["moved"] = True
        for block_id, position in self.drag["positions"].items():
            self.items[block_id].setPos(position + delta)
            self.items[block_id].setZValue(10)
        deleting = self.over_palette(point, screen_position)
        self.show_palette_delete(deleting)
        if deleting:
            self.hide_insertion()
            return
        origin = self.items[self.drag["block_id"]].pos()
        self.show_insertion(origin, self.drag["index"] == -1, self.drag["positions"])
        self.view.ensureVisible(QRectF(point.x() - 20, point.y() - 20, 40, 40), 20, 20)

    def finish_move(self, point, screen_position=None):
        if self.drag is None:
            return
        deleting = self.over_palette(point, screen_position)
        self.preview_move(point, screen_position)
        drag, self.drag = self.drag, None
        self.hide_insertion()
        self.show_palette_delete(False)
        if not drag["moved"]:
            return
        program = deepcopy(self.program)
        source, index = self.locate(program, drag["block_id"])
        position = self.items[drag["block_id"]].pos()
        target = self.snap_target(position, index == -1, drag["positions"])
        x, y = self.workspace_position(position)
        # Remove the transient geometry even if snapping/clamping makes the
        # drop a no-op, or validation rejects it. A successful commit will
        # render the new layout on the next event-loop turn.
        for block_id, original in drag["positions"].items():
            if deleting:
                # The rebuild is deferred: hide deleted blocks before resetting
                # their geometry so they cannot flash back into the workspace.
                self.items[block_id].hide()
            self.items[block_id].setPos(original)
            self.items[block_id].setZValue(0)
        if deleting:
            if index == -1:
                self.remove_stack(program, source)
            else:
                del source.commands[index:]
                if not source.commands and source.event is None:
                    self.remove_stack(program, source)
            self.selected_id = None
            self.commit(program)
            if self.program is not program:
                for block_id in drag["positions"]:
                    self.items[block_id].show()
            return
        if index == -1:
            source.x, source.y = x, y
        elif target and target[:2] == (source.id, index):
            self.rebuild()
            return
        else:
            commands = source.commands[index:]
            source.commands = source.commands[:index]
            if target:
                destination = next(s for s in program.stacks if s.id == target[0])
                destination.commands[target[1]:target[1]] = commands
                if not source.commands and source.event is None:
                    self.remove_stack(program, source)
            elif index == 0 and source.event is None:
                source.commands = commands
                source.x, source.y = x, y
            else:
                detached = CodeStack(new_id(), x, y, commands=commands)
                program.stacks.append(detached)
                program.execution_order.append(detached.id)
        self.commit(program)

    def cancel_move(self):
        if self.drag is not None:
            drag, self.drag = self.drag, None
            for value, position in drag["positions"].items():
                self.items[value].setPos(position)
                self.items[value].setZValue(0)
        self.hide_insertion()
        self.show_palette_delete(False)
